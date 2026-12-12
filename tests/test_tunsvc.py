"""The tunnel service's input rules (never installed here: the logic runs in-process with a fake adapter)."""
import json
import os
import secrets
import threading

import pytest

from disnuts import tunnel, tunsvc, wg
from disnuts.tunsvc import Client, Manager, Refused, handle

PRIV, PUB = wg.gen_keypair()


def _profile(**wgx):
    w = {"private_key": PRIV, "address": "10.99.0.7/24", "server_public_key": PUB, "endpoint": "203.0.113.7:51820",
         "allowed_ips": ["10.99.0.0/24"], "keepalive": 25, "mtu": 1420}
    w.update(wgx)
    return {"v": 1, "name": "carol", "wg": w, "server_url": "https://10.99.0.1:7787", "ca_spki": PUB,
            "login": {"token": "t" * 40}}


class FakeTunnel:
    log = []

    def up(self, w):
        FakeTunnel.log.append(("up", w["address"]))

    def close(self):
        FakeTunnel.log.append(("close",))


@pytest.fixture
def mgr():
    FakeTunnel.log = []
    watched = []
    m = Manager(make_tunnel=FakeTunnel, watch=lambda pid, then: watched.append((pid, then)))
    m.watched = watched
    return m


def client(data: bytes | Exception, sid="S-1-5-21-1", pid=100, path=r"C:\Users\x\AppData\Local\Disnuts\profile.json"):
    def read(p):
        assert p == path                      # only ever the caller's own profile file
        if isinstance(data, Exception):
            raise data
        return data
    return Client(sid, pid, path, read)


def req(**kw) -> bytes:
    return json.dumps(kw).encode()


# ---- check_wg -------------------------------------------------------------------------------------------
@pytest.mark.parametrize("field,value", [
    ("address", "8.8.8.8/24"),                 # public
    ("address", "10.99.0.7/8"),                # too wide: would route a whole /8
    ("address", "10.99.0.7/31"),
    ("address", "10.99.0.0/24"),               # network address itself
    ("address", "fd00::2/64"),
    ("address", "127.0.0.5/24"),
    ("address", "169.254.3.4/16"),
    ("allowed_ips", ["0.0.0.0/0"]),            # take over all traffic
    ("allowed_ips", ["10.0.0.0/8"]),
    ("allowed_ips", ["1.2.3.0/24"]),
    ("allowed_ips", []),
    ("allowed_ips", ["10.99.0.0/24"] * 5),
    ("allowed_ips", "10.99.0.0/24"),
    ("endpoint", "host:0"),
    ("endpoint", "host"),
    ("endpoint", "bad host:51820"),
    ("endpoint", "a;calc.exe:51820"),
    ("endpoint", "[::1]:51820"),
    ("private_key", "short"),
    ("server_public_key", "A" * 44),
    ("keepalive", -1),
    ("keepalive", "25"),
    ("mtu", 9000),
])
def test_check_wg_refuses(field, value):
    w = _profile()["wg"]
    w[field] = value
    with pytest.raises(ValueError):
        tunnel.check_wg(w)


def test_check_wg_accepts_what_disnuts_makes():
    w = tunnel.check_wg(_profile()["wg"])
    assert w["address"] == "10.99.0.7/24" and w["allowed_ips"] == ["10.99.0.0/24"]
    assert tunnel.check_wg(_profile(endpoint="home.example.net:51820", address="100.64.3.2/16",
                                    allowed_ips=["100.64.0.0/16"])["wg"])
    assert tunnel.check_wg(_profile(address="192.168.77.2/24", allowed_ips=["192.168.77.0/24"])["wg"])


# ---- requests ---------------------------------------------------------------------------------------------
def test_up_status_down(mgr):
    c = client(json.dumps(_profile()).encode())
    assert handle(req(op="up"), c, mgr) == {"ok": True, "state": "up", "address": "10.99.0.7/24"}
    assert FakeTunnel.log == [("up", "10.99.0.7/24")]
    assert handle(req(op="status"), c, mgr)["state"] == "up"
    assert handle(req(op="up", profile=c.profile_path.upper()), c, mgr)["ok"]      # same path, other case
    assert handle(req(op="down"), c, mgr) == {"ok": True, "state": "down"}
    assert handle(req(op="status"), c, mgr) == {"ok": True, "state": "down"}


@pytest.mark.parametrize("raw", [
    b"", b"x" * 5000, b"not json", b"[1,2]", req(op="run"), req(op="up", cmd="calc.exe"),
    req(op="up", profile=5), req(op="up", profile=r"C:\Windows\System32\config\SAM"),
    req(op="up", profile=r"C:\Users\other\AppData\Local\Disnuts\profile.json"),
    req(op="up", profile=r"C:\Users\x\AppData\Local\Disnuts\..\..\Roaming\profile.json"),
    "\u00ff".encode("latin-1"),
])
def test_bad_requests_refused(mgr, raw):
    r = handle(raw, client(json.dumps(_profile()).encode()), mgr)
    assert r["ok"] is False and FakeTunnel.log == []


@pytest.mark.parametrize("data", [
    b"", b"{", b"[]", json.dumps(_profile(address="8.8.8.8/24")).encode(),
    json.dumps(_profile(allowed_ips=["0.0.0.0/0"])).encode(),
    json.dumps({**_profile(), "server_url": "http://10.99.0.1"}).encode(),
    json.dumps({**_profile(), "login": {}}).encode(),
    b" " * (tunsvc.MAX_PROFILE + 1),
    OSError("access denied"),                       # e.g. a link to a file the caller can't read
])
def test_bad_profiles_refused(mgr, data):
    r = handle(req(op="up"), client(data), mgr)
    assert r["ok"] is False and FakeTunnel.log == []


def test_one_owner_at_a_time(mgr):
    good = json.dumps(_profile()).encode()
    a, b = client(good, sid="S-1-5-21-A", pid=1), client(good, sid="S-1-5-21-B", pid=2)
    assert handle(req(op="up"), a, mgr)["ok"]
    assert handle(req(op="up"), b, mgr) == {"ok": False, "error": "Disnuts is in use by another account on this PC"}
    assert handle(req(op="down"), b, mgr)["ok"] is False
    assert handle(req(op="status"), b, mgr) == {"ok": True, "state": "busy"}       # no details for others
    assert mgr.owner == ("S-1-5-21-A", 1)
    # the tunnel goes down when the owner's app process exits
    pid, then = mgr.watched[0]
    assert pid == 1
    then()
    assert mgr.owner is None and FakeTunnel.log[-1] == ("close",)
    assert handle(req(op="up"), b, mgr)["ok"]


def test_reconfigure_same_owner(mgr):
    c = client(json.dumps(_profile()).encode())
    handle(req(op="up"), c, mgr)
    c2 = client(json.dumps(_profile(address="10.99.0.9/24")).encode())   # swapped to their own key
    assert handle(req(op="up"), c2, mgr)["address"] == "10.99.0.9/24"
    assert FakeTunnel.log == [("up", "10.99.0.7/24"), ("close",), ("up", "10.99.0.9/24")]
    assert len(mgr.watched) == 1               # same process: one watcher


def test_failed_adapter_is_reported(mgr):
    class Broken(FakeTunnel):
        def up(self, w):
            raise OSError("driver blocked")
    mgr.make_tunnel = Broken
    r = handle(req(op="up"), client(json.dumps(_profile()).encode()), mgr)
    assert r == {"ok": False, "error": "couldn't start the adapter (OSError)"} and mgr.owner is None


# ---- the real pipe, in this process (no service installed) ---------------------------------------------------
@pytest.mark.skipif(os.name != "nt", reason="Windows named pipes")
def test_real_pipe_roundtrip(mgr, tmp_path):
    name = r"\\.\pipe\disnuts-test-" + secrets.token_hex(6)
    good = tmp_path / "profile.json"
    good.write_text(json.dumps(_profile()), encoding="utf-8")
    seen = {}

    def caller(k, a, h):
        c = tunsvc._caller(k, a, h)               # the real impersonation: who is it, where's their profile
        seen["path"], seen["sid"], seen["pid"] = c.profile_path, c.sid, c.pid
        return Client(c.sid, c.pid, c.profile_path, lambda p: good.read_bytes())   # never the real file

    srv = tunsvc.PipeServer(mgr, name=name, caller=caller)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        # a second server can't take over the name
        with pytest.raises(OSError):
            tunsvc.PipeServer(mgr, name=name)
        r = tunsvc.request("up", name=name, expect_pid=os.getpid())
        assert r == {"ok": True, "state": "up", "address": "10.99.0.7/24"}
        assert seen["pid"] == os.getpid() and seen["sid"].startswith("S-1-5-")
        assert seen["path"].lower() == os.path.join(os.environ["LOCALAPPDATA"], "Disnuts", "profile.json").lower()
        # a squatter's pipe (server process isn't the service) is ignored
        assert tunsvc.request("status", name=name, expect_pid=os.getpid() + 1)["ok"] is False
        assert tunsvc.request("down", name=name, expect_pid=os.getpid()) == {"ok": True, "state": "down"}
    finally:
        srv.stop()
        t.join(5)
    assert not t.is_alive()


def test_service_not_installed_means_fallback():
    if os.name != "nt":
        pytest.skip("Windows only")
    assert tunsvc.request("status", name=r"\\.\pipe\disnuts-nobody-" + secrets.token_hex(4))["ok"] is False


def test_service_only_registers_from_program_files(monkeypatch, tmp_path):
    monkeypatch.setenv("ProgramFiles", r"C:\Program Files")
    monkeypatch.setenv("ProgramW6432", r"C:\Program Files")
    monkeypatch.setenv("ProgramFiles(x86)", r"C:\Program Files (x86)")
    assert tunsvc._protected_location(tunsvc.Path(r"C:\Program Files\Disnuts\disnuts.exe"))
    assert not tunsvc._protected_location(tunsvc.Path(r"C:\Users\x\Downloads\disnuts.exe"))
    assert not tunsvc._protected_location(tunsvc.Path(r"C:\Program Files Evil\disnuts.exe"))
    with pytest.raises(SystemExit, match="Program Files"):
        tunsvc.install_service(tmp_path / "disnuts.exe")     # refused before touching the service manager
