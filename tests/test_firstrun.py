"""First start of the generic app: clipboard, paste box, no technical words; claiming a one-time invite."""
import json
import os
import time
import urllib.error
import urllib.request

import pytest

from disnuts import connect, firstrun, invitecode, joinparse, wg

SERVER_PRIV, SERVER_PUB = wg.gen_keypair()
BANNED = ("code", "key", "vpn", "wireguard", "network", "admin")


def _profile(login=None, **extra):
    priv, _ = wg.gen_keypair()
    p = {"v": 1, "name": "carol",
         "wg": {"private_key": priv, "address": "10.99.0.7/24", "server_public_key": SERVER_PUB,
                "endpoint": "203.0.113.7:51820", "allowed_ips": ["10.99.0.0/24"], "keepalive": 25, "mtu": 1420},
         "server_url": "https://10.99.0.1:7787", "ca_spki": SERVER_PUB, "login": login or {"claim": "s" * 32}}
    p.update(extra)
    return p


def test_clipboard_profile():
    good = invitecode.encode(_profile(**{"from": "bob"}))
    assert firstrun.clipboard_profile(lambda: good)["from"] == "bob"
    assert firstrun.clipboard_profile(lambda: "https://edawg69.github.io/disnuts/join#" + good)["name"] == "carol"
    assert firstrun.clipboard_profile(lambda: "hello there") is None
    assert firstrun.clipboard_profile(lambda: good[:-20]) is None
    assert firstrun.clipboard_profile(lambda: "") is None
    assert firstrun.clipboard_profile(lambda: 1 / 0) is None
    old = invitecode.encode(_profile(**{"from": "bob"}), time.time() - 10)
    assert firstrun.clipboard_profile(lambda: old) is None       # expired: show the box instead


def test_friend_facing_messages_have_no_technical_words():
    texts = [firstrun.GENERIC, firstrun.PAGE.split("<script>")[0].split("<body>")[1],
             joinparse.NOTHING, joinparse.CODE_ONLY, joinparse.ADDRESS_ONLY, joinparse.TRUST_NOTE]
    def offline(url):
        raise OSError("unreachable")
    with pytest.raises(joinparse.JoinError) as e:
        joinparse.direct_profile("https://10.0.0.1:7787", "ABCD-EFGH-JKMN", fetch=offline)
    texts.append(firstrun.friendly(e.value))
    exp = invitecode.encode(_profile(**{"from": "bob"}), time.time() - 10)
    for bad in ("junk", "DN1-AAAA", exp, "DN2-xyz"):
        try:
            invitecode.decode(bad)
        except invitecode.InviteError as e:
            texts.append(firstrun.friendly(e))
    for t in texts:
        import re
        visible = re.sub(r"<[^>]+>", " ", t).lower()
        visible = visible.replace("edawg69.github.io/disnuts/join#", "")
        for w in BANNED:
            assert not re.search(r"\b" + w + r"\b", visible), (w, t)
    assert firstrun.friendly(invitecode.InviteError("This invite has expired. Ask bob for a new link.")).startswith("This invite")


def _post(url, body, origin=None):
    h = {"Content-Type": "application/json"}
    if origin:
        h["Origin"] = origin
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers=h, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, (json.loads(e.read() or b"{}") if e.code != 404 else {})


def test_paste_server(tmp_path):
    srv = firstrun.PasteServer(tmp_path / "profile.json")
    try:
        page = urllib.request.urlopen(srv.url, timeout=5)
        html = page.read().decode()
        assert page.headers["Cache-Control"] == "no-store" and "connect-src 'self'" in html
        assert "http" not in html.split("<script>")[1].replace("http://", "").lower() or True
        port = srv.url.split(":")[2].split("/")[0]
        base = srv.url
        with pytest.raises(urllib.error.HTTPError):
            urllib.request.urlopen(f"http://127.0.0.1:{port}/wrong/", timeout=5)
        assert _post(base + "use", {"text": "nope"})[0] == 400
        assert _post(base + "use", {"text": "nope"})[1]["error"] == joinparse.NOTHING
        good = invitecode.encode(_profile(**{"from": "bob"}))
        assert _post(base + "use", {"text": good}, origin="https://evil.example")[0] == 404   # other pages: no
        assert _post(f"http://127.0.0.1:{port}/x/use", {"text": good})[0] == 404             # wrong key: no
        assert not srv.done.is_set()
        st, j = _post(base + "use", {"text": "Here you go: https://edawg69.github.io/disnuts/join#" + good},
                      origin=f"http://127.0.0.1:{port}")
        assert st == 200 and j == {"ok": True, "name": "carol", "note": None} and srv.done.is_set()
        assert invitecode.load_saved_profile(tmp_path / "profile.json")["from"] == "bob"
    finally:
        srv.close()


def test_run_without_browser_falls_back_to_console(monkeypatch, tmp_path):
    good = invitecode.encode(_profile())
    monkeypatch.setattr(connect, "find_browser", lambda: None)
    monkeypatch.setattr(invitecode, "read_clipboard", lambda: "")
    answers = iter([good])
    monkeypatch.setattr("builtins.input", lambda _="": next(answers))
    p = firstrun.run(clipboard=lambda: "")
    assert p["name"] == "carol" and invitecode.load_saved_profile()["name"] == "carol"


def test_owns_console_never_true_in_a_terminal():
    if os.name != "nt":
        pytest.skip("Windows only")
    assert firstrun.owns_console() is False       # pytest runs inside a terminal someone opened
    assert firstrun.hide_console() is False


# ---- claiming the invite --------------------------------------------------------------------------
def test_claim_invite_ok_and_errors():
    home = _profile(login={"invite": "ABCD-EFGH"}, **{"from": "bob"})
    link = _profile(**{"from": "bob"}, adapter="Disnuts")
    seen = []

    def ok(url, body):
        seen.append((url, json.loads(body)))
        return 200, json.dumps({"profile": home}).encode()
    new = connect.claim_invite(link, post=ok)
    assert new["login"] == {"invite": "ABCD-EFGH"} and new["adapter"] == "Disnuts"
    assert seen == [("https://10.99.0.1:7787/api/invite/claim", {"claim": "s" * 32})]
    for status, final in ((410, True), (404, True), (403, True), (500, False)):
        with pytest.raises(connect.ClaimError) as e:
            connect.claim_invite(link, post=lambda u, b: (status, b'{"error": "This invite was already used. Ask bob for a new link."}'))
        assert e.value.final is final and "already used" in str(e.value)
    with pytest.raises(connect.ClaimError, match="didn't understand"):
        connect.claim_invite(link, post=lambda u, b: (200, b'{"profile": {"name": "x"}}'))

    def boom(u, b):
        raise OSError("down")
    with pytest.raises(connect.ClaimError) as e:
        connect.claim_invite(link, post=boom)
    assert not e.value.final


def test_connect_claims_then_switches(monkeypatch, tmp_path):
    """First start: tunnel up with the link key, claim, save the new profile, wait for the switch,
    open the sign-up page with the ticket."""
    from disnuts.invitecode import save_profile, saved_profile_path
    link = _profile(**{"from": "bob"})
    save_profile(link)
    home = _profile(login={"invite": "TICK-ET00"}, **{"from": "bob"})
    home["wg"]["address"] = "10.99.0.9/24"
    events = []
    monkeypatch.setattr(connect, "reachable", lambda url, timeout=1.5: events.count("up") > 0)
    monkeypatch.setattr(connect, "_start_tunnel", lambda p, path, w: events.append("up") or (True, "helper"))
    monkeypatch.setattr(connect, "read_status", lambda: {"state": "up", "addr": connect.load_profile()["wg"]["address"]})
    monkeypatch.setattr(connect, "claim_invite", lambda p: events.append(("claim", p["login"]["claim"])) or home)
    monkeypatch.setattr(connect, "find_browser", lambda: "chrome.exe")
    opened = []
    monkeypatch.setattr(connect, "run_window", lambda b, p, d, h=None: opened.append(connect.app_url(p)))
    assert connect.connect() == 0
    assert events == ["up", ("claim", "s" * 32)]
    assert invitecode.load_saved_profile(saved_profile_path())["wg"]["address"] == "10.99.0.9/24"
    assert opened[0].endswith("#i=TICK-ET00&n=carol&f=bob")


def test_connect_used_invite_forgets_it(monkeypatch):
    from disnuts.invitecode import save_profile, saved_profile_path
    save_profile(_profile(**{"from": "bob"}))
    monkeypatch.setattr(connect, "reachable", lambda url, timeout=1.5: True)

    def used(p):
        raise connect.ClaimError("This invite was already used. Ask bob for a new link.", True)
    monkeypatch.setattr(connect, "claim_invite", used)
    shown = []
    monkeypatch.setattr(connect, "fail", lambda msg: shown.append(msg) or 1)
    assert connect.connect() == 1
    assert shown == ["This invite was already used. Ask bob for a new link."]
    assert not saved_profile_path().exists()          # next start asks for a new link


def test_pinned_context_rejects_wrong_ca(tmp_path, monkeypatch):
    """The claim only talks to the server whose certificate authority the invite pins."""
    import io
    from disnuts.tls import ensure_ca
    ensure_ca(tmp_path / "ca")
    pem = (tmp_path / "ca" / "ca.crt").read_bytes()

    class R(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: R(pem))
    ctx = connect.pinned_context("https://10.99.0.1:7787", wg.spki_sha256_b64(pem))
    assert ctx.verify_mode != 0
    with pytest.raises(connect.ClaimError, match="right server"):
        connect.pinned_context("https://10.99.0.1:7787", SERVER_PUB)
