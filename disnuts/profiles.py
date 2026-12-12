"""Profiles: the little things you pick about yourself (your picture lives in avatars.py).

A title ("medic", "the driver") and a status line ("back at 9"), shown on your card and in People.
Kept in their own table so they never touch the users table or the login.

The display name (v1.0.2) is the name everyone sees. It sits on the users row (users.display_name, ''
= show the login) because it goes wherever the member goes; the login name never changes (it is tied
to the WireGuard device, invites, passwords, kick / remove-device). Messages, reactions and mentions
keep pointing at the login, so a rename shows on old messages too.

GET /api/profiles          every member's title + status (members only)
PUT /api/me/profile        {title?, status?, display_name?}: yours; "" clears it
"""
from __future__ import annotations

import re
import time

from aiohttp import web

TITLE_MAX = 24
STATUS_MAX = 60
DISPLAY_MAX = 32
RENAMES_PER_MINUTE = 5
_NOT_IN_NAMES = re.compile(r"[@<>]")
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


def clean_display(value, db, user) -> str:
    """The display name rules: 1-32 characters after trimming, no control / invisible characters,
    no @ < >, and nobody else's login or display name (ignoring case). '' = go back to the login."""
    from .db import name_key
    value = clean(value, 10 ** 6, "name")
    value = "".join(ch for ch in value if not _invisible(ch)).strip()
    if not value:
        return ""
    if len(value) > DISPLAY_MAX:
        raise ValueError(f"names can be at most {DISPLAY_MAX} characters")
    if _NOT_IN_NAMES.search(value):
        raise ValueError("names can't have @, < or >")
    if not name_key(value):
        raise ValueError("pick a name with letters or numbers in it")
    if db.name_clash(value, user["id"]):
        raise ValueError(f"someone here is already called {value}")
    return value


def _invisible(ch: str) -> bool:
    import unicodedata
    return unicodedata.category(ch) in ("Cf", "Cc", "Co", "Cn")


class _Renames:
    """At most RENAMES_PER_MINUTE changes per member in any 60 seconds (memory only)."""
    def __init__(self):
        self.times: dict[int, list[float]] = {}

    def wait(self, user_id: int, now: float) -> int:
        recent = [t for t in self.times.get(user_id, []) if now - t < 60]
        self.times[user_id] = recent
        return 0 if len(recent) < RENAMES_PER_MINUTE else int(60 - (now - recent[0])) + 1

    def note(self, user_id: int, now: float):
        self.times.setdefault(user_id, []).append(now)


RENAMES_KEY = web.AppKey("renames", _Renames)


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
    db, user = request.app[DB_KEY], request[USER_KEY]
    renamed = None
    try:
        if body.get("display_name") is not None:
            display = clean_display(body["display_name"], db, user)
            if display != (db.user(user["id"])["display_name"] or ""):
                now = time.time()
                wait = request.app[RENAMES_KEY].wait(user["id"], now)
                if wait:
                    return web.json_response({"error": f"that's a lot of renames: try again in {wait} s"}, status=429)
                renamed = display
        before = all_profiles(db).get(user["name"], {"title": "", "status": ""})
        prof = save(db, user, body.get("title"), body.get("status"))
    except ValueError as e:
        return web.json_response({"error": str(e)}, status=400)
    from .server import broadcast_all
    if renamed is not None:
        db.set_display_name(user["id"], renamed)
        request.app[RENAMES_KEY].note(user["id"], time.time())
        # everyone connected redraws that member's name in place (no reload, no refetch)
        await broadcast_all(request.app, {"type": "rename", "name": user["name"], "display_name": renamed})
    if (prof["title"], prof["status"]) != (before["title"], before["status"]):
        await broadcast_all(request.app, {"type": "members"})
    prof["display_name"] = db.user(user["id"])["display_name"] or ""
    return web.json_response({"profile": prof})


def setup(app: web.Application):
    app[RENAMES_KEY] = _Renames()
    app.router.add_get("/api/profiles", get_profiles)
    app.router.add_put("/api/me/profile", put_profile)
