"""Private network: host conf editing, keys, profiles, the wireguard-nt config buffer."""
import base64
import ctypes
import ipaddress
import json
import struct

import pytest

from disnuts import wg
from disnuts import tunnel
from disnuts import connect

SERVER_PRIV, SERVER_PUB = wg.gen_keypair()
HOST_CONF = f"""[Interface]
# test network
PrivateKey = {SERVER_PRIV}
Address = 10.99.0.1/24
ListenPort = 51820
"""


@pytest.fixture
def conf(tmp_path):
    p = tmp_path / "test.conf"
    p.write_text(HOST_CONF, encoding="utf-8")
    return p


def test_keypair():
    priv, pub = wg.gen_keypair()
    assert len(base64.b64decode(priv)) == 32 and wg.public_key_of(priv) == pub


def test_struct_sizes():
    assert ctypes.sizeof(tunnel.WG_ALLOWED_IP) == 24
    assert ctypes.sizeof(tunnel.WG_PEER) == 136
    assert ctypes.sizeof(tunnel.WG_INTERFACE) == 80
    assert tunnel.WG_PEER.Endpoint.offset == 76 and tunnel.WG_PEER.TxBytes.offset == 104
    assert tunnel.WG_INTERFACE.PeersCount.offset == 72
    assert ctypes.sizeof(tunnel.MIB_UNICASTIPADDRESS_ROW) == 80
    assert tunnel.MIB_UNICASTIPADDRESS_ROW.InterfaceLuid.offset == 32
    assert tunnel.MIB_UNICASTIPADDRESS_ROW.OnLinkPrefixLength.offset == 60


def test_build_config():
    priv, _ = wg.gen_keypair()
    cfg = {"private_key": priv, "server_public_key": SERVER_PUB, "address": "10.99.0.2/24",
           "allowed_ips": ["10.99.0.0/24"], "keepalive": 25}
    buf = tunnel.build_config(cfg, "203.0.113.7", 51820)
    assert len(buf) == 80 + 136 + 24
    assert struct.unpack_from("<I", buf, 72)[0] == 1                       # PeersCount
    assert buf[6:38] == base64.b64decode(priv)                             # interface private key
    peer = buf[80:]
    assert peer[8:40] == base64.b64decode(SERVER_PUB)
    assert struct.unpack_from("<H", peer, 72)[0] == 25                     # keepalive
    assert peer[76:84] == bytes([2, 0, 0xCA, 0x6C, 203, 0, 113, 7])        # AF_INET, port 51820 BE, ip
    assert struct.unpack_from("<I", peer, 128)[0] == 1                     # AllowedIPsCount
    aip = buf[216:]
    assert aip[:4] == bytes([10, 99, 0, 0]) and struct.unpack_from("<HB", aip, 16) == (2, 24)


def test_add_and_remove_device(conf):
    reg = wg.Registry(conf)
    reg.settings["endpoint"] = "203.0.113.7:51820"
    a = reg.add("alice")
    b = reg.add("bob")
    assert (a["ip"], b["ip"]) == ("10.99.0.2", "10.99.0.3")
    assert reg.add("Alice") is a                                             # same name: same device
    info = wg.conf_info(conf.read_text())
    assert info["public_key"] == SERVER_PUB and str(info["network"]) == "10.99.0.0/24"
    assert [p["allowed_ips"] for p in info["peers"]] == [["10.99.0.2/32"], ["10.99.0.3/32"]]
    # registry persisted next to the conf
    again = wg.Registry(conf)
    assert again.devices["alice"]["public_key"] == a["public_key"]
    assert again.settings["endpoint"] == "203.0.113.7:51820"
    # remove one; the other peer, the interface and comments stay
    assert again.remove("alice")["ip"] == "10.99.0.2"
    text = conf.read_text()
    assert a["public_key"] not in text and b["public_key"] in text and "# test network" in text
    assert wg.Registry(conf).add("new")["ip"] == "10.99.0.2"                # freed address reused


def test_strip_conf(conf):
    reg = wg.Registry(conf)
    reg.add("alice")
    s = wg.strip_conf(conf.read_text())
    assert "Address" not in s and "ListenPort = 51820" in s and "AllowedIPs = 10.99.0.2/32" in s
    assert "#" not in s


def _ca_pem():
    from disnuts.tls import ensure_ca
    import tempfile, pathlib
    d = pathlib.Path(tempfile.mkdtemp())
    ensure_ca(d)
    return (d / "ca.crt").read_bytes()


def test_profile_embed_roundtrip(conf, tmp_path):
    reg = wg.Registry(conf)
    dev = reg.add("alice")
    prof = wg.make_profile(dev, reg.info(), {"endpoint": "203.0.113.7:51820",
                                              "server_url": "https://10.99.0.1:7787"},
                           _ca_pem(), {"token": "TOK"})
    assert prof["wg"]["address"] == "10.99.0.2/24" and prof["wg"]["allowed_ips"] == ["10.99.0.0/24"]
    assert prof["wg"]["server_public_key"] == SERVER_PUB
    assert len(base64.b64decode(prof["ca_spki"])) == 32
    exe = tmp_path / "fake.exe"
    exe.write_bytes(b"MZ" + bytes(1000))
    out = tmp_path / "disnuts-alice.exe"
    wg.embed_profile(exe, out, prof)
    assert out.read_bytes().startswith(exe.read_bytes())
    assert wg.read_embedded_profile(out) == prof
    assert wg.read_embedded_profile(exe) is None


def test_app_url_and_browser_args(tmp_path):
    p = {"name": "alice", "server_url": "https://10.99.0.1:7787", "login": {"token": "abc"}}
    assert connect.app_url(p) == "https://10.99.0.1:7787/#k=abc"
    p["login"] = {"invite": "ABCD-EFGH-JKLM"}
    assert connect.app_url(p) == "https://10.99.0.1:7787/#i=ABCD-EFGH-JKLM&n=alice"
    args = connect.browser_args("chrome.exe", "https://x/", "SPKI=", tmp_path)
    assert f"--user-data-dir={tmp_path}" in args and "--ignore-certificate-errors-spki-list=SPKI=" in args
    assert "--app=https://x/" in args


def test_spki_matches_openssl_style():
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization as s
    import hashlib
    pem = _ca_pem()
    der = x509.load_pem_x509_certificate(pem).public_key().public_bytes(
        s.Encoding.DER, s.PublicFormat.SubjectPublicKeyInfo)
    assert wg.spki_sha256_b64(pem) == base64.b64encode(hashlib.sha256(der).digest()).decode()


def test_sockaddr():
    b = tunnel.sockaddr_in("10.99.0.2", 0)
    assert len(b) == 28 and b[:8] == bytes([2, 0, 0, 0, 10, 99, 0, 2])
