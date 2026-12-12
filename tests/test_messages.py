"""Edit / delete messages and clips: who may, real deletion (rows and files), live updates, bulk."""
import sqlite3
import time

import pytest

from disnuts.config import ServerConfig
from disnuts.db import DB
from disnuts.server import DB_KEY, create_app

from test_server import make_user


@pytest.fixture
def cfg(tmp_path):
    return ServerConfig(data_dir=tmp_path / "data", low_priority=False)


@pytest.fixture
async def cli(aiohttp_client, cfg):
    return await aiohttp_client(create_app(cfg, sweep_seconds=0.2))


async def say(cli, h, text, channel="general", **kw):
    r = await cli.post("/api/messages", headers=h, json={"channel": channel, "text": text, **kw})
    assert r.status == 200, await r.text()
    return (await r.json())["message"]


async def clip(cli, h, data=b"x" * 1000, channel="general"):
    r = await cli.post(f"/api/clips?name=a.mp4&channel={channel}", headers=h, data=data)
    assert r.status == 200, await r.text()
    return (await r.json())["clip"]


def rows(cli, sql, *a):
    return cli.server.app[DB_KEY].conn.execute(sql, a).fetchall()


async def test_edit_own_only_and_no_history(cli):
    host = await make_user(cli, "host")
    bob = await make_user(cli, "bob")
    m = await say(cli, bob, "helo")
    r = await cli.patch(f"/api/messages/{m['id']}", headers=bob, json={"text": "hello"})
    j = (await r.json())["message"]
    assert r.status == 200 and j["text"] == "hello" and j["edited_at"]
    assert (await cli.patch(f"/api/messages/{m['id']}", headers=host, json={"text": "x"})).status == 403   # not even the host
    assert (await cli.patch(f"/api/messages/{m['id']}", headers=bob, json={"text": "  "})).status == 400
    assert (await cli.patch("/api/messages/99999", headers=bob, json={"text": "x"})).status == 404
    dump = "\n".join(cli.server.app[DB_KEY].conn.iterdump())     # the old text is nowhere in the database
    assert "helo" not in dump
    hist = await (await cli.get("/api/messages?channel=general", headers=bob)).json()
    assert hist["messages"][-1]["edited_at"]


async def test_delete_permissions_and_host_override(cli):
    host = await make_user(cli, "host")
    bob = await make_user(cli, "bob")
    carol = await make_user(cli, "carol")
    m1 = await say(cli, bob, "one")
    m2 = await say(cli, bob, "two")
    assert (await cli.delete(f"/api/messages/{m1['id']}", headers=carol)).status == 403
    assert (await cli.delete(f"/api/messages/{m1['id']}", headers=bob)).status == 200
    assert (await cli.delete(f"/api/messages/{m2['id']}", headers=host)).status == 200     # host deletes anyone's
    assert rows(cli, "SELECT * FROM messages WHERE id IN (?,?)", m1["id"], m2["id"]) == []   # rows really gone
    assert (await cli.delete(f"/api/messages/{m1['id']}", headers=bob)).status == 404


async def test_live_removal_and_edit_broadcast(cli):
    bob = await make_user(cli, "bob")
    carol = await make_user(cli, "carol")
    ws = await cli.ws_connect("/ws?channel=general", headers=carol)
    m = await say(cli, bob, "hi")
    while (await ws.receive_json(timeout=2)).get("type") != "message":
        pass
    await cli.patch(f"/api/messages/{m['id']}", headers=bob, json={"text": "hi!"})
    ev = await ws.receive_json(timeout=2)
    assert ev["type"] == "edited" and ev["message"]["text"] == "hi!"
    await cli.delete(f"/api/messages/{m['id']}", headers=bob)
    ev = await ws.receive_json(timeout=2)
    assert ev == {"type": "deleted", "channel": "general", "ids": [m["id"]], "placeholder": False}
    await ws.close()


async def test_clip_delete_removes_file(cli, cfg):
    host = await make_user(cli, "host")
    bob = await make_user(cli, "bob")
    carol = await make_user(cli, "carol")
    c1 = await clip(cli, bob)
    c2 = await clip(cli, bob)
    assert (cfg.clips_dir / f"{c1['id']}.bin").exists()
    assert (await cli.delete(f"/api/clips/{c1['id']}", headers=carol)).status == 403
    assert (await cli.delete(f"/api/clips/{c1['id']}", headers=bob)).status == 200
    assert not (cfg.clips_dir / f"{c1['id']}.bin").exists()
    assert rows(cli, "SELECT * FROM clips WHERE id=?", c1["id"]) == []
    assert rows(cli, "SELECT * FROM messages WHERE clip_id=?", c1["id"]) == []
    mid = rows(cli, "SELECT id FROM messages WHERE clip_id=?", c2["id"])[0][0]   # host deletes the clip's message
    assert (await cli.delete(f"/api/messages/{mid}", headers=host)).status == 200
    assert not (cfg.clips_dir / f"{c2['id']}.bin").exists()
    assert (await cli.patch(f"/api/messages/{mid}", headers=bob, json={"text": "x"})).status == 404


async def test_delete_all_mine(cli, cfg):
    await make_user(cli, "host")
    bob = await make_user(cli, "bob")
    carol = await make_user(cli, "carol")
    await say(cli, bob, "a"); await say(cli, bob, "b", channel="pubg")
    c = await clip(cli, bob)
    keep = await say(cli, carol, "mine")
    assert (await cli.post("/api/me/delete-all", headers=bob, json={"confirm": "yes"})).status == 400
    r = await cli.post("/api/me/delete-all", headers=bob, json={"confirm": "DELETE"})
    assert r.status == 200 and (await r.json())["deleted"] == 3
    assert rows(cli, "SELECT * FROM messages WHERE user='bob'") == []
    assert not (cfg.clips_dir / f"{c['id']}.bin").exists()
    assert len(rows(cli, "SELECT * FROM messages WHERE id=?", keep["id"])) == 1


async def test_host_purge_channel_and_old(cli, cfg):
    host = await make_user(cli, "host")
    bob = await make_user(cli, "bob")
    await say(cli, bob, "a", channel="pubg")
    c = await clip(cli, bob, channel="pubg")
    keep = await say(cli, bob, "b")
    assert (await cli.post("/api/host/purge", headers=bob, json={"channel": "pubg"})).status == 403
    r = await cli.post("/api/host/purge", headers=host, json={"channel": "pubg"})
    assert (await r.json())["deleted"] == 2 and not (cfg.clips_dir / f"{c['id']}.bin").exists()
    old = await say(cli, bob, "old")
    cli.server.app[DB_KEY].conn.execute("UPDATE messages SET created_at=? WHERE id=?", (time.time() - 10 * 86400, old["id"]))
    r = await cli.post("/api/host/purge", headers=host, json={"older_than_days": 7})
    assert (await r.json())["deleted"] == 1
    assert [r[0] for r in rows(cli, "SELECT id FROM messages")] == [keep["id"]]
    assert (await cli.post("/api/host/purge", headers=host, json={})).status == 400


async def test_placeholder_setting_host_only(cli):
    host = await make_user(cli, "host")
    bob = await make_user(cli, "bob")
    assert (await (await cli.get("/api/server-settings", headers=bob)).json())["settings"]["deleted_placeholder"] is False
    assert (await cli.put("/api/server-settings", headers=bob, json={"deleted_placeholder": True})).status == 403
    assert (await cli.put("/api/server-settings", headers=host, json={"deleted_placeholder": "yes"})).status == 400
    assert (await cli.put("/api/server-settings", headers=host, json={"nope": True})).status == 400
    r = await cli.put("/api/server-settings", headers=host, json={"deleted_placeholder": True})
    assert (await r.json())["settings"]["deleted_placeholder"] is True


async def test_reply_to(cli):
    bob = await make_user(cli, "bob")
    m = await say(cli, bob, "q")
    assert (await say(cli, bob, "a", reply_to=m["id"]))["reply_to"] == m["id"]
    assert (await say(cli, bob, "b", reply_to=999))["reply_to"] is None
    assert (await say(cli, bob, "c", channel="pubg", reply_to=m["id"]))["reply_to"] is None   # other channel


def test_migration_adds_message_columns(tmp_path):
    p = tmp_path / "old.db"
    c = sqlite3.connect(p)
    c.executescript("""CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, channel TEXT NOT NULL, user TEXT NOT NULL,
        text TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'text', clip_id TEXT, created_at REAL NOT NULL);
        INSERT INTO messages(channel, user, text, created_at) VALUES ('general', 'bob', 'old message', 1.0);""")
    c.commit(); c.close()
    db = DB(p)
    m = db.messages("general")[0]
    assert m["text"] == "old message" and m["edited_at"] is None and m["reply_to"] is None
    assert db.server_settings()["deleted_placeholder"] is False and db.server_settings()["invite_hours"] == 48
    db.close()
