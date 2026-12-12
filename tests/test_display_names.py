"""Display names (v1.0.2): the name everyone sees, changeable any time; the login never changes."""
import asyncio
import sqlite3

from disnuts.db import DB, name_key
from test_server import cfg, cli, db_of, make_user  # noqa: F401  (cfg, cli are fixtures)


async def rename(cli, who, name):
    return await cli.put("/api/me/profile", json={"display_name": name}, headers=who)


async def members(cli, who):
    return {m["name"]: m["display_name"] for m in (await (await cli.get("/api/members", headers=who)).json())["members"]}


async def test_rename_shows_in_members_and_me(cli):
    alice = await make_user(cli, "alice")
    bob = await make_user(cli, "bob")
    assert await members(cli, bob) == {"alice": "", "bob": ""}
    r = await rename(cli, alice, "  Big   Al  ")
    assert r.status == 200 and (await r.json())["profile"]["display_name"] == "Big Al"
    assert (await members(cli, bob))["alice"] == "Big Al"
    me = await (await cli.get("/api/me", headers=alice)).json()
    assert me["name"] == "alice" and me["display_name"] == "Big Al"   # the login stays
    r = await rename(cli, alice, "")                                    # empty: back to the login
    assert r.status == 200 and (await members(cli, bob))["alice"] == ""


async def test_title_and_status_untouched_by_rename(cli):
    alice = await make_user(cli, "alice")
    await cli.put("/api/me/profile", json={"title": "medic", "status": "back at 9"}, headers=alice)
    r = await rename(cli, alice, "Doc")
    assert (await r.json())["profile"] == {"title": "medic", "status": "back at 9", "display_name": "Doc"}
    r = await cli.put("/api/me/profile", json={"status": "here"}, headers=alice)   # no display_name: kept
    assert (await r.json())["profile"]["display_name"] == "Doc"


async def test_rules(cli):
    alice = await make_user(cli, "alice")
    await make_user(cli, "bob")
    carol = await make_user(cli, "carol")
    assert (await rename(cli, alice, "x" * 33)).status == 400
    assert (await rename(cli, alice, "x" * 32)).status == 200
    assert (await rename(cli, alice, 5)).status == 400
    for bad in ("@bob", "a<b", "a>b"):
        assert (await rename(cli, alice, bad)).status == 400, bad
    r = await rename(cli, alice, "Al\x00‮ice​")                    # control / bidi / zero-width dropped
    assert (await r.json())["profile"]["display_name"] == "Alice"
    assert (await rename(cli, alice, "​‍")).status == 200        # nothing visible left = cleared
    assert (await members(cli, carol))["alice"] == ""
    # nobody else's login or display name, in any case or width
    assert (await rename(cli, alice, "BOB")).status == 400
    assert (await rename(cli, alice, "ｂｏｂ")).status == 400   # full-width "bob"
    assert (await rename(cli, carol, "Sharpshooter")).status == 200
    r = await rename(cli, alice, "sharpshooter")
    assert r.status == 400 and "already called" in (await r.json())["error"]
    # your own login in another case is fine
    assert (await rename(cli, alice, "ALICE")).status == 200


async def test_signup_and_invites_cannot_take_a_display_name(cli):
    alice = await make_user(cli, "alice")
    await rename(cli, alice, "dave")
    code, _ = db_of(cli).create_invite(5)
    r = await cli.post("/api/join", json={"code": code, "name": "Dave"})
    assert r.status in (400, 403, 409) and "taken" in (await r.json())["error"]
    r = await cli.post("/api/invites", json={"name": "dave"}, headers=alice)
    assert r.status == 409


async def test_rename_rate_limit(cli):
    alice = await make_user(cli, "alice")
    for i in range(5):
        assert (await rename(cli, alice, f"name {i}")).status == 200
    assert (await rename(cli, alice, "name 4")).status == 200      # no change: not counted
    r = await rename(cli, alice, "one more")
    assert r.status == 429 and "try again" in (await r.json())["error"]
    assert (await cli.put("/api/me/profile", json={"title": "still ok"}, headers=alice)).status == 200


async def test_rename_is_pushed_live(cli):
    alice = await make_user(cli, "alice")
    bob = await make_user(cli, "bob")
    ws = await cli.ws_connect("/ws", headers=bob)
    await ws.send_json({"type": "watch"})
    await rename(cli, alice, "Big Al")
    for _ in range(10):
        m = await asyncio.wait_for(ws.receive_json(), 3)
        if m["type"] == "rename":
            break
    assert m == {"type": "rename", "name": "alice", "display_name": "Big Al"}
    await ws.close()


async def test_old_messages_keep_the_login(cli):
    alice = await make_user(cli, "alice")
    r = await cli.post("/api/messages", json={"channel": "general", "text": "hi @alice"}, headers=alice)
    assert r.status == 200
    await rename(cli, alice, "Big Al")
    msgs = (await (await cli.get("/api/messages?channel=general", headers=alice)).json())["messages"]
    assert msgs[-1]["user"] == "alice" and msgs[-1]["text"] == "hi @alice"   # the app shows "Big Al" by login


async def test_removed_members_name_is_free_again(cli):
    alice = await make_user(cli, "alice")
    bob = await make_user(cli, "bob")
    await rename(cli, bob, "Ghost")
    assert db_of(cli).kick("bob")
    assert (await rename(cli, alice, "ghost")).status == 200


def test_migration_keeps_old_data(tmp_path):
    """A 1.0.1 database (no display_name column) opens with everyone's data intact."""
    path = tmp_path / "old.db"
    db = DB(path)
    code, _ = db.create_invite(5)
    db.redeem_invite(code, "alice", "test password 1")
    db.add_message("general", "alice", "before the update")
    db.close()
    c = sqlite3.connect(path)
    c.execute("ALTER TABLE users DROP COLUMN display_name")     # what 1.0.1 left behind
    assert "display_name" not in {r[1] for r in c.execute("PRAGMA table_info(users)")}
    c.commit(); c.close()
    db = DB(path)
    assert db.check_login("alice", "test password 1")
    assert db.members()[0]["display_name"] == ""
    assert db.messages("general")[-1]["text"] == "before the update"
    db.set_display_name(db.user_by_name("alice")["id"], "Al")
    db.close()
    db = DB(path)                                                # opening again changes nothing
    assert db.members()[0]["display_name"] == "Al"
    db.close()


def test_name_key():
    assert name_key("  Big   Al ") == name_key("big al") == name_key("BIG​AL".replace("​", " "))
    assert name_key("Ｂob") == "bob"
    assert name_key("​") == ""
