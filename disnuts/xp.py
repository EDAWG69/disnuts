"""Reactions and EBT-REWARDS (XP + levels), v1.0.

Everything is decided here, on the server. The browser only asks to react or reads numbers; it never
says how much XP anyone gets. What earns (v1.0, Ethan's pick: core XP only, no extras):

  * a friend reacts to your message .... 10, then 7, 5, 3, 1 for that same friend's later
                                          reactions today (each friend pays once per message, ever)
  * a friend reacts to your clip ........ same as above, counted in the clip bucket
  * you post a clip ..................... 25 (up to 4 clips a day)
  * your first message of the day ....... 50
  * reacting to yourself ................ 0

Caps: one message or clip earns at most 150 from reactions in total; per day at most 400 from
reactions on messages, 600 from reactions on clips, 100 from posting clips. Removing a reaction and
adding it again pays nothing (the first one already counted). Days follow the server's clock.

Levels: level L needs round(100 * L^1.35) XP to reach L+1 (the mockup's curve), up to level 50.
"""
from __future__ import annotations

import time

from aiohttp import web

EMOJI = ("\U0001F44D", "\U0001F602", "\U0001F525", "\U0001F480", "\U0001F9FE", "\U0001F404", "\U0001F3DD")
REACTION_XP = 10
DIMINISHING = (1.0, 0.7, 0.5, 0.3, 0.1)     # the same friend's 1st, 2nd, ... reaction to you today
PER_POST_CAP = 150
DAILY_CAPS = {"message": 400, "clip": 600, "post": 100}
CLIP_POST_XP = 25
FIRST_OF_DAY = 50
MAX_LEVEL = 50
CURVE_BASE, CURVE_EXP = 100, 1.35
MAX_IDS = 200


def xp_to_next(level: int) -> int:
    return round(CURVE_BASE * level ** CURVE_EXP)


def level_of(total: int) -> dict:
    """{level, xp (into this level), next (needed for the next level, None at the top), total}."""
    lv, rem = 1, max(0, int(total))
    while lv < MAX_LEVEL and rem >= xp_to_next(lv):
        rem -= xp_to_next(lv)
        lv += 1
    return {"level": lv, "xp": rem, "next": xp_to_next(lv) if lv < MAX_LEVEL else None, "total": int(total)}


def day_of(now: float) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(now))


# ---- storage (works on the app's DB object) ------------------------------------------------
def total(db, user_id: int) -> int:
    r = db.conn.execute("SELECT total FROM xp_users WHERE user_id=?", (user_id,)).fetchone()
    return int(r[0]) if r else 0


def state(db, user_id: int, now: float | None = None) -> dict:
    now = time.time() if now is None else now
    out = level_of(total(db, user_id))
    day = day_of(now)
    got = {b: 0 for b in ("message", "clip", "post", "first")}
    for r in db.conn.execute("SELECT bucket, SUM(amount) FROM xp_events WHERE user_id=? AND day=? GROUP BY bucket",
                             (user_id, day)):
        got[r[0]] = int(r[1] or 0)
    out["today"] = {"reactions_on_messages": [got["message"], DAILY_CAPS["message"]],
                    "reactions_on_clips": [got["clip"], DAILY_CAPS["clip"]],
                    "clips_posted": [got["post"], DAILY_CAPS["post"]],
                    "first_message_bonus": got["first"] > 0}
    return out


def levels(db) -> dict:
    """Everyone's level by name (the people card shows it)."""
    out = {}
    for r in db.conn.execute("SELECT u.name, COALESCE(x.total, 0) FROM users u LEFT JOIN xp_users x ON x.user_id = u.id"):
        out[r[0]] = level_of(r[1])["level"]
    return out


def _sum(db, sql: str, args: tuple) -> int:
    return int(db.conn.execute(sql, args).fetchone()[0] or 0)


def _grant(db, user_id: int, amount: int, bucket: str, now: float, message_id=None, from_user=None) -> None:
    db.conn.execute("INSERT INTO xp_events(user_id, day, bucket, amount, message_id, from_user, created_at) "
                    "VALUES (?,?,?,?,?,?,?)", (user_id, day_of(now), bucket, amount, message_id, from_user, now))
    db.conn.execute("INSERT INTO xp_users(user_id, total, updated_at) VALUES (?,?,?) ON CONFLICT(user_id) "
                    "DO UPDATE SET total = total + excluded.total, updated_at = excluded.updated_at",
                    (user_id, amount, now))


def _tx(db, fn):
    c = db.conn
    c.execute("BEGIN IMMEDIATE")
    try:
        out = fn()
        c.execute("COMMIT")
        return out
    except BaseException:
        c.execute("ROLLBACK")
        raise


def award_reaction(db, msg: dict, reactor_id: int, now: float | None = None) -> dict | None:
    """A friend reacted to msg. Returns {user_id, amount, ...} or None when nothing is paid."""
    now = time.time() if now is None else now
    if msg.get("kind") not in ("text", "clip"):
        return None
    owner = db.conn.execute("SELECT id FROM users WHERE name=?", (msg["user"],)).fetchone()
    if not owner or owner[0] == reactor_id:          # no owner any more, or yourself: nothing
        return None
    owner_id, bucket, day = owner[0], ("clip" if msg["kind"] == "clip" else "message"), day_of(now)

    def go():
        cur = db.conn.execute("INSERT OR IGNORE INTO xp_paid(message_id, from_user) VALUES (?,?)", (msg["id"], reactor_id))
        if cur.rowcount != 1:                         # this friend already paid out on this post
            return None
        seen = _sum(db, "SELECT COUNT(*) FROM xp_events WHERE user_id=? AND day=? AND bucket IN ('message','clip') "
                        "AND from_user=?", (owner_id, day, reactor_id))
        pre = max(1, round(REACTION_XP * DIMINISHING[min(seen, len(DIMINISHING) - 1)]))
        post_room = PER_POST_CAP - _sum(db, "SELECT SUM(amount) FROM xp_events WHERE message_id=? AND bucket IN "
                                            "('message','clip')", (msg["id"],))
        day_room = DAILY_CAPS[bucket] - _sum(db, "SELECT SUM(amount) FROM xp_events WHERE user_id=? AND day=? AND "
                                                 "bucket=?", (owner_id, day, bucket))
        amount = max(0, min(pre, post_room, day_room))
        if amount:
            _grant(db, owner_id, amount, bucket, now, msg["id"], reactor_id)
        return {"user_id": owner_id, "amount": amount, "capped": amount < pre}
    return _tx(db, go)


def award_post(db, msg: dict, user_id: int, now: float | None = None) -> list[dict]:
    """You posted msg: first message of the day, and clips. Returns the grants (may be empty)."""
    now = time.time() if now is None else now
    day = day_of(now)

    def go():
        out = []
        if not _sum(db, "SELECT COUNT(*) FROM xp_events WHERE user_id=? AND day=? AND bucket='first'", (user_id, day)):
            _grant(db, user_id, FIRST_OF_DAY, "first", now, msg["id"])
            out.append({"amount": FIRST_OF_DAY, "reason": "first"})
        if msg.get("kind") == "clip":
            room = DAILY_CAPS["post"] - _sum(db, "SELECT SUM(amount) FROM xp_events WHERE user_id=? AND day=? AND "
                                                 "bucket='post'", (user_id, day))
            amount = max(0, min(CLIP_POST_XP, room))
            if amount:
                _grant(db, user_id, amount, "post", now, msg["id"])
                out.append({"amount": amount, "reason": "clip"})
        return out
    return _tx(db, go)


# ---- reactions ------------------------------------------------------------------------------
def reactions_for(db, ids: list[int]) -> dict[int, dict[str, list[str]]]:
    out: dict[int, dict[str, list[str]]] = {}
    if not ids:
        return out
    q = ",".join("?" * len(ids))
    for r in db.conn.execute(f"SELECT r.message_id, r.emoji, u.name FROM reactions r JOIN users u ON u.id = r.user_id "
                             f"WHERE r.message_id IN ({q}) ORDER BY r.created_at", tuple(ids)):
        out.setdefault(r[0], {}).setdefault(r[1], []).append(r[2])
    return out


def toggle(db, msg_id: int, user_id: int, emoji: str, now: float | None = None) -> bool:
    """Add the reaction, or take it away if it's there. True when it was added."""
    now = time.time() if now is None else now
    if db.conn.execute("DELETE FROM reactions WHERE message_id=? AND user_id=? AND emoji=?",
                       (msg_id, user_id, emoji)).rowcount:
        return False
    db.conn.execute("INSERT INTO reactions(message_id, user_id, emoji, created_at) VALUES (?,?,?,?)",
                    (msg_id, user_id, emoji, now))
    return True


# ---- live pushes ------------------------------------------------------------------------------
async def _to_user(app, user_id: int, payload: dict):
    from .server import SOCKETS_KEY
    for c in list(app[SOCKETS_KEY]):
        if c.user_id == user_id and c.watch_all and not c.ws.closed:
            try:
                await c.ws.send_json(payload)
            except Exception:
                pass


async def _tell_gain(app, user_id: int, before: int, gains: list[dict], msg: dict):
    from .server import DB_KEY, broadcast_all
    db = app[DB_KEY]
    if not any(g["amount"] for g in gains):
        return
    st = state(db, user_id)
    for g in gains:
        if g["amount"]:
            await _to_user(app, user_id, {"type": "xp", "gain": g["amount"], "reason": g["reason"],
                                          "message_id": msg["id"], "channel": msg["channel"], "state": st})
    was = level_of(before)["level"]
    if st["level"] != was:
        row = db.conn.execute("SELECT name FROM users WHERE id=?", (user_id,)).fetchone()
        if row:
            await broadcast_all(app, {"type": "xp-level", "name": row[0], "level": st["level"]})


async def on_posted(app, msg: dict, user_id: int):
    """Call after any new message (text or clip) is saved and broadcast."""
    from .server import DB_KEY
    db = app[DB_KEY]
    try:
        before = total(db, user_id)
        gains = award_post(db, msg, user_id)
    except Exception:          # XP must never stop a message from going out
        return
    await _tell_gain(app, user_id, before, gains, msg)


# ---- HTTP ------------------------------------------------------------------------------------
def _keys():
    from .server import DB_KEY, USER_KEY
    return DB_KEY, USER_KEY


def err(msg: str, status: int = 400):
    return web.json_response({"error": msg}, status=status)


async def get_xp(request):
    """GET /api/xp: your own numbers."""
    DB_KEY, USER_KEY = _keys()
    return web.json_response(state(request.app[DB_KEY], request[USER_KEY]["id"]))


async def get_levels(request):
    """GET /api/xp/levels: {name: level} for everyone on the server."""
    DB_KEY, _ = _keys()
    return web.json_response({"levels": levels(request.app[DB_KEY])})


async def get_reactions(request):
    """GET /api/reactions?ids=1,2,3: {reactions: {id: {emoji: [names]}}}."""
    DB_KEY, _ = _keys()
    try:
        ids = [int(x) for x in request.query.get("ids", "").split(",") if x.strip()][:MAX_IDS]
    except ValueError:
        return err("ids are message numbers, comma separated")
    rx = reactions_for(request.app[DB_KEY], ids)
    return web.json_response({"reactions": {str(k): v for k, v in rx.items()}})


async def react(request):
    """POST /api/messages/{id}/reactions {emoji}: add it, or take it back if you already had it."""
    from .messages import _send_channel
    DB_KEY, USER_KEY = _keys()
    app, db, u = request.app, request.app[DB_KEY], request[USER_KEY]
    try:
        mid = int(request.match_info["id"])
        body = await request.json()
    except Exception:
        return err("expected JSON {emoji}")
    emoji = body.get("emoji") if isinstance(body, dict) else None
    if emoji not in EMOJI:
        return err("pick one of the reactions in the menu")
    msg = db.message(mid)
    if not msg:
        return err("that message is gone", 404)
    added = toggle(db, mid, u["id"], emoji)
    rx = reactions_for(db, [mid]).get(mid, {})
    await _send_channel(app, msg["channel"], {"type": "reactions", "channel": msg["channel"], "id": mid, "reactions": rx})
    if added:
        owner = db.conn.execute("SELECT id FROM users WHERE name=?", (msg["user"],)).fetchone()
        before = total(db, owner[0]) if owner else 0
        g = award_reaction(db, msg, u["id"])
        if g and g["amount"]:
            await _tell_gain(app, g["user_id"], before, [{"amount": g["amount"], "reason": "reaction"}], msg)
    return web.json_response({"id": mid, "reactions": rx, "added": added})


def setup(app: web.Application):
    r = app.router
    r.add_get("/api/xp", get_xp)
    r.add_get("/api/xp/levels", get_levels)
    r.add_get("/api/reactions", get_reactions)
    r.add_post("/api/messages/{id}/reactions", react)
