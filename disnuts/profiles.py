"""Profiles: the little things you pick about yourself (your picture lives in avatars.py).

A title ("medic", "the driver") and a status line ("back at 9"), shown on your card and in People.
Kept in their own table so they never touch the users table or the login.

GET /api/profiles          every member's title + status (members only)
PUT /api/me/profile        {title?, status?}: yours; "" clears it
"""
from __future__ import annotations

import re
import time

from aiohttp import web

TITLE_MAX = 24
STATUS_MAX = 60
_CTRL = re.compile(r"[\x00-\x1f\x7f​-‏‪-‮⁦-⁩]")

SCHEMA = """
CREATE TABLE IF NOT EXISTS profiles (
    user_id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT '',
    updated_at REAL NOT NULL
);
"""


def clean(value, limit: int, what: str) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError(f"{what} must be text")
    value = " ".join(_CTRL.sub("", value).split())
    if len(value) > limit:
        raise ValueError(f"{what} can be at most {limit} characters")
    return value


def ensure(db):
    db.conn.executescript(SCHEMA)


def all_profiles(db) -> dict:
    """{name: {title, status}} for members that still exist (a row left by a removed member is ignored)."""
    ensure(db)
    rows = db.conn.execute(
        "SELECT u.name, p.title, p.status FROM profiles p JOIN users u ON u.id = p.user_id AND u.name = p.name")
    return {r[0]: {"title": r[1], "status": r[2]} for r in rows if r[1] or r[2]}


def save(db, user, title=None, status=None) -> dict:
    ensure(db)
    row = db.conn.execute("SELECT name, title, status FROM profiles WHERE user_id=?", (user["id"],)).fetchone()
    same = row is not None and row[0] == user["name"]
    cur = {"title": row[1] if same else "", "status": row[2] if same else ""}
    if title is not None:
        cur["title"] = clean(title, TITLE_MAX, "title")
    if status is not None:
        cur["status"] = clean(status, STATUS_MAX, "status")
    db.conn.execute(
        "INSERT INTO profiles(user_id, name, title, status, updated_at) VALUES (?,?,?,?,?) "
        "ON CONFLICT(user_id) DO UPDATE SET name=excluded.name, title=excluded.title, status=excluded.status, "
        "updated_at=excluded.updated_at", (user["id"], user["name"], cur["title"], cur["status"], time.time()))
    return cur


def _keys():
    from .server import DB_KEY, USER_KEY
    return DB_KEY, USER_KEY


async def get_profiles(request):
    DB_KEY, _ = _keys()
    return web.json_response({"profiles": all_profiles(request.app[DB_KEY])})


async def put_profile(request):
    DB_KEY, USER_KEY = _keys()
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"error": "expected JSON"}, status=400)
    if not isinstance(body, dict):
        return web.json_response({"error": "expected JSON"}, status=400)
    try:
        prof = save(request.app[DB_KEY], request[USER_KEY], body.get("title"), body.get("status"))
    except ValueError as e:
        return web.json_response({"error": str(e)}, status=400)
    from .server import broadcast_all
    await broadcast_all(request.app, {"type": "members"})
    return web.json_response({"profile": prof})


def setup(app: web.Application):
    app.router.add_get("/api/profiles", get_profiles)
    app.router.add_put("/api/me/profile", put_profile)
