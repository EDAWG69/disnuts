import asyncio
import hashlib
import os
import time

import pytest

from disnuts.config import ServerConfig, normalize_server_url
from disnuts.db import DB, InviteError
from disnuts.server import DB_KEY, create_app


@pytest.fixture
def cfg(tmp_path):
    return ServerConfig(data_dir=tmp_path / "data", low_priority=False)


@pytest.fixture
async def cli(aiohttp_client, cfg):
    app = create_app(cfg, sweep_seconds=0.2)
    return await aiohttp_client(app)


def db_of(cli) -> DB:
    return cli.server.app[DB_KEY]


async def make_user(cli, name):
    code, _ = db_of(cli).create_invite(5)
    r = await cli.post("/api/join", json={"code": code, "name": name})
    assert r.status == 200, await r.text()
    tok = (await r.json())["token"]
    return {"Authorization": f"Bearer {tok}"}


# ---- invite / auth ---------------------------------------------------------------------
def test_invite_single_use(tmp_path):
    db = DB(tmp_path / "x.db")
    code, _ = db.create_invite(5)
    tok = db.redeem_invite(code, "alice")
    assert db.user_by_token(tok)["name"] == "alice"
    with pytest.raises(InviteError):
        db.redeem_invite(code, "bob")


def test_invite_code_forgiving_format(tmp_path):
    db = DB(tmp_path / "x.db")
    code, _ = db.create_invite(5)
    assert db.redeem_invite(" " + code.lower().replace("-", " ") + " ", "bob")


def test_invite_expires(tmp_path):
    db = DB(tmp_path / "x.db")
    code, _ = db.create_invite(minutes=-1)
    with pytest.raises(InviteError):
        db.redeem_invite(code, "bob")


def test_name_taken_does_not_burn_code(tmp_path):
    db = DB(tmp_path / "x.db")
    db.redeem_invite(db.create_invite(5)[0], "alice")
    code, _ = db.create_invite(5)
    with pytest.raises(InviteError):
        db.redeem_invite(code, "ALICE")
    assert db.redeem_invite(code, "bob")


def test_bad_names(tmp_path):
    db = DB(tmp_path / "x.db")
    code, _ = db.create_invite(5)
    for bad in ("", "a b", "x" * 30, "../etc"):
        with pytest.raises(InviteError):
            db.redeem_invite(code, bad)


def test_tokens_stored_hashed(tmp_path):
    db = DB(tmp_path / "x.db")
    tok = db.redeem_invite(db.create_invite(5)[0], "alice")
    stored = db.conn.execute("SELECT token_hash FROM users").fetchone()[0]
    assert tok not in stored


def test_normalize_url():
    assert normalize_server_url("100.1.2.3") == "http://100.1.2.3:7787"
    assert normalize_server_url("http://box:9000/") == "http://box:9000"
    assert normalize_server_url("my-pc") == "http://my-pc:7787"


async def test_health_is_public(cli):
    r = await cli.get("/api/health")
    assert r.status == 200 and (await r.json())["ok"]


async def test_api_requires_token(cli):
    for path in ("/api/channels", "/api/messages", "/api/clips", "/api/me"):
        assert (await cli.get(path)).status == 401
    assert (await cli.get("/api/me", headers={"Authorization": "Bearer nope"})).status == 401
    assert (await cli.get("/ws")).status == 401


async def test_join_endpoint(cli):
    h = await make_user(cli, "alice")
    me = await (await cli.get("/api/me", headers=h)).json()
    assert me["name"] == "alice"
    r = await cli.post("/api/join", json={"code": "AAAA-BBBB-CCCC", "name": "x"})
    assert r.status == 403


async def test_kick_revokes_token_and_drops_socket(cli):
    h = await make_user(cli, "bob")
    ws = await cli.ws_connect("/ws", headers=h)
    assert db_of(cli).kick("bob")
    assert (await cli.get("/api/me", headers=h)).status == 401
    msg = await asyncio.wait_for(ws.receive_json(), 3)
    assert msg["type"] == "error"
    await asyncio.wait_for(ws.receive(), 3)
    assert ws.closed


# ---- chat -------------------------------------------------------------------------------
async def test_messages_and_channels(cli):
    h = await make_user(cli, "alice")
    r = await cli.post("/api/messages", headers=h, json={"channel": "#general", "text": "hi"})
    assert r.status == 200
    await cli.post("/api/messages", headers=h, json={"channel": "pubg", "text": "drop school"})
    msgs = (await (await cli.get("/api/messages?channel=general", headers=h)).json())["messages"]
    assert [m["text"] for m in msgs] == ["hi"]
    chans = [c["channel"] for c in (await (await cli.get("/api/channels", headers=h)).json())["channels"]]
    assert chans == ["general", "clips", "plans", "pubg", "squad"]   # seeded ones, then the new one; voice last
    after = (await (await cli.get(f"/api/messages?channel=general&after={msgs[0]['id']}", headers=h)).json())
    assert after["messages"] == []
    assert (await cli.post("/api/messages", headers=h, json={"channel": "bad name!", "text": "x"})).status == 400
    assert (await cli.post("/api/messages", headers=h, json={"channel": "general", "text": "  "})).status == 400


async def test_websocket_live_chat(cli):
    he = await make_user(cli, "alice")
    hc = await make_user(cli, "bob")
    a = await cli.ws_connect("/ws", headers=he)
    b = await cli.ws_connect("/ws", headers=hc)
    await a.send_json({"type": "join", "channel": "general"})
    await b.send_json({"type": "join", "channel": "general"})
    assert (await a.receive_json())["type"] == "joined"
    assert (await b.receive_json())["type"] == "joined"
    await a.send_json({"type": "say", "text": "gg"})
    got = await asyncio.wait_for(b.receive_json(), 3)
    assert got["message"]["user"] == "alice" and got["message"]["text"] == "gg"
    # HTTP posts reach sockets too; other channels don't
    await cli.post("/api/messages", headers=hc, json={"channel": "other", "text": "secret"})
    await cli.post("/api/messages", headers=hc, json={"channel": "general", "text": "yo"})
    got = await asyncio.wait_for(a.receive_json(), 3)
    assert got["message"]["text"] in ("gg", "yo")
    if got["message"]["text"] == "gg":
        got = await asyncio.wait_for(a.receive_json(), 3)
    assert got["message"]["text"] == "yo"
    online = await (await cli.get("/api/online", headers=he)).json()
    assert online["online"] == ["alice", "bob"]
    await a.close()
    await b.close()


# ---- clips ------------------------------------------------------------------------------
async def test_clip_upload_download_roundtrip(cli, cfg):
    h = await make_user(cli, "alice")
    data = os.urandom(3 * 1024 * 1024 + 123)

    async def gen():
        for i in range(0, len(data), 64 * 1024):
            yield data[i:i + 64 * 1024]

    r = await cli.post("/api/clips?name=..%2F..%2Fevil%3Aname.mp4&channel=pubg", headers={**h, "X-File-Size": str(len(data))},
                       data=gen())
    assert r.status == 200, await r.text()
    clip = (await r.json())["clip"]
    assert clip["size"] == len(data)
    assert clip["sha256"] == hashlib.sha256(data).hexdigest()
    assert "/" not in clip["filename"] and ":" not in clip["filename"]
    assert not list(cfg.clips_dir.glob("*.part"))

    r = await cli.get(f"/api/clips/{clip['id']}", headers=h)
    body = await r.read()
    assert body == data and r.headers["X-Sha256"] == clip["sha256"]
    listed = (await (await cli.get("/api/clips", headers=h)).json())["clips"]
    assert listed[0]["id"] == clip["id"]
    msgs = (await (await cli.get("/api/messages?channel=pubg", headers=h)).json())["messages"]
    assert msgs[-1]["kind"] == "clip" and msgs[-1]["clip_id"] == clip["id"]
    assert (await cli.get("/api/clips/nope", headers=h)).status == 404


async def test_incomplete_upload_rejected(cli, cfg):
    h = await make_user(cli, "alice")
    r = await cli.post("/api/clips?name=a.mp4", headers={**h, "X-File-Size": "999"}, data=b"short")
    assert r.status == 400
    assert not any(cfg.clips_dir.iterdir())
    assert (await (await cli.get("/api/clips", headers=h)).json())["clips"] == []


# ---- hangout ------------------------------------------------------------------------------
async def hangout_session(cli, h):
    code = (await (await cli.post("/api/hangout/code", headers=h)).json())["code"]
    r = await cli.post("/hangout/session", json={"code": code})
    assert r.status == 200, await r.text()
    return code, (await r.json())


async def test_hangout_page_is_served(cli):
    r = await cli.get("/hangout")
    assert r.status == 200 and "RTCPeerConnection" in await r.text()
    assert "iceServers: []" in await r.text()


async def test_hangout_code_needs_token(cli):
    assert (await cli.post("/api/hangout/code")).status == 401
    assert (await cli.post("/api/hangout/code", headers={"Authorization": "Bearer nope"})).status == 401


async def test_hangout_code_is_one_time(cli):
    h = await make_user(cli, "alice")
    code, sess = await hangout_session(cli, h)
    assert sess["name"] == "alice" and sess["session"]
    again = await cli.post("/hangout/session", json={"code": code})
    assert again.status == 403
    assert (await cli.post("/hangout/session", json={"code": "made-up"})).status == 403
    assert (await cli.post("/hangout/session", json={})).status == 403


async def test_hangout_ws_rejects_without_session(cli):
    assert (await cli.get("/hangout/ws")).status == 401
    assert (await cli.get("/hangout/ws?s=nope")).status == 401
    h = await make_user(cli, "alice")
    code = (await (await cli.post("/api/hangout/code", headers=h)).json())["code"]
    assert (await cli.get(f"/hangout/ws?s={code}")).status == 401  # a code is not a session
    tok = h["Authorization"][7:]
    assert (await cli.get(f"/hangout/ws?s={tok}")).status == 401  # nor is the raw token


async def test_hangout_signaling_relay(cli):
    _, se = await hangout_session(cli, await make_user(cli, "alice"))
    _, sc = await hangout_session(cli, await make_user(cli, "bob"))
    a = await cli.ws_connect(f"/hangout/ws?s={se['session']}")
    wa = await a.receive_json()
    assert wa["type"] == "welcome" and wa["peers"] == []
    b = await cli.ws_connect(f"/hangout/ws?s={sc['session']}")
    wb = await b.receive_json()
    assert [p["name"] for p in wb["peers"]] == ["alice"]
    joined = await asyncio.wait_for(a.receive_json(), 3)
    assert joined["type"] == "peer-joined" and joined["peer"]["name"] == "bob"
    await b.send_json({"type": "signal", "to": wa["id"], "data": {"description": {"type": "offer", "sdp": "x"}}})
    got = await asyncio.wait_for(a.receive_json(), 3)
    assert got == {"type": "signal", "from": wb["id"], "data": {"description": {"type": "offer", "sdp": "x"}}}
    await b.send_json({"type": "state", "mic": False, "sharing": True, "screen_stream": "s1"})
    st = await asyncio.wait_for(a.receive_json(), 3)
    assert st["peer"]["mic"] is False and st["peer"]["sharing"] is True
    await b.close()
    left = await asyncio.wait_for(a.receive_json(), 3)
    assert left == {"type": "peer-left", "id": wb["id"]}
    await a.close()


async def test_hangout_relays_deafen_and_mute(cli):
    from disnuts.hangout import voice_msg
    _, se = await hangout_session(cli, await make_user(cli, "alice"))
    _, sc = await hangout_session(cli, await make_user(cli, "bob"))
    a = await cli.ws_connect(f"/hangout/ws?s={se['session']}")
    await a.receive_json()
    b = await cli.ws_connect(f"/hangout/ws?s={sc['session']}")
    wb = await b.receive_json()
    assert wb["peers"][0]["deaf"] is False and wb["peers"][0]["muted"] is None   # nothing said yet
    await asyncio.wait_for(a.receive_json(), 3)                                  # peer-joined
    await b.send_json({"type": "state", "mic": False, "deaf": True, "muted": True, "sharing": False})
    st = await asyncio.wait_for(a.receive_json(), 3)
    assert st["peer"]["deaf"] is True and st["peer"]["muted"] is True and st["peer"]["mic"] is False
    bob = [p for p in voice_msg(cli.server.app)["peers"] if p["name"] == "bob"][0]
    assert bob["deaf"] is True and bob["muted"] is True
    await b.send_json({"type": "state", "mic": False, "deaf": False, "muted": False})   # mic off: no mic, not muted
    st = await asyncio.wait_for(a.receive_json(), 3)
    assert st["peer"]["deaf"] is False and st["peer"]["muted"] is False
    # a 1.0.3 page never sends deaf or muted: not deafened, mute unknown, mic as it says
    await a.send_json({"type": "state", "mic": False, "sharing": False})
    st = await asyncio.wait_for(b.receive_json(), 3)
    assert st["peer"]["deaf"] is False and st["peer"]["muted"] is None and st["peer"]["mic"] is False
    await a.close()
    await b.close()


async def test_hangout_kick_drops_session(cli):
    _, s = await hangout_session(cli, await make_user(cli, "bob"))
    ws = await cli.ws_connect(f"/hangout/ws?s={s['session']}")
    await ws.receive_json()
    assert db_of(cli).kick("bob")
    await asyncio.wait_for(ws.receive(), 3)
    assert ws.closed
    assert (await cli.get(f"/hangout/ws?s={s['session']}")).status == 401


def test_hangout_url_choice():
    from disnuts.cli import hangout_url
    local = {"127.0.0.1", "localhost", "100.64.0.1"}
    u, w = hangout_url("http://100.64.0.1:7787", "C", "https://box.tail.ts.net", local)
    assert u == "https://box.tail.ts.net/hangout#t=C" and w is None
    u, w = hangout_url("http://100.64.0.1:7787", "C", None, local)
    assert u == "http://localhost:7787/hangout#t=C" and w is None
    u, w = hangout_url("http://100.1.2.3:7787", "C", None, local)
    assert u == "http://100.1.2.3:7787/hangout#t=C" and "unsafely-treat-insecure-origin-as-secure" in w
    # a login that points at an HTTPS server on this PC keeps https (plain http://localhost never loads there)
    u, w = hangout_url("https://127.0.0.1:7790", "C", None, local)
    assert u == "https://127.0.0.1:7790/hangout#t=C" and w is None
    u, w = hangout_url("https://100.64.0.1:7787", "C", None, local)
    assert u == "https://100.64.0.1:7787/hangout#t=C" and w is None


def test_app_command_keeps_https_login(tmp_path, monkeypatch):
    """`disnuts app` on a PC whose login points at a local HTTPS server opens that https address."""
    from types import SimpleNamespace
    from disnuts import cli, client
    from disnuts.config import save_client_config   # the test's own home (conftest's DISNUTS_HOME)
    save_client_config({"server": "https://127.0.0.1:7790", "name": "ethan", "token": "t"})
    opened = []
    monkeypatch.setattr(client, "require_login", lambda: {"server": "https://127.0.0.1:7790", "name": "ethan", "token": "t"})
    async def fake_api(method, path, c, **kw):
        return {"code": "ABC", "https_url": None}
    monkeypatch.setattr(client, "api", fake_api)
    monkeypatch.setattr(cli, "open_app_window", lambda url, **kw: opened.append(url))
    cli.cmd_app(SimpleNamespace(no_browser=False))
    assert opened == ["https://127.0.0.1:7790/#t=ABC"]

async def test_hangout_host_made_code(cli):
    await make_user(cli, "bob")
    db = db_of(cli)
    code = db.create_hangout_code(db.user_by_name("bob")["id"], 60)
    r = await cli.post("/hangout/session", json={"code": code})
    assert r.status == 200 and (await r.json())["name"] == "bob"
    assert (await cli.post("/hangout/session", json={"code": code})).status == 403
    expired = db.create_hangout_code(db.user_by_name("bob")["id"], -1)
    assert (await cli.post("/hangout/session", json={"code": expired})).status == 403