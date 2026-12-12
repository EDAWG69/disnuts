"""v1 release fixes: listening address, clip limits, the Linux network helper, certificate names."""
import hashlib
import importlib.util
import ipaddress
import os
import socket
from pathlib import Path

import pytest

from disnuts import config, wg
from disnuts.config import ServerConfig, base_url, listen_addresses, load_server_config
from disnuts.server import DB_KEY, create_app, listen_sockets

ROOT = Path(__file__).resolve().parent.parent


def write_conf(addr="10.77.5.1/24"):
    conf = wg.default_conf_path()
    conf.parent.mkdir(parents=True, exist_ok=True)
    priv, _ = wg.gen_keypair()
    conf.write_text(f"[Interface]\nPrivateKey = {priv}\nAddress = {addr}\nListenPort = 51820\n", encoding="utf-8")
    return conf


# ---- listening address -----------------------------------------------------------------------
def test_new_server_toml_listens_on_loopback_only():
    cfg = load_server_config()
    assert cfg.host == "auto"
    assert listen_addresses(cfg) == ["127.0.0.1"]
    assert 'host = "auto"' in cfg.path.read_text(encoding="utf-8")


def test_auto_adds_the_private_network_address():
    write_conf("10.77.5.1/24")
    cfg = ServerConfig(port=7787)
    assert listen_addresses(cfg) == ["127.0.0.1", "10.77.5.1"]
    assert base_url(cfg) == "https://10.77.5.1:7787"


def test_old_behaviour_kept_when_asked():
    cfg = ServerConfig(host="0.0.0.0")
    assert listen_addresses(cfg) == ["0.0.0.0"]
    assert listen_addresses(ServerConfig(host="127.0.0.1, 10.1.2.3")) == ["127.0.0.1", "10.1.2.3"]


def test_existing_toml_with_old_host_is_respected():
    p = config.server_config_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text('host = "0.0.0.0"\nport = 7787\n', encoding="utf-8")
    assert load_server_config().host == "0.0.0.0"


def test_broken_conf_never_stops_the_server():
    conf = wg.default_conf_path()
    conf.parent.mkdir(parents=True, exist_ok=True)
    conf.write_text("[Interface]\nPrivateKey = nonsense\n", encoding="utf-8")
    assert listen_addresses(ServerConfig()) == ["127.0.0.1"]


def test_listen_sockets_skips_an_address_that_isnt_up():
    socks, skipped = listen_sockets(["127.0.0.1", "203.0.113.77"], 0)
    try:
        assert len(socks) == 1 and socks[0].getsockname()[0] == "127.0.0.1"
        if os.name == "nt":
            assert skipped == ["203.0.113.77"]
    finally:
        for s in socks:
            s.close()


def test_listen_sockets_reports_port_in_use():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen(1)
    try:
        with pytest.raises(OSError):
            listen_sockets(["127.0.0.1"], s.getsockname()[1])
    finally:
        s.close()


# ---- certificate names ------------------------------------------------------------------------
def test_certificate_covers_the_private_address(tmp_path):
    from cryptography import x509
    from disnuts.tls import ensure_server_cert
    crt, _, _ = ensure_server_cert(tmp_path / "tls", ("10.77.5.1",))
    cert = x509.load_pem_x509_certificate(crt.read_bytes())
    ips = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value.get_values_for_type(x509.IPAddress)
    assert ipaddress.ip_address("10.77.5.1") in ips


# ---- clip limits ------------------------------------------------------------------------------
@pytest.fixture
def cfg(tmp_path):
    return ServerConfig(data_dir=tmp_path / "data", low_priority=False, max_clip_gb=1 / 1024, clips_total_gb=3 / 1024)


@pytest.fixture
async def cli(aiohttp_client, cfg):
    return await aiohttp_client(create_app(cfg, sweep_seconds=0.2))


async def user(cli, name="alice"):
    code, _ = cli.server.app[DB_KEY].create_invite(5)
    r = await cli.post("/api/join", json={"code": code, "name": name})
    return {"Authorization": f"Bearer {(await r.json())['token']}"}


async def test_clip_over_the_cap_is_refused_up_front(cli, cfg):
    h = await user(cli)
    r = await cli.post("/api/clips?name=big.mp4", headers={**h, "X-File-Size": str(2 * 1024 * 1024)}, data=b"x" * 10)
    assert r.status == 413
    assert "up to" in (await r.json())["error"]


async def test_clip_without_size_header_is_still_capped(cli, cfg):
    h = await user(cli)

    async def gen():
        for _ in range(40):
            yield b"y" * (64 * 1024)          # 2.5 MB, no size given

    r = await cli.post("/api/clips?name=big.mp4", headers=h, data=gen())
    assert r.status == 413
    assert not list(cfg.clips_dir.glob("*.part")) and not list(cfg.clips_dir.glob("*.bin"))


async def test_clip_quota(cli, cfg):
    h = await user(cli)
    for i in range(3):
        r = await cli.post(f"/api/clips?name=c{i}.mp4", headers={**h, "X-File-Size": str(900 * 1024)}, data=b"z" * (900 * 1024))
        assert r.status == 200, await r.text()
    r = await cli.post("/api/clips?name=more.mp4", headers={**h, "X-File-Size": str(900 * 1024)}, data=b"z" * (900 * 1024))
    assert r.status == 413
    assert "clip space is full" in (await r.json())["error"]
    j = await (await cli.get("/api/clips", headers=h)).json()
    assert j["limits"]["max_clip_bytes"] == 1024 * 1024


# ---- Linux host: waiting for the root helper ----------------------------------------------------
def test_apply_via_helper_waits_for_the_stamp(tmp_path, monkeypatch):
    conf = write_conf()
    stamp = tmp_path / "run" / "applied"
    monkeypatch.setenv("DISNUTS_WG_APPLIED", str(stamp))
    with pytest.raises(SystemExit, match="isn't installed"):
        wg.apply_via_helper(conf, wait=0.2)
    stamp.parent.mkdir()
    with pytest.raises(SystemExit, match="hasn't picked it up"):
        wg.apply_via_helper(conf, wait=0.2, poll=0.05)
    stamp.write_text(hashlib.sha256(conf.read_bytes()).hexdigest() + "\n")
    wg.apply_via_helper(conf, wait=0.2)


# ---- deploy/disnuts-wg.py: only WireGuard keys, only addresses inside the network ---------------
def strip_text(text, net="10.77.5.0/24"):
    """The helper's filter, reimplemented imports aside (it imports pwd, which Windows lacks)."""
    import sys
    import types
    sys.modules.setdefault("pwd", types.ModuleType("pwd"))
    spec = importlib.util.spec_from_file_location("disnuts_wg_helper", ROOT / "deploy" / "disnuts-wg.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.strip(text, ipaddress.ip_network(net))


def test_helper_passes_only_wireguard_keys():
    out = strip_text("""[Interface]
PrivateKey = AAAA
Address = 10.77.5.1/24
ListenPort = 51820
DNS = 1.1.1.1
PostUp = rm -rf /
Table = off

[Peer]
# disnuts-device: bob
PublicKey = BBBB
AllowedIPs = 10.77.5.2/32
PersistentKeepalive = 25
Endpoint = 198.51.100.1:51820
""")
    assert "PostUp" not in out and "DNS" not in out and "Address" not in out and "Table" not in out
    assert "Endpoint" not in out
    assert "PrivateKey = AAAA" in out and "ListenPort = 51820" in out
    assert "AllowedIPs = 10.77.5.2/32" in out and "PersistentKeepalive = 25" in out


def test_helper_drops_routes_outside_the_network():
    out = strip_text("""[Peer]
PublicKey = CCCC
AllowedIPs = 0.0.0.0/0, 10.77.5.9/32, 192.168.1.0/24

[Peer]
PublicKey = DDDD
AllowedIPs = 10.0.0.0/8
""")
    assert "0.0.0.0/0" not in out and "192.168.1.0/24" not in out and "10.0.0.0/8" not in out
    assert "AllowedIPs = 10.77.5.9/32" in out
    assert out.count("AllowedIPs") == 1


@pytest.mark.skipif(os.name == "nt", reason="the Linux host layout")
def test_default_conf_path_on_linux_lives_with_the_data(monkeypatch):
    monkeypatch.delenv("DISNUTS_WG_CONF")
    assert wg.default_conf_path() == config.home() / "wireguard" / "disnuts.conf"


# ---- CLIENT-01: the first-run box takes every invite a host can make --------------------------
from disnuts import connect, firstrun, invitecode, joinparse  # noqa: E402


def ca_pem(tmp_path):
    from disnuts.tls import ensure_ca
    ensure_ca(tmp_path / "tls")
    return (tmp_path / "tls" / "ca.crt").read_bytes()


@pytest.mark.parametrize("text,addr", [
    ("https://10.0.0.1:7787 ABCD-EFGH-JKMN", "https://10.0.0.1:7787"),
    ("Invite code: ABCD-EFGH-JKMN\n(single use, expires at 12:00)\n\nFor the Disnuts app (paste this whole line "
     "into its first-start box):  https://10.9.8.1:7787 ABCD-EFGH-JKMN", "https://10.9.8.1:7787"),
    ("disnuts join https://10.1.2.1:7790 abcd-efgh-jkmn --name <their-name>", "https://10.1.2.1:7790"),
    ("10.1.2.1 ABCDEFGHJKMN", "https://10.1.2.1:7787"),
    ("ABCD EFGH JKMN  192.168.1.20:7787", "https://192.168.1.20:7787"),
])
def test_plain_code_plus_address(text, addr):
    assert joinparse.parse(text) == ("plain", addr, "ABCD-EFGH-JKMN")


@pytest.mark.parametrize("text,msg", [
    ("ABCD-EFGH-JKMN", joinparse.CODE_ONLY),
    ("https://10.0.0.1:7787", joinparse.ADDRESS_ONLY),
    ("hello there, strengthened", joinparse.NOTHING),
    ("", joinparse.NOTHING),
])
def test_unparseable_invites_say_why(text, msg):
    with pytest.raises(joinparse.JoinError) as e:
        joinparse.parse(text)
    assert str(e.value) == msg
    assert firstrun.friendly(e.value) == msg


def test_dn1_still_goes_through_decode():
    from test_firstrun import _profile
    code = invitecode.encode(_profile())
    for text in (code, "here: " + invitecode.link_for(code), code[:40] + "\n" + code[40:]):
        assert joinparse.profile_from_text(text)["name"] == "carol"


def test_direct_profile_pins_the_servers_own_ca(tmp_path):
    pem = ca_pem(tmp_path)
    p = joinparse.profile_from_text("https://10.0.0.1:7787 ABCD-EFGH-JKMN", fetch=lambda url: pem)
    assert p["ca_spki"] == wg.spki_sha256_b64(pem)
    assert p["login"] == {"invite": "ABCD-EFGH-JKMN"} and "wg" not in p
    assert connect.app_url(p) == "https://10.0.0.1:7787/#i=ABCD-EFGH-JKMN&n="
    with pytest.raises(joinparse.JoinError, match="doesn't look like a Disnuts server"):
        joinparse.direct_profile("https://10.0.0.1:7787", "ABCD-EFGH-JKMN", fetch=lambda url: b"<html>")


def test_paste_box_accepts_address_and_code(tmp_path, monkeypatch):
    import json
    import urllib.request
    pem = ca_pem(tmp_path)
    monkeypatch.setattr(joinparse, "fetch_ca", lambda url, timeout=10: pem)
    monkeypatch.setattr(joinparse.profile_from_text, "__defaults__", (None, lambda url: pem))
    srv = firstrun.PasteServer(tmp_path / "profile.json")
    try:
        req = urllib.request.Request(srv.url + "use", data=json.dumps({"text": "10.0.0.1 ABCD-EFGH-JKMN"}).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=5) as r:
            j = json.loads(r.read())
        assert j["ok"] and j["note"] == joinparse.TRUST_NOTE
        saved = invitecode.load_saved_profile(tmp_path / "profile.json")
        assert saved["server_url"] == "https://10.0.0.1:7787" and saved["login"]["invite"] == "ABCD-EFGH-JKMN"
    finally:
        srv.close()


def test_direct_profile_never_starts_a_tunnel(monkeypatch, tmp_path):
    p = {"v": 1, "kind": "direct", "name": "", "server_url": "https://10.0.0.1:7787", "ca_spki": "x" * 44,
         "login": {"invite": "ABCD-EFGH-JKMN"}}
    monkeypatch.setattr(connect, "load_profile", lambda path=None: p)
    monkeypatch.setattr(connect, "reachable", lambda url, timeout=1.5: False)
    monkeypatch.setattr(connect, "_start_tunnel", lambda *a: pytest.fail("no tunnel for a direct invite"))
    shown = []
    monkeypatch.setattr(connect, "fail", lambda msg: shown.append(msg) or 1)
    assert connect.connect() == 1
    assert "can't reach the server at 10.0.0.1:7787" in shown[0]
