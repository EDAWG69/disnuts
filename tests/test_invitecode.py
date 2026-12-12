"""Text invite codes: encode/decode/validation, the host command and the generic exe's first run."""
import base64
import json
import os
import time
import zlib

import pytest

from disnuts import cli, connect, invitecode, wg
from disnuts.invitecode import InviteError

SERVER_PRIV, SERVER_PUB = wg.gen_keypair()
HOST_CONF = f"""[Interface]
PrivateKey = {SERVER_PRIV}
Address = 10.99.0.1/24
ListenPort = 51820
"""


def _ca_pem(tmp_path):
    from disnuts.tls import ensure_ca
    d = tmp_path / "ca"
    ensure_ca(d)
    return (d / "ca.crt").read_bytes()


@pytest.fixture
def profile(tmp_path):
    reg = wg.Registry(_conf(tmp_path))
    dev = reg.add("alice")
    return wg.make_profile(dev, reg.info(), {"endpoint": "203.0.113.7:51820",
                                             "server_url": "https://10.99.0.1:7787"},
                           _ca_pem(tmp_path), {"token": "T" * 43})


def _conf(tmp_path):
    p = tmp_path / "test.conf"
    if not p.exists():
        p.write_text(HOST_CONF, encoding="utf-8")
    return p


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    """Point every per-user folder at tmp_path (never the real %APPDATA% / %LOCALAPPDATA%)."""
    monkeypatch.setenv("DISNUTS_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("DISNUTS_LOCAL_DIR", str(tmp_path / "local"))
    monkeypatch.setenv("DISNUTS_WG_CONF", str(tmp_path / "nope.conf"))
    from disnuts import config
    monkeypatch.setattr(config, "_home_override", None)
    return tmp_path


def test_roundtrip(profile):
    code = invitecode.encode(profile)
    assert code.startswith("DN2-") and len(code) < 240
    assert set(code[4:]) <= set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_")
    assert invitecode.decode(code) == profile


def test_dn1_roundtrip_still_read(profile):
    code = invitecode.encode_v1(profile)
    assert code.startswith("DN1-") and len(code) < 450
    assert set(code[4:]) <= set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_")
    assert invitecode.decode(code) == profile


def test_roundtrip_invite_with_expiry(profile):
    profile["login"] = {"invite": "ABCD-EFGH-JKLM"}
    exp = time.time() + 3600
    got = invitecode.decode(invitecode.encode(profile, exp))
    assert got["login"] == {"invite": "ABCD-EFGH-JKLM"} and got["expires"] == int(exp)
    assert connect.app_url(got) == "https://10.99.0.1:7787/#i=ABCD-EFGH-JKLM&n=alice"


def test_pasted_text_is_cleaned_up(profile):
    code = invitecode.encode(profile)
    wrapped = "Here's your Disnuts code:\n  " + "\n".join(code[i:i + 60] for i in range(0, len(code), 60)) + "  \n"
    assert invitecode.decode(wrapped) == profile
    assert invitecode.decode('"' + code + '"') == profile
    assert invitecode.decode("dn2-" + code[4:]) == profile
    old = invitecode.encode_v1(profile)
    assert invitecode.decode("dn1-" + old[4:]) == profile


@pytest.mark.parametrize("text, msg", [
    ("", "isn't an invite code"),
    ("hello there", "isn't an invite code"),
    ("DN3-abcdefgh", "newer Disnuts"),
    ("DN2-abcdefgh", "incomplete or mistyped"),
    ("DN1-abc", "incomplete or mistyped"),
])
def test_bad_codes(text, msg):
    with pytest.raises(InviteError, match=msg):
        invitecode.decode(text)


def test_cut_short_or_changed(profile):
    code = invitecode.encode(profile)
    with pytest.raises(InviteError, match="incomplete or mistyped"):
        invitecode.decode(code[:-10])
    flipped = code[:40] + ("A" if code[40] != "A" else "B") + code[41:]
    with pytest.raises(InviteError):
        invitecode.decode(flipped)


def _forge(c: dict) -> str:
    raw = zlib.compress(json.dumps(c).encode())
    return "DN1-" + base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _compact(profile):
    return json.loads(zlib.decompress(base64.urlsafe_b64decode(invitecode.encode_v1(profile)[4:] + "===")))


def test_expired(profile):
    profile["login"] = {"invite": "ABCD-EFGH-JKLM"}
    code = invitecode.encode(profile, time.time() - 60)
    with pytest.raises(InviteError, match="expired on .* Ask the host for a new one"):
        invitecode.decode(code)


@pytest.mark.parametrize("field, value, what", [
    ("k", "short", "network key"),
    ("p", "AAAA", "host key"),
    ("c", None, "certificate pin"),
    ("n", "bad name!", "name"),
    ("a", "not-an-ip", "network settings"),
    ("e", "noport", "network settings"),
    ("r", [], "network settings"),
    ("s", "http://10.99.0.1:7787", "server address"),
    ("t", None, "login"),
])
def test_validation(profile, field, value, what):
    c = _compact(profile)
    c[field] = value
    with pytest.raises(InviteError, match=f"damaged \\({what}\\)"):
        invitecode.decode(_forge(c))


def test_save_is_private_and_loaded(profile, isolated):
    path = invitecode.save_profile(profile)
    assert path == isolated / "local" / "profile.json"
    assert invitecode.load_saved_profile() == profile
    assert connect.load_profile() == profile
    assert connect.profile_source() == str(path.resolve())
    if os.name == "nt":
        import subprocess
        acl = subprocess.run(["icacls", str(path)], capture_output=True, text=True).stdout
        assert "(I)" not in acl                      # no inherited entries
        assert "Everyone" not in acl and "Users:" not in acl
        assert os.environ["USERNAME"].lower() in acl.lower()


def test_first_run_retries_then_saves(profile, isolated):
    good = invitecode.encode(profile)
    answers = iter(["nope", good[:50], good])
    said = []
    got = invitecode.first_run(ask=lambda _: next(answers), say=said.append, clipboard=lambda: "")
    assert got == profile and invitecode.load_saved_profile() == profile
    text = "\n".join(said)
    assert "doesn't look like a Disnuts invite" in text and "incomplete or mistyped" in text
    assert good not in text                          # the code is never echoed back


def test_first_run_uses_clipboard_and_menu_skip(profile, isolated):
    good = invitecode.encode(profile)
    answers = iter([""])
    assert invitecode.first_run(ask=lambda _: next(answers), say=lambda m: None, clipboard=lambda: good) == profile
    os.remove(invitecode.saved_profile_path())
    answers = iter(["", "menu"])
    said = []
    assert invitecode.first_run(ask=lambda _: next(answers), say=said.append, clipboard=lambda: "") is None
    assert "nothing is copied" in "\n".join(said)
    assert not invitecode.saved_profile_path().exists()


@pytest.mark.skipif(os.name != "nt", reason="the first-run screen is the Windows exe's")
def test_main_first_run_then_connect(profile, isolated, monkeypatch):
    """Generic exe, first start, invite already on the clipboard: used silently, nothing asked."""
    from disnuts import firstrun
    good = invitecode.encode(profile)
    monkeypatch.setattr(firstrun, "read_clipboard", lambda: "https://edawg69.github.io/disnuts/join#" + good)
    monkeypatch.setattr("builtins.input", lambda _="": pytest.fail("asked a question"))
    monkeypatch.setattr(connect, "find_browser", lambda: pytest.fail("opened a window"))
    calls = []
    monkeypatch.setattr(connect, "connect", lambda *a, **k: calls.append(connect.load_profile()) or 0)
    with pytest.raises(SystemExit) as e:
        cli.main([])
    assert e.value.code == 0 and calls == [profile]
    # next start: the saved profile is used straight away
    monkeypatch.setattr(firstrun, "read_clipboard", lambda: pytest.fail("read the clipboard again"))
    with pytest.raises(SystemExit):
        cli.main([])
    assert len(calls) == 2


def test_use_code_command(profile, isolated, capsys):
    good = invitecode.encode(profile)
    cli.main(["use-code", good, "--no-connect"])
    assert invitecode.load_saved_profile() == profile
    assert good not in capsys.readouterr().out
    with pytest.raises(SystemExit, match="doesn't look like a Disnuts invite"):
        cli.main(["use-code", "junk", "--no-connect"])


def test_host_invite_command(isolated, capsys):
    conf = _conf(isolated)
    common = ["--conf", str(conf), "--no-apply", "--no-clipboard"]
    cli.main(["invite", "alice", "--endpoint", "203.0.113.7:51820", *common])
    out = capsys.readouterr().out
    code = next(line for line in out.splitlines() if line.startswith("DN2-"))
    assert "Send it privately, e.g. by text" in out and "remove-device alice" in out
    p = invitecode.decode(code)
    reg = wg.Registry(conf)
    dev = reg.devices["alice"]
    assert p["name"] == "alice" and p["wg"]["private_key"] == dev["private_key"]
    assert p["wg"]["address"] == "10.99.0.2/24" and p["wg"]["server_public_key"] == SERVER_PUB
    assert p["wg"]["endpoint"] == "203.0.113.7:51820" and p["server_url"] == "https://10.99.0.1:7787"
    assert "invite" in p["login"] and p["expires"] > time.time() + 13 * 86400
    # the invite inside works on the server
    from disnuts.config import load_server_config
    from disnuts.db import DB
    db = DB(load_server_config().db_path)
    db.redeem_invite(p["login"]["invite"], "alice", "a-good-password")
    db.close()
    # a second invite for the same name: same network key, now a login token (no expiry)
    cli.main(["invite", "alice", *common])
    p2 = invitecode.decode(next(l for l in capsys.readouterr().out.splitlines() if l.startswith("DN2-")))
    assert p2["wg"]["private_key"] == dev["private_key"] and "token" in p2["login"] and "expires" not in p2
    # remove-device cuts them off: their key is gone from the host conf
    cli.main(["remove-device", "alice", "--conf", str(conf), "--no-apply"])
    assert "can no longer connect" in capsys.readouterr().out
    assert dev["public_key"] not in conf.read_text()
    # plain `invite` (no name) still makes a web sign-up code
    cli.main(["invite", "--minutes", "5"])
    assert "Invite code:" in capsys.readouterr().out


def test_package_still_works(isolated, capsys):
    conf = _conf(isolated)
    cli.main(["add-device", "bob", "--conf", str(conf), "--endpoint", "203.0.113.7:51820", "--no-apply"])
    exe = isolated / "fake.exe"
    exe.write_bytes(b"MZ" + bytes(100))
    out = isolated / "disnuts-bob.exe"
    cli.main(["package", "bob", "--conf", str(conf), "--exe", str(exe), "--out", str(out)])
    assert "Treat this file like a password" in capsys.readouterr().out
    p = wg.read_embedded_profile(out)
    assert p["name"] == "bob" and p["wg"]["private_key"] == wg.Registry(conf).devices["bob"]["private_key"]


# ---- DN2 ---------------------------------------------------------------------------------------
def _dn2(body: bytes) -> str:
    import struct
    return "DN2-" + base64.urlsafe_b64encode(body + struct.pack(">I", zlib.crc32(body))).decode().rstrip("=")


def _body(code: str) -> bytes:
    return base64.urlsafe_b64decode(code[4:] + "===")[:-4]


@pytest.mark.parametrize("login, expires, frm", [
    ({"token": "T" * 43}, None, None),                                   # not raw base64url: kept as text
    ({"token": "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQ"}, None, None),  # 43 chars that are 32 raw bytes
    ({"invite": "ABCD-EFGH-JKMN"}, 2_000_000_000, None),                 # packed into 8 bytes
    ({"invite": "ABCD-EFGH-JKLM"}, 2_000_000_000, None),                 # not the code alphabet: text
    ({"claim": "q" * 32}, 2_000_000_000, "ethan"),
])
def test_dn2_roundtrip_logins(profile, login, expires, frm):
    import secrets
    profile["login"] = login
    if frm:
        profile["from"] = frm
    got = invitecode.decode(invitecode.encode(profile, expires), now=0)
    want = dict(profile, **({"expires": expires} if expires else {}))
    assert got == want
    profile["login"] = {"token": secrets.token_urlsafe(32)}
    assert invitecode.decode(invitecode.encode(profile)) == profile


def test_dn2_keeps_non_default_settings(profile):
    profile["server_url"] = "https://disnuts.example.net:9443"
    profile["wg"].update(endpoint="home.example.net:40000", keepalive=15, mtu=1380,
                         allowed_ips=["10.99.0.0/24", "192.168.5.0/24"])
    assert invitecode.decode(invitecode.encode(profile)) == profile


def test_dn2_is_much_shorter(profile):
    import secrets
    profile["login"] = {"token": secrets.token_urlsafe(32)}
    assert len(invitecode.encode(profile)) < 0.62 * len(invitecode.encode_v1(profile))


def test_dn2_carries_the_full_pin_and_keys(profile):
    b = _body(invitecode.encode(profile))
    for k in (profile["wg"]["private_key"], profile["wg"]["server_public_key"], profile["ca_spki"]):
        assert base64.b64decode(k) in b


def test_dn2_every_flipped_or_cut_code_is_refused(profile):
    code = invitecode.encode(profile, 2_000_000_000)
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
    for i in range(4, len(code) - 1):        # the last character carries padding bits only partly
        bad = code[:i] + alphabet[(alphabet.index(code[i]) + 7) % 64] + code[i + 1:]
        with pytest.raises(InviteError):
            invitecode.decode(bad, now=0)
    for n in (5, 10, 40, len(code) - 4):
        with pytest.raises(InviteError, match="incomplete or mistyped"):
            invitecode.decode(code[:n], now=0)


@pytest.mark.parametrize("mutate, msg", [
    (lambda b: bytes([b[0] | 0x80]) + b[1:], "newer Disnuts"),          # a flag this version doesn't know
    (lambda b: b + b"x", "incomplete or mistyped"),                      # trailing junk (with a good CRC)
    (lambda b: b[:-3], "incomplete or mistyped"),                        # cut short (with a good CRC)
    (lambda b: b[:101] + bytes([40]) + b[102:], "network settings"),     # prefix /40
    (lambda b: b[:102] + bytes([9]) + b[103:], "network settings"),      # unknown endpoint kind
])
def test_dn2_forged_with_good_checksum_is_refused(profile, mutate, msg):
    code = invitecode.encode(profile)
    with pytest.raises(InviteError, match=msg):
        invitecode.decode(_dn2(mutate(_body(code))))


def test_dn2_forged_bad_values_hit_validation(profile):
    profile["name"] = "bad name!"
    with pytest.raises(InviteError, match="damaged \\(name\\)"):
        invitecode.decode(invitecode.encode(profile))
    profile["name"] = "alice"
    profile["server_url"] = "http://10.99.0.1:7787"
    with pytest.raises(InviteError, match="damaged \\(server address\\)"):
        invitecode.decode(invitecode.encode(profile))
    profile["server_url"] = "https://10.99.0.1:7787"
    profile["login"] = {}
    with pytest.raises(InviteError, match="damaged \\(login\\)"):
        invitecode.decode(invitecode.encode(profile))


def test_dn2_expired(profile):
    profile["login"] = {"invite": "ABCD-EFGH-JKMN"}
    with pytest.raises(InviteError, match="expired on"):
        invitecode.decode(invitecode.encode(profile, time.time() - 60))
