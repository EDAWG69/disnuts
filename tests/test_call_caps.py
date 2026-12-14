"""Bigger calls: up to 12 people in a voice channel (each channel can allow fewer), at most 4 watching one share."""
import asyncio
import re
from pathlib import Path

from disnuts import hangout
from test_server import cfg, cli, make_user  # noqa: F401  (fixtures)

WEB = Path(__file__).resolve().parent.parent / "disnuts"
APP_JS = (WEB / "web" / "app.js").read_text(encoding="utf-8")
LEGACY = (WEB / "hangout.html").read_text(encoding="utf-8")


def test_cap_numbers():
    assert hangout.MAX_VOICE == 12
    assert hangout.MAX_SHARE_VIEWERS == 4
    assert hangout.voice_full_msg() == "Voice is full (12/12). Try again when someone leaves."
    assert hangout.voice_full_msg("duos", 2) == "duos is full (2/2). Try again when someone leaves."


async def join(cli, h, room=None):
    s = (await (await cli.post("/api/hangout/session", headers=h)).json())["session"]
    ws = await cli.ws_connect(f"/hangout/ws?s={s}" + (f"&room={room}" if room else ""))
    return ws, await asyncio.wait_for(ws.receive_json(), 3)


async def test_twelve_join_thirteenth_is_refused(cli):
    socks = []
    for i in range(12):
        ws, w = await join(cli, await make_user(cli, f"p{i}"))
        assert w["type"] == "welcome", w
        assert len(w["peers"]) == i
        assert w["voice_max"] == 12 and w["share_max"] == 4
        socks.append(ws)
    ninth, err = await join(cli, await make_user(cli, "late"))
    assert err == {"type": "error", "error": "squad is full (12/12). Try again when someone leaves."}
    await asyncio.wait_for(ninth.receive(), 3)
    assert ninth.closed
    # the voice list tells the app the limit, and nobody extra is counted
    vm = hangout.voice_msg(cli.server.app)
    assert vm["max"] == 12 and len(vm["peers"]) == 12
    # one leaves: there's room again
    await socks.pop().close()
    for _ in range(50):
        if len(hangout.voice_msg(cli.server.app)["peers"]) == 11:
            break
        await asyncio.sleep(0.02)
    again, w = await join(cli, await make_user(cli, "late2"))
    assert w["type"] == "welcome" and len(w["peers"]) == 11
    for ws in socks + [ninth, again]:
        await ws.close()


async def test_cap_is_per_channel(cli):
    host = await make_user(cli, "host")
    await cli.post("/api/channels", headers=host, json={"name": "duos", "kind": "voice"})
    socks = [(await join(cli, await make_user(cli, f"s{i}")))[0] for i in range(12)]
    ws, w = await join(cli, host, "duos")          # squad is full, duos is not
    assert w["type"] == "welcome" and w["room"] == "duos"
    for s in socks + [ws]:
        await s.close()


async def test_viewer_count_is_relayed_and_bounded(cli):
    a, wa = await join(cli, await make_user(cli, "alice"))
    b, wb = await join(cli, await make_user(cli, "bob"))
    await asyncio.wait_for(a.receive_json(), 3)                     # peer-joined
    await b.send_json({"type": "state", "mic": True, "sharing": True, "screen_stream": "s1", "viewers": 3})
    st = await asyncio.wait_for(a.receive_json(), 3)
    assert st["peer"]["viewers"] == 3 and st["peer"]["sharing"] is True
    await b.send_json({"type": "state", "mic": True, "sharing": True, "screen_stream": "s1", "viewers": 999})
    assert (await asyncio.wait_for(a.receive_json(), 3))["peer"]["viewers"] == 12
    await b.send_json({"type": "state", "mic": True, "sharing": True, "screen_stream": "s1", "viewers": "lots"})
    assert (await asyncio.wait_for(a.receive_json(), 3))["peer"]["viewers"] == 0
    await b.send_json({"type": "state", "mic": True, "sharing": False, "viewers": 4})   # not sharing: nobody watches
    assert (await asyncio.wait_for(a.receive_json(), 3))["peer"]["viewers"] == 0
    # a newcomer sees the count in the welcome list
    await b.send_json({"type": "state", "mic": True, "sharing": True, "screen_stream": "s1", "viewers": 2})
    await asyncio.wait_for(a.receive_json(), 3)
    c, wc = await join(cli, await make_user(cli, "carol"))
    assert {p["name"]: p["viewers"] for p in wc["peers"]} == {"alice": 0, "bob": 2}
    for s in (a, b, c):
        await s.close()


def test_app_share_goes_only_to_people_who_ask():
    # a new peer gets no screen tracks; only granted spots do, and at most SHARE_MAX of them
    start = APP_JS[APP_JS.index("function startPeer(rec)"):APP_JS.index("function mungeOpus")]
    assert "addScreenTo" not in start
    fill = APP_JS[APP_JS.index("function fillSlots()"):]
    fill = fill[:fill.index("\n}\n")]
    assert "SHARE_MAX - viewerCount()" in fill and "screenFull: true" in fill
    # a freed spot (stop watching, or leaving) goes to the next in line
    assert "if (rec.screenSlot) { revokeSlot(rec); fillSlots(); }" in APP_JS
    assert "if (rec.screenSlot) fillSlots();" in APP_JS
    # the channel list and the full message use the server's limit
    assert '"/" + cap' in APP_JS and '" is full ("' in APP_JS and "function chCap(c)" in APP_JS
    assert not re.search(r'"/4<', APP_JS)
    # the old standalone hangout page follows the same rule
    assert "function fillSlots()" in LEGACY and "screenWant" in LEGACY


async def _voice_channel(cli, host, name):
    r = await cli.post("/api/channels", headers=host, json={"name": name, "kind": "voice"})
    assert r.status == 200, await r.text()
    return (await r.json())["channel"]


async def test_channel_user_limit(cli):
    host = await make_user(cli, "host")                       # first user: the admin
    ch = await _voice_channel(cli, host, "duos")
    assert ch["user_limit"] == 0                               # no limit of its own: up to MAX_VOICE
    r = await cli.patch(f"/api/channels/{ch['id']}", headers=host, json={"user_limit": 2})
    assert r.status == 200 and (await r.json())["channel"]["user_limit"] == 2
    a, wa = await join(cli, host, "duos")
    b, wb = await join(cli, await make_user(cli, "bob"), "duos")
    assert wa["type"] == wb["type"] == "welcome"
    c, err = await join(cli, await make_user(cli, "carol"), "duos")
    assert err == {"type": "error", "error": "duos is full (2/2). Try again when someone leaves."}
    # lowering it below who's there kicks nobody; it only stops new joins
    r = await cli.patch(f"/api/channels/{ch['id']}", headers=host, json={"user_limit": 1})
    assert r.status == 200
    await asyncio.sleep(0.05)
    assert sum(1 for p in hangout.voice_msg(cli.server.app)["peers"] if p["room"] == "duos") == 2
    # back to no limit: room again
    await cli.patch(f"/api/channels/{ch['id']}", headers=host, json={"user_limit": 0})
    d, wd = await join(cli, await make_user(cli, "dave"), "duos")
    assert wd["type"] == "welcome"
    for s in (a, b, c, d):
        await s.close()


async def test_channel_user_limit_rules(cli):
    host = await make_user(cli, "host")
    ch = await _voice_channel(cli, host, "duos")
    url = f"/api/channels/{ch['id']}"
    for bad in (13, -1, "lots", True, 2.5):
        r = await cli.patch(url, headers=host, json={"user_limit": bad})
        assert r.status == 400, bad
    other = await make_user(cli, "bob")                       # not the creator, not the host
    assert (await cli.patch(url, headers=other, json={"user_limit": 3})).status == 403
    general = next(c for c in (await (await cli.get("/api/channels", headers=host)).json())["channels"]
                   if c["kind"] == "text")
    r = await cli.patch(f"/api/channels/{general['id']}", headers=host, json={"user_limit": 3})
    assert r.status == 400 and "voice" in (await r.json())["error"]


def test_user_limit_column_added_to_old_databases(tmp_path):
    import sqlite3
    from disnuts.db import DB
    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    con.executescript("CREATE TABLE channels (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, kind TEXT NOT NULL DEFAULT 'text', "
                      "category_id INTEGER, topic TEXT NOT NULL DEFAULT '', position INTEGER NOT NULL DEFAULT 0, "
                      "created_by INTEGER, created_at REAL NOT NULL);"
                      "INSERT INTO channels (name, kind, created_at) VALUES ('squad', 'voice', 0);")
    con.commit(); con.close()
    db = DB(path)
    assert db.channel("squad")["user_limit"] == 0
    assert DB.voice_limit(db.channel("squad")) == 12
    db.close()
