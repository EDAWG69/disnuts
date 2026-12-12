"""Channels + categories as real records, who may change them, live updates, voice rooms, server name/icon."""
import asyncio
import sqlite3
import time

import pytest

from disnuts.config import ServerConfig
from disnuts.db import DB, NotFound
from disnuts.server import DB_KEY, create_app

from test_server import make_user

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


@pytest.fixture
def cfg(tmp_path):
    return ServerConfig(data_dir=tmp_path / "data", low_priority=False)


@pytest.fixture
async def cli(aiohttp_client, cfg):
    return await aiohttp_client(create_app(cfg, sweep_seconds=0.2))


def names(db, kind=None):
    return [c["name"] for c in db.channels() if kind in (None, c["kind"])]


# ---- db ------------------------------------------------------------------------------------
def test_fresh_server_seeds_defaults(tmp_path):
    db = DB(tmp_path / "x.db")
    assert names(db, "text") == ["general", "clips", "plans"]
    assert names(db, "voice") == ["squad"]
    db.delete_channel(db.channel("plans")["id"])
    db.close()
    assert "plans" not in names(DB(tmp_path / "x.db"))      # seeding happens once, not on every start


def test_migrates_implicit_channels(tmp_path):
    p = tmp_path / "old.db"
    c = sqlite3.connect(p)        # a pre-channels database: channels were just names on messages
    c.executescript("CREATE TABLE messages (id INTEGER PRIMARY KEY, channel TEXT NOT NULL, user TEXT NOT NULL, "
                    "text TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'text', clip_id TEXT, created_at REAL NOT NULL);")
    c.execute("INSERT INTO messages(channel, user, text, created_at) VALUES ('pubg', 'a', 'x', ?)", (time.time(),))
    c.execute("INSERT INTO messages(channel, user, text, created_at) VALUES ('general', 'a', 'y', ?)", (time.time(),))
    c.commit()
    c.close()
    db = DB(p)
    assert names(db, "text") == ["general", "clips", "plans", "pubg"]
    assert [c["messages"] for c in db.channels() if c["name"] == "pubg"] == [1]


def test_create_rename_move_delete(tmp_path):
    db = DB(tmp_path / "x.db")
    cat = db.create_category("Games", created_by=1)
    ch = db.create_channel("#PUBG", "text", cat["id"], "  drop   school ")
    assert ch["name"] == "pubg" and ch["topic"] == "drop school" and ch["category_id"] == cat["id"]
    with pytest.raises(ValueError):
        db.create_channel("pubg")                    # unique
    with pytest.raises(ValueError):
        db.create_channel("bad name!")
    with pytest.raises(ValueError):
        db.create_channel("x", "video")
    with pytest.raises(NotFound):
        db.create_channel("y", category_id=999)
    db.add_message("pubg", "a", "hello")
    new, old = db.update_channel(ch["id"], name="pubg-duos")
    assert old == "pubg" and new["name"] == "pubg-duos"
    assert db.messages("pubg-duos")[0]["text"] == "hello" and db.messages("pubg") == []
    # reorder: general to the bottom of the uncategorised text channels
    db.update_channel(db.channel("general")["id"], position=99)
    assert names(db, "text")[:3] == ["clips", "plans", "general"]
    db.update_channel(db.channel("general")["id"], position=0)
    assert names(db, "text")[0] == "general"
    # move into a category and back out
    db.update_channel(db.channel("clips")["id"], category_id=cat["id"])
    assert db.channel("clips")["category_id"] == cat["id"]
    db.delete_category(cat["id"])
    assert db.categories() == [] and all(c["category_id"] is None for c in db.channels())
    gone, rows = db.delete_channel(db.channel("pubg-duos")["id"])
    assert gone["name"] == "pubg-duos" and len(rows) == 1 and db.messages("pubg-duos") == []
    with pytest.raises(ValueError):
        db.delete_channel(db.channel("general")["id"])     # everyone lands there


def test_categories_reorder_and_rename(tmp_path):
    db = DB(tmp_path / "x.db")
    a, b, c = (db.create_category(n) for n in ("A", "B", "C"))
    db.update_category(c["id"], position=0)
    assert [x["name"] for x in db.categories()] == ["C", "A", "B"]
    db.update_category(a["id"], name="  Alpha  ")
    assert db.category(a["id"])["name"] == "Alpha"
    with pytest.raises(ValueError):
        db.update_category(a["id"], name=" ")
    db.delete_category(c["id"])
    assert [x["position"] for x in db.categories()] == [0, 1]


def test_server_name_rules(tmp_path):
    db = DB(tmp_path / "x.db")
    assert db.server_settings()["server_name"] == "Private server"   # no host yet; never the app's name
    db.redeem_invite(db.create_invite()[0], "ethan")   # the first user is the host
    assert db.server_settings()["server_name"] == "ethan's server"
    db.set_server_setting("server_name", "Disnuts")   # an old server saved the app's name: still the host's
    assert db.server_settings()["server_name"] == "ethan's server"
    assert db.server_settings()["members_can_create_channels"] is True
    db.set_server_setting("server_name", "  The   Lunch Room ")
    assert db.server_settings()["server_name"] == "The Lunch Room"
    for bad in ("", "x" * 41):
        with pytest.raises(ValueError):
            db.set_server_setting("server_name", bad)


# ---- API + permissions -----------------------------------------------------------------------
async def test_api_create_list_and_permissions(cli):
    host = await make_user(cli, "host")
    bob = await make_user(cli, "bob")
    carol = await make_user(cli, "carol")
    r = await cli.post("/api/channels", headers=bob, json={"name": "Raids", "kind": "text", "topic": "tue 8pm"})
    assert r.status == 200, await r.text()
    raids = (await r.json())["channel"]
    assert raids["name"] == "raids"
    j = await (await cli.get("/api/channels", headers=carol)).json()
    assert "raids" in [c["name"] for c in j["channels"]] and j["can_create"] is True
    assert (await cli.post("/api/channels", headers=bob, json={"name": "raids"})).status == 400
    # only the creator or the host changes or deletes it
    assert (await cli.patch(f"/api/channels/{raids['id']}", headers=carol, json={"topic": "x"})).status == 403
    assert (await cli.delete(f"/api/channels/{raids['id']}", headers=carol)).status == 403
    r = await cli.patch(f"/api/channels/{raids['id']}", headers=bob, json={"name": "raid-night", "topic": "wed"})
    assert r.status == 200 and (await r.json())["channel"]["topic"] == "wed"
    gen = cli.server.app[DB_KEY].channel("general")
    assert (await cli.patch(f"/api/channels/{gen['id']}", headers=bob, json={"topic": "mine now"})).status == 403
    assert (await cli.patch(f"/api/channels/{gen['id']}", headers=host, json={"topic": "host can"})).status == 200
    assert (await cli.delete(f"/api/channels/{raids['id']}", headers=host)).status == 200
    assert (await cli.delete(f"/api/channels/{raids['id']}", headers=host)).status == 404
    assert (await cli.delete(f"/api/channels/{gen['id']}", headers=host)).status == 400
    # the host turns member creation off
    assert (await cli.put("/api/server", headers=bob, json={"members_can_create_channels": False})).status == 403
    assert (await cli.put("/api/server", headers=host, json={"members_can_create_channels": False})).status == 200
    assert (await cli.post("/api/channels", headers=bob, json={"name": "nope"})).status == 403
    assert (await cli.post("/api/categories", headers=bob, json={"name": "Nope"})).status == 403
    # ...which also stops a message from making a channel by itself
    assert (await cli.post("/api/messages", headers=bob, json={"channel": "nope", "text": "x"})).status == 400
    assert (await cli.post("/api/channels", headers=host, json={"name": "yes"})).status == 200
    assert (await cli.get("/api/channels")).status == 401


async def test_delete_channel_takes_messages_and_clip_files(cli, cfg):
    host = await make_user(cli, "host")
    bob = await make_user(cli, "bob")
    ch = (await (await cli.post("/api/channels", headers=bob, json={"name": "temp"})).json())["channel"]
    await cli.post("/api/messages", headers=bob, json={"channel": "temp", "text": "bye"})
    r = await cli.post("/api/clips?name=a.mp4&channel=temp", headers=bob, data=b"x" * 100)
    clip = (await r.json())["clip"]
    assert (cfg.clips_dir / f"{clip['id']}.bin").exists()
    r = await cli.delete(f"/api/channels/{ch['id']}", headers=bob)
    assert r.status == 200 and (await r.json())["messages"] == 2
    assert not (cfg.clips_dir / f"{clip['id']}.bin").exists()
    db = cli.server.app[DB_KEY]
    assert db.messages("temp") == [] and db.clip(clip["id"]) is None


async def test_messages_only_to_text_channels(cli):
    bob = await make_user(cli, "bob")
    assert (await cli.post("/api/messages", headers=bob, json={"channel": "squad", "text": "x"})).status == 400
    r = await cli.post("/api/messages", headers=bob, json={"channel": "brand-new", "text": "x"})
    assert r.status == 200                      # members may create channels: a new name makes one
    assert cli.server.app[DB_KEY].channel("brand-new")["kind"] == "text"


async def test_categories_api(cli):
    host = await make_user(cli, "host")
    bob = await make_user(cli, "bob")
    carol = await make_user(cli, "carol")
    cat = (await (await cli.post("/api/categories", headers=bob, json={"name": "Games"})).json())["category"]
    ch = (await (await cli.post("/api/channels", headers=bob, json={"name": "duos", "kind": "voice",
                                                                    "category_id": cat["id"]})).json())["channel"]
    assert ch["category_id"] == cat["id"] and ch["kind"] == "voice"
    assert (await cli.patch(f"/api/categories/{cat['id']}", headers=carol, json={"name": "Mine"})).status == 403
    assert (await cli.patch(f"/api/categories/{cat['id']}", headers=bob, json={"name": "Gaming"})).status == 200
    assert (await cli.delete(f"/api/categories/{cat['id']}", headers=carol)).status == 403
    assert (await cli.delete(f"/api/categories/{cat['id']}", headers=host)).status == 200
    assert cli.server.app[DB_KEY].channel("duos")["category_id"] is None
    # move a channel with PATCH category_id; a missing category is a 404
    assert (await cli.patch(f"/api/channels/{ch['id']}", headers=bob, json={"category_id": 999})).status == 404


async def test_changes_reach_every_open_app(cli):
    host = await make_user(cli, "host")
    bob = await make_user(cli, "bob")
    ws = await cli.ws_connect("/ws", headers=bob)
    await ws.send_json({"type": "watch"})

    async def next_of(kind):
        while True:
            m = await asyncio.wait_for(ws.receive_json(), 3)
            if m["type"] == kind:
                return m

    await next_of("hello")
    ch = (await (await cli.post("/api/channels", headers=host, json={"name": "news"})).json())["channel"]
    m = await next_of("channels")
    assert "news" in [c["name"] for c in m["channels"]] and m["created"] == ch["id"]
    await cli.patch(f"/api/channels/{ch['id']}", headers=host, json={"name": "headlines"})
    m = await next_of("channels")
    assert m["renamed"] == {"from": "news", "to": "headlines"}
    await cli.delete(f"/api/channels/{ch['id']}", headers=host)
    m = await next_of("channels")
    assert m["removed"] == "headlines"
    await cli.put("/api/server", headers=host, json={"name": "Lunch"})
    m = await next_of("channels")
    assert m["server"]["name"] == "Lunch"
    await ws.close()


async def test_server_icon(cli, cfg):
    host = await make_user(cli, "host")
    bob = await make_user(cli, "bob")
    assert (await cli.get("/api/server/icon", headers=bob)).status == 404
    assert (await cli.put("/api/server/icon", headers=bob, data=PNG)).status == 403
    assert (await cli.put("/api/server/icon", headers=host, data=b"<svg>")).status == 400
    assert (await cli.put("/api/server/icon", headers=host, data=PNG[:8] + b"\x00" * 300 * 1024)).status == 413
    r = await cli.put("/api/server/icon", headers=host, data=PNG)
    assert r.status == 200 and (await r.json())["server"]["icon"] == 1
    r = await cli.get("/api/server/icon", headers=bob)
    assert r.status == 200 and await r.read() == PNG and r.headers["Content-Type"] == "image/png"
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert (await cli.get("/api/server/icon")).status == 401          # members only
    assert (await cli.put("/api/server-settings", headers=host, json={"server_icon": 5})).status == 400
    assert (await cli.delete("/api/server/icon", headers=host)).status == 200
    assert (await cli.get("/api/server/icon", headers=bob)).status == 404
    j = await (await cli.get("/api/server", headers=bob)).json()
    assert j["server"]["icon"] is None and j["is_admin"] is False
    assert (await cli.put("/api/server", headers=host, json={"name": ""})).status == 400


# ---- voice rooms ------------------------------------------------------------------------------
async def voice(cli, h, room=None):
    s = (await (await cli.post("/api/hangout/session", headers=h)).json())["session"]
    ws = await cli.ws_connect(f"/hangout/ws?s={s}" + (f"&room={room}" if room else ""))
    return ws, await asyncio.wait_for(ws.receive_json(), 3)


async def test_named_voice_rooms_are_separate(cli):
    host = await make_user(cli, "host")
    bob = await make_user(cli, "bob")
    await cli.post("/api/channels", headers=host, json={"name": "duos", "kind": "voice"})
    a, wa = await voice(cli, host)                 # no room: the default, squad
    assert wa["type"] == "welcome" and wa["room"] == "squad"
    b, wb = await voice(cli, bob, "duos")
    assert wb["room"] == "duos" and wb["peers"] == []          # nobody from squad
    c, wc = await voice(cli, bob, "nope")
    assert wc["type"] == "error"
    from disnuts import hangout
    rooms = sorted((p["name"], p["room"]) for p in hangout.voice_msg(cli.server.app)["peers"])
    assert rooms == [("bob", "duos"), ("host", "squad")]
    duos = cli.server.app[DB_KEY].channel("duos")
    await cli.delete(f"/api/channels/{duos['id']}", headers=host)   # hangs up whoever is in it
    m = await asyncio.wait_for(b.receive_json(), 3)
    assert m["type"] == "error"
    for w in (a, b, c):
        await w.close()


# ---- command line ---------------------------------------------------------------------------
async def test_cli_client_calls(cli, monkeypatch, tmp_path):
    from disnuts import client
    from disnuts.cli import build_parser
    host = await make_user(cli, "host")
    login = {"server": str(cli.make_url("")).rstrip("/"), "token": host["Authorization"][7:]}
    monkeypatch.setattr(client, "require_login", lambda: login)
    cat = await client.create_category("Games")
    ch = await client.create_channel("raids", "voice", "Games", "tue")
    assert ch["kind"] == "voice" and ch["category_id"] == cat["id"]
    assert (await client.update_channel("raids", name="raid-night"))["name"] == "raid-night"
    assert (await client.update_channel("raid-night", category_id=""))["category_id"] is None
    assert (await client.update_category("Games", name="Gaming"))["name"] == "Gaming"
    assert (await client.delete_channel("raid-night"))["deleted"] == "raid-night"
    await client.delete_category("Gaming")
    assert (await client.rename_server("Lunch"))["name"] == "Lunch"
    icon = tmp_path / "i.png"
    icon.write_bytes(PNG)
    assert (await client.server_icon(str(icon)))["icon"] == 1
    assert (await client.server_icon(None))["icon"] is None
    with pytest.raises(client.ClientError):
        await client.delete_channel("nope")
    a = build_parser().parse_args(["channel", "create", "duos", "--voice", "--category", "Games"])
    assert (a.action, a.name, a.voice, a.category) == ("create", "duos", True, "Games")
    a = build_parser().parse_args(["category", "rename", "Games", "Gaming"])
    assert (a.action, a.new_name) == ("rename", "Gaming")
    a = build_parser().parse_args(["server", "icon", "--remove"])
    assert a.remove
