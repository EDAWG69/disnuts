"""Reactions and EBT-REWARDS (XP): awarded on the server only, caps, no self-farming, migration."""
import sqlite3
import time

import pytest

from disnuts import xp
from disnuts.config import ServerConfig
from disnuts.db import DB
from disnuts.server import DB_KEY, create_app

from test_server import make_user

THUMB, LAUGH, FIRE = xp.EMOJI[0], xp.EMOJI[1], xp.EMOJI[2]


@pytest.fixture
def cfg(tmp_path):
    return ServerConfig(data_dir=tmp_path / "data", low_priority=False)


@pytest.fixture
async def cli(aiohttp_client, cfg):
    return await aiohttp_client(create_app(cfg, sweep_seconds=0.2))


def db_of(cli):
    return cli.server.app[DB_KEY]


async def say(cli, h, text="hi", channel="general"):
    r = await cli.post("/api/messages", headers=h, json={"channel": channel, "text": text})
    assert r.status == 200, await r.text()
    return (await r.json())["message"]


async def clip(cli, h, channel="general"):
    r = await cli.post(f"/api/clips?name=a.mp4&channel={channel}", headers=h, data=b"x" * 500)
    assert r.status == 200, await r.text()
    return (await r.json())["clip"]


async def react(cli, h, mid, emoji=THUMB):
    r = await cli.post(f"/api/messages/{mid}/reactions", headers=h, json={"emoji": emoji})
    return r.status, await r.json()


async def me(cli, h):
    return await (await cli.get("/api/xp", headers=h)).json()


# ---- level curve (the mockup's xp.js: round(100 * L^1.35)) ---------------------------------
def test_curve_matches_mockup():
    assert [xp.xp_to_next(n) for n in (1, 2, 3, 10)] == [100, 255, 441, 2239]
    assert xp.level_of(0) == {"level": 1, "xp": 0, "next": 100, "total": 0}
    assert xp.level_of(99)["level"] == 1 and xp.level_of(100) == {"level": 2, "xp": 0, "next": 255, "total": 100}
    assert xp.level_of(355)["level"] == 3
    top = xp.level_of(10 ** 9)
    assert top["level"] == xp.MAX_LEVEL and top["next"] is None


# ---- awarding over the API ---------------------------------------------------------------------
async def test_first_message_bonus_once_a_day(cli):
    bob = await make_user(cli, "bob")
    await say(cli, bob)
    await say(cli, bob, "again")
    s = await me(cli, bob)
    assert s["total"] == xp.FIRST_OF_DAY and s["today"]["first_message_bonus"] is True


async def test_reaction_pays_the_author_not_the_reactor(cli):
    bob, amy = await make_user(cli, "bob"), await make_user(cli, "amy")
    m = await say(cli, bob)
    st, j = await react(cli, amy, m["id"])
    assert st == 200 and j["added"] and j["reactions"] == {THUMB: ["amy"]}
    assert (await me(cli, bob))["total"] == xp.FIRST_OF_DAY + xp.REACTION_XP
    assert (await me(cli, amy))["total"] == 0


async def test_self_reaction_pays_nothing(cli):
    bob = await make_user(cli, "bob")
    m = await say(cli, bob)
    st, j = await react(cli, bob, m["id"])
    assert st == 200 and j["added"]          # you can react to yourself, it just earns nothing
    assert (await me(cli, bob))["total"] == xp.FIRST_OF_DAY


async def test_toggle_and_other_emoji_cannot_farm(cli):
    bob, amy = await make_user(cli, "bob"), await make_user(cli, "amy")
    m = await say(cli, bob)
    for e in (THUMB, THUMB, THUMB, LAUGH, FIRE):   # add, remove, add again, two more kinds
        await react(cli, amy, m["id"], e)
    assert (await me(cli, bob))["total"] == xp.FIRST_OF_DAY + xp.REACTION_XP
    rx = (await (await cli.get(f"/api/reactions?ids={m['id']}", headers=bob)).json())["reactions"][str(m["id"])]
    assert rx == {THUMB: ["amy"], LAUGH: ["amy"], FIRE: ["amy"]}


async def test_same_friend_diminishes_each_day(cli):
    bob, amy = await make_user(cli, "bob"), await make_user(cli, "amy")
    ms = [await say(cli, bob, f"m{i}") for i in range(7)]
    for m in ms:
        await react(cli, amy, m["id"])
    assert (await me(cli, bob))["total"] == xp.FIRST_OF_DAY + 10 + 7 + 5 + 3 + 1 + 1 + 1


async def test_only_known_emoji_and_live_messages(cli):
    bob = await make_user(cli, "bob")
    m = await say(cli, bob)
    assert (await react(cli, bob, m["id"], "X"))[0] == 400
    assert (await react(cli, bob, 999999))[0] == 404
    r = await cli.post(f"/api/messages/{m['id']}/reactions", headers=bob, data=b"nope")
    assert r.status == 400


async def test_client_cannot_set_xp(cli):
    bob = await make_user(cli, "bob")
    for path in ("/api/xp", "/api/xp/levels"):
        assert (await cli.post(path, headers=bob, json={"total": 99999})).status == 405
    assert (await me(cli, bob))["total"] == 0


async def test_clip_posting_and_clip_reactions(cli):
    bob, amy = await make_user(cli, "bob"), await make_user(cli, "amy")
    for _ in range(6):
        await clip(cli, bob)
    s = await me(cli, bob)
    assert s["today"]["clips_posted"] == [xp.DAILY_CAPS["post"], xp.DAILY_CAPS["post"]]
    assert s["total"] == xp.FIRST_OF_DAY + xp.DAILY_CAPS["post"]
    cm = [m for m in db_of(cli).messages("general") if m["kind"] == "clip"][0]
    await react(cli, amy, cm["id"])
    s2 = await me(cli, bob)
    assert s2["today"]["reactions_on_clips"][0] == xp.REACTION_XP


async def test_levels_endpoint_and_deleted_message_reactions_go(cli):
    bob, amy = await make_user(cli, "bob"), await make_user(cli, "amy")
    db_of(cli).conn.execute("INSERT INTO xp_users(user_id, total, updated_at) VALUES "
                            "((SELECT id FROM users WHERE name='bob'), 400, 0)")
    lv = (await (await cli.get("/api/xp/levels", headers=amy)).json())["levels"]
    assert lv == {"bob": 3, "amy": 1}
    m = await say(cli, amy)
    await react(cli, bob, m["id"])
    assert (await cli.delete(f"/api/messages/{m['id']}", headers=amy)).status == 200
    assert not db_of(cli).conn.execute("SELECT 1 FROM reactions").fetchone()


async def test_live_push_to_earner_and_channel(cli):
    bob, amy = await make_user(cli, "bob"), await make_user(cli, "amy")
    m = await say(cli, bob)
    ws = await cli.ws_connect("/ws", headers=bob)
    await ws.send_json({"type": "watch"})
    await react(cli, amy, m["id"])
    got = {}
    t_end = time.time() + 3
    while time.time() < t_end and not ("xp" in got and "reactions" in got):
        j = await ws.receive_json(timeout=3)
        got.setdefault(j["type"], j)
    assert got["reactions"]["id"] == m["id"] and got["reactions"]["reactions"] == {THUMB: ["amy"]}
    assert got["xp"]["gain"] == xp.REACTION_XP and got["xp"]["message_id"] == m["id"]
    assert got["xp"]["state"]["total"] == xp.FIRST_OF_DAY + xp.REACTION_XP
    await ws.close()


async def test_level_up_is_broadcast(cli):
    bob, amy = await make_user(cli, "bob"), await make_user(cli, "amy")
    m = await say(cli, bob)                                      # 50
    db_of(cli).conn.execute("UPDATE xp_users SET total=95 WHERE user_id=(SELECT id FROM users WHERE name='bob')")
    ws = await cli.ws_connect("/ws", headers=amy)
    await ws.send_json({"type": "watch"})
    await react(cli, amy, m["id"])                               # 95 + 10 -> level 2
    t_end = time.time() + 3
    lvl = None
    while time.time() < t_end and not lvl:
        j = await ws.receive_json(timeout=3)
        if j["type"] == "xp-level":
            lvl = j
        assert j["type"] != "xp"                                 # amy never sees bob's own numbers
    assert lvl == {"type": "xp-level", "name": "bob", "level": 2}
    await ws.close()


# ---- caps, straight on the database (fixed clock) --------------------------------------------
def _users(db, *names):
    ids = []
    for n in names:
        db.conn.execute("INSERT INTO users(name, token_hash, created_at) VALUES (?,?,0)", (n, "t-" + n))
        ids.append(db.conn.execute("SELECT id FROM users WHERE name=?", (n,)).fetchone()[0])
    return ids


def test_per_post_cap(tmp_path):
    db = DB(tmp_path / "x.db")
    owner, *friends = _users(db, "bob", *[f"f{i}" for i in range(20)])
    m = db.add_message("general", "bob", "hello")
    now = time.time()
    for f in friends:
        xp.award_reaction(db, m, f, now)
    assert xp.total(db, owner) == xp.PER_POST_CAP


def test_daily_cap_and_next_day(tmp_path):
    db = DB(tmp_path / "x.db")
    owner, *friends = _users(db, "bob", *[f"f{i}" for i in range(60)])
    day1 = time.mktime((2026, 12, 12, 12, 0, 0, 0, 0, -1))
    msgs = [db.add_message("general", "bob", f"m{i}") for i in range(4)]
    for i, m in enumerate(msgs):                       # 4 posts x 15 new friends x 10 = 600 asked, 400 allowed
        for f in friends[i * 15:(i + 1) * 15]:
            xp.award_reaction(db, m, f, day1)
    assert xp.total(db, owner) == xp.DAILY_CAPS["message"]
    assert xp.state(db, owner, day1)["today"]["reactions_on_messages"] == [400, 400]
    m2 = db.add_message("general", "bob", "tomorrow")
    g = xp.award_reaction(db, m2, friends[40], day1 + 86400)
    assert g["amount"] == xp.REACTION_XP and xp.total(db, owner) == 410
    assert xp.state(db, owner, day1 + 86400)["today"]["reactions_on_messages"][0] == 10


def test_removed_author_and_non_chat_kinds_pay_nothing(tmp_path):
    db = DB(tmp_path / "x.db")
    bob, amy = _users(db, "bob", "amy")
    m = db.add_message("general", "ghost", "from a removed account")
    assert xp.award_reaction(db, m, amy) is None
    sysmsg = dict(db.add_message("general", "bob", "x"), kind="system")
    assert xp.award_reaction(db, sysmsg, amy) is None
    assert xp.total(db, bob) == 0


# ---- migration ---------------------------------------------------------------------------------
def test_migration_keeps_an_old_server(tmp_path):
    p = tmp_path / "old.db"
    old = sqlite3.connect(p)
    old.executescript("""
        CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE,
            token_hash TEXT NOT NULL UNIQUE, created_at REAL NOT NULL, last_seen REAL);
        CREATE TABLE messages (id INTEGER PRIMARY KEY, channel TEXT NOT NULL, user TEXT NOT NULL, text TEXT NOT NULL,
            kind TEXT NOT NULL DEFAULT 'text', clip_id TEXT, created_at REAL NOT NULL);
        INSERT INTO users(name, token_hash, created_at) VALUES ('bob', 'h1', 1), ('amy', 'h2', 1);
        INSERT INTO messages(channel, user, text, created_at) VALUES ('general', 'bob', 'from before XP', 1);
    """)
    old.commit()
    old.close()
    db = DB(p)
    assert [m["text"] for m in db.messages("general")] == ["from before XP"]
    tables = {r[0] for r in db.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"reactions", "xp_users", "xp_events", "xp_paid"} <= tables
    assert xp.levels(db) == {"bob": 1, "amy": 1}          # everyone starts at level 1, nothing back-filled
    m = db.messages("general")[0]
    assert xp.award_reaction(db, m, 2)["amount"] == 10
    db.close()
    assert xp.total(DB(p), 1) == 10                         # opening again changes nothing
