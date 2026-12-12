"""Accounts for the web app: sign up with an invite, log in with name + password, stay logged in.

* Passwords are hashed with scrypt (Python standard library), never stored or logged in plain text.
* A login is a random session id in an HttpOnly, SameSite=Strict cookie (Secure on HTTPS);
  only its SHA-256 is stored, with an expiry date. Nothing else is recorded: no IPs, no
  devices, no login history.
* Failed logins are rate-limited in memory (per name, plus a server-wide cap). The counters
  hold only names and times and vanish when the server restarts.
* The old bearer tokens (CLI, #k= links) still work, and can be swapped for a cookie login.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
from pathlib import Path

from aiohttp import web

from . import db as dbmod

COOKIE = "disnuts_sid"
WEB_DIR = Path(__file__).parent / "web"
WALL_PANELS = ("rail", "side", "chatL", "chatR")
COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


# ---- rate limiting ------------------------------------------------------------------
class LoginLimiter:
    """At most PER_NAME failures per name and GLOBAL failures overall in WINDOW seconds."""
    WINDOW = 15 * 60
    PER_NAME = 5
    GLOBAL = 40

    def __init__(self):
        self.fails: dict[str, list[float]] = {}

    def _recent(self, key: str) -> list[float]:
        cutoff = time.time() - self.WINDOW
        lst = [t for t in self.fails.get(key, []) if t > cutoff]
        if lst:
            self.fails[key] = lst
        else:
            self.fails.pop(key, None)
        return lst

    def wait_seconds(self, name: str) -> int:
        """0 if a login attempt is allowed now, else seconds until it is."""
        for key, cap in ((f"n:{name.lower()}", self.PER_NAME), ("*", self.GLOBAL)):
            lst = self._recent(key)
            if len(lst) >= cap:
                return max(1, int(lst[0] + self.WINDOW - time.time()) + 1)
        return 0

    def failed(self, name: str):
        now = time.time()
        for key in (f"n:{name.lower()}", "*"):
            self._recent(key)
            self.fails.setdefault(key, []).append(now)

    def succeeded(self, name: str):
        self.fails.pop(f"n:{name.lower()}", None)


LIMITER_KEY = web.AppKey("login_limiter", LoginLimiter)


# ---- helpers --------------------------------------------------------------------------
def _keys():
    from .server import CFG_KEY, DB_KEY, USER_KEY
    return DB_KEY, CFG_KEY, USER_KEY


def err(msg: str, status: int = 400):
    return web.json_response({"error": msg}, status=status)


def is_https(request: web.Request) -> bool:
    return request.secure or request.headers.get("X-Forwarded-Proto", "").lower() == "https"


def same_origin(request: web.Request) -> bool:
    """Browsers send Origin on POST/WebSocket. Refuse cookie-authed requests from other sites."""
    origin = request.headers.get("Origin")
    if not origin or origin == "null":
        return origin is None
    host = origin.split("://", 1)[-1].rstrip("/")
    return host.lower() == (request.host or "").lower()


def set_cookie(request: web.Request, resp: web.StreamResponse, sid: str):
    resp.set_cookie(COOKIE, sid, max_age=int(dbmod.SESSION_DAYS * 86400), path="/", httponly=True,
                    samesite="Strict", secure=is_https(request))


def me_json(u) -> dict:
    from .avatars import parse
    return {"id": u["id"], "name": u["name"], "is_admin": bool(u["is_admin"]),
            "needs_password": (not u["has_password"]) or bool(u["must_change"]),
            "must_change": bool(u["must_change"]), "theme": u["theme"] or "hotlunch",
            "avatar": parse(u["avatar"]), "display_name": u["display_name"] or ""}


async def _json(request) -> dict:
    try:
        body = await request.json()
    except Exception:
        raise web.HTTPBadRequest(text=json.dumps({"error": "expected JSON"}), content_type="application/json")
    if not isinstance(body, dict):
        raise web.HTTPBadRequest(text=json.dumps({"error": "expected a JSON object"}), content_type="application/json")
    return body


async def _in_thread(fn, *args):
    return await asyncio.get_running_loop().run_in_executor(None, fn, *args)


def _logged_in(request, user) -> web.Response:
    DB_KEY, _, _ = _keys()
    sid = request.app[DB_KEY].create_session(user["id"])
    resp = web.json_response({"me": me_json(user)})
    set_cookie(request, resp, sid)
    return resp


# ---- public: sign up / log in / log out ------------------------------------------------
async def signup(request):
    DB_KEY, _, _ = _keys()
    body = await _json(request)
    db, lim = request.app[DB_KEY], request.app[LIMITER_KEY]
    from . import avatars, invites
    name, code, pw = str(body.get("name", "")).strip(), str(body.get("code", "")), body.get("password")
    if not isinstance(pw, str):
        return err("pick a password")
    try:
        avatar = avatars.clean(body.get("avatar"))
    except ValueError as e:
        return err(str(e))
    wait = lim.wait_seconds("*signup*")
    if wait:
        return err(f"too many tries: wait {wait // 60 + 1} min", 429)
    try:
        dbmod.check_password_rules(pw)
        pw_hash = await _in_thread(dbmod.hash_password, pw)
        db.redeem_invite(code, name)
    except (dbmod.InviteError, dbmod.AuthError) as e:
        if "invite code" in str(e):
            lim.failed("*signup*")
        return err(str(e), 403 if isinstance(e, dbmod.InviteError) else 400)
    user = db.user_by_name(name)
    db.conn.execute("UPDATE users SET pw_hash=? WHERE id=?", (pw_hash, user["id"]))
    if avatar:
        db.set_avatar(user["id"], avatar)
    await invites.on_signup(request.app, code, user["id"])
    return _logged_in(request, db.user(user["id"]))


async def login(request):
    DB_KEY, _, _ = _keys()
    body = await _json(request)
    db, lim = request.app[DB_KEY], request.app[LIMITER_KEY]
    name, pw = str(body.get("name", "")).strip()[:64], body.get("password")
    if not name or not isinstance(pw, str):
        return err("enter your name and password")
    wait = lim.wait_seconds(name)
    if wait:
        return err(f"too many wrong passwords: try again in {wait // 60 + 1} min", 429)
    row = db.conn.execute("SELECT id, pw_hash FROM users WHERE name=?", (name,)).fetchone()
    stored = row["pw_hash"] if row and row["pw_hash"] else dbmod._dummy_hash()
    ok = await _in_thread(dbmod.verify_password, pw[:dbmod.PASSWORD_MAX], stored)
    if not (ok and row and row["pw_hash"]):
        lim.failed(name)
        return err("wrong name or password", 401)
    lim.succeeded(name)
    return _logged_in(request, db.user(row["id"]))


async def logout(request):
    DB_KEY, _, _ = _keys()
    if not same_origin(request):
        return err("cross-site request refused", 403)
    request.app[DB_KEY].end_session(request.cookies.get(COOKIE))
    resp = web.json_response({"ok": True})
    resp.del_cookie(COOKIE, path="/")
    return resp


async def session_from_code(request):
    """POST /api/session/code {code}: a one-time code (desktop shortcut, `disnuts hangout --for`) -> cookie login."""
    DB_KEY, _, _ = _keys()
    body = await _json(request)
    db = request.app[DB_KEY]
    user = db.redeem_hangout_code(str(body.get("code", "")))
    if not user:
        return err("this login link is used up or expired", 403)
    return _logged_in(request, db.user(user["id"]))


# ---- logged in ---------------------------------------------------------------------------
async def session_from_token(request):
    """POST /api/session with a Bearer token (old #k= links, CLI logins) -> cookie login."""
    _, _, USER_KEY = _keys()
    return _logged_in(request, request[USER_KEY])


async def me(request):
    _, _, USER_KEY = _keys()
    return web.json_response(me_json(request[USER_KEY]))


async def set_password(request):
    DB_KEY, _, USER_KEY = _keys()
    db, u, lim = request.app[DB_KEY], request[USER_KEY], request.app[LIMITER_KEY]
    body = await _json(request)
    new, old = body.get("password"), body.get("old_password")
    if not isinstance(new, str):
        return err("pick a password")
    if u["has_password"] and not u["must_change"]:
        wait = lim.wait_seconds(u["name"])
        if wait:
            return err(f"too many wrong passwords: try again in {wait // 60 + 1} min", 429)
        stored = db.conn.execute("SELECT pw_hash FROM users WHERE id=?", (u["id"],)).fetchone()[0]
        if not isinstance(old, str) or not await _in_thread(dbmod.verify_password, old[:dbmod.PASSWORD_MAX], stored):
            lim.failed(u["name"])
            return err("your current password is wrong", 403)
    try:
        dbmod.check_password_rules(new)
    except dbmod.AuthError as e:
        return err(str(e))
    h = await _in_thread(dbmod.hash_password, new)
    db.conn.execute("UPDATE users SET pw_hash=?, must_change=0 WHERE id=?", (h, u["id"]))
    # Log out every other browser; keep (or start) this one.
    sid = request.cookies.get(COOKIE)
    keep = sid if db.user_by_session(sid) else None
    db.end_other_sessions(u["id"], keep)
    resp = web.json_response({"me": me_json(db.user(u["id"]))})
    if not keep:
        set_cookie(request, resp, db.create_session(u["id"]))
    return resp


async def get_settings(request):
    DB_KEY, _, USER_KEY = _keys()
    data, updated = request.app[DB_KEY].settings(request[USER_KEY]["id"])
    return web.json_response({"settings": data, "updated_at": updated})


async def put_settings(request):
    """PUT /api/settings {settings: {...}}: the web app's own settings object, stored as-is for this user."""
    DB_KEY, _, USER_KEY = _keys()
    body = await _json(request)
    try:
        updated = request.app[DB_KEY].save_settings(request[USER_KEY]["id"], body.get("settings"))
    except ValueError as e:
        return err(str(e), 413 if "too big" in str(e) else 400)
    return web.json_response({"ok": True, "updated_at": updated})


async def list_sessions(request):
    DB_KEY, _, USER_KEY = _keys()
    return web.json_response({"sessions": request.app[DB_KEY].sessions(request[USER_KEY]["id"],
                                                                       request.cookies.get(COOKIE))})


async def end_session(request):
    """DELETE /api/sessions/{id}: log out one of your own logins (another device, or this one)."""
    DB_KEY, _, USER_KEY = _keys()
    db, u = request.app[DB_KEY], request[USER_KEY]
    ref = request.match_info["id"]
    current = [s for s in db.sessions(u["id"], request.cookies.get(COOKIE)) if s["current"]]
    if not db.end_session_by_ref(u["id"], ref):
        return err("no such login (already ended?)", 404)
    resp = web.json_response({"ok": True, "was_current": bool(current and current[0]["id"] == ref)})
    if current and current[0]["id"] == ref:
        resp.del_cookie(COOKIE, path="/")
    return resp


async def logout_all(request):
    """POST /api/logout-all: end every login of this account (all browsers, old links, the CLI key)."""
    from .server import close_user_sockets
    DB_KEY, _, USER_KEY = _keys()
    u = request[USER_KEY]
    request.app[DB_KEY].end_all_sessions(u["id"])
    await close_user_sockets(request.app, u["id"])
    resp = web.json_response({"ok": True})
    resp.del_cookie(COOKIE, path="/")
    return resp


async def set_theme(request):
    DB_KEY, _, USER_KEY = _keys()
    body = await _json(request)
    try:
        request.app[DB_KEY].set_theme(request[USER_KEY]["id"], str(body.get("theme", "")))
    except ValueError as e:
        return err(str(e))
    return web.json_response({"ok": True})


async def members(request):
    DB_KEY, _, _ = _keys()
    from .avatars import parse
    return web.json_response({"members": [{"id": m["id"], "name": m["name"], "is_admin": bool(m["is_admin"]),
                                           "avatar": parse(m["avatar"]), "display_name": m["display_name"] or ""}
                                          for m in request.app[DB_KEY].members()]})


async def hangout_session(request):
    """POST /api/hangout/session: voice/screen-share session for the logged-in user (no one-time code dance)."""
    from .hangout import HANGOUT_KEY
    _, _, USER_KEY = _keys()
    u = request[USER_KEY]
    return web.json_response({"session": request.app[HANGOUT_KEY].new_session(u["id"], u["name"]), "name": u["name"]})


# ---- host tools ---------------------------------------------------------------------------
def _admin(request):
    _, _, USER_KEY = _keys()
    if not request[USER_KEY]["is_admin"]:
        raise web.HTTPForbidden(text=json.dumps({"error": "host only"}), content_type="application/json")
    return request[USER_KEY]


async def admin_users(request):
    DB_KEY, _, _ = _keys()
    _admin(request)
    users = [{"name": u["name"], "has_password": bool(u["has_password"]), "is_admin": bool(u["is_admin"])}
             for u in request.app[DB_KEY].list_users()]
    return web.json_response({"users": users})


async def admin_invite(request):
    DB_KEY, CFG_KEY, _ = _keys()
    _admin(request)
    try:
        body = await request.json()
    except Exception:
        body = {}
    minutes = body.get("minutes") if isinstance(body, dict) else None
    minutes = float(minutes) if isinstance(minutes, (int, float)) and 1 <= minutes <= 7 * 24 * 60 \
        else request.app[CFG_KEY].invite_minutes
    code, expires = request.app[DB_KEY].create_invite(minutes)
    return web.json_response({"code": code, "expires_at": expires, "minutes": minutes})


async def admin_kick(request):
    DB_KEY, _, _ = _keys()
    me_ = _admin(request)
    name = str((await _json(request)).get("name", ""))
    if name.lower() == me_["name"].lower():
        return err("you can't kick yourself")
    from .avatars import delete_photo
    from .invites import cancel_open_invites, remove_user_slot
    row = request.app[DB_KEY].user_by_name(name)
    if row:
        remove_user_slot(request.app, row)
        cancel_open_invites(request.app, row["id"])
        delete_photo(request.app, row["id"])
    if not request.app[DB_KEY].kick(name):
        return err("no user with that name", 404)
    return web.json_response({"ok": True})


async def admin_reset(request):
    DB_KEY, _, _ = _keys()
    _admin(request)
    name = str((await _json(request)).get("name", ""))
    pw = request.app[DB_KEY].reset_password(name)
    if not pw:
        return err("no user with that name", 404)
    return web.json_response({"name": name, "temp_password": pw})


# ---- stall walls ----------------------------------------------------------------------------
def clean_mark(m) -> dict:
    """Only the fields the wall drawer uses, with sane sizes. Raises ValueError."""
    if not isinstance(m, dict):
        raise ValueError("bad mark")
    num = lambda v, lo=-5000, hi=5000: max(lo, min(hi, round(float(v), 1)))
    k, t, p = m.get("k"), m.get("t"), m.get("p")
    if k not in ("line", "text") or t not in ("key", "marker") or p not in WALL_PANELS:
        raise ValueError("bad mark")
    c = m.get("c") if isinstance(m.get("c"), str) and COLOR_RE.match(m.get("c")) else "#1b2430"
    out = {"k": k, "t": t, "p": p, "c": c}
    if k == "line":
        pts = m.get("pts")
        if not isinstance(pts, list) or not 1 <= len(pts) <= 2000:
            raise ValueError("bad mark")
        out["pts"] = [[num(a), num(b)] for a, b in pts]
        out["w"] = 2 if m.get("w") == 2 else 1
        out["s"] = int(m.get("s", 0)) % 9
    else:
        txt = str(m.get("txt", "")).strip()[:20]
        if not txt:
            raise ValueError("empty tag")
        out.update(txt=txt, x=num(m.get("x", 0)), y=num(m.get("y", 0)), r=num(m.get("r", 0), -1, 1))
    return out


async def wall_get(request):
    DB_KEY, _, _ = _keys()
    return web.json_response({"marks": request.app[DB_KEY].wall_marks()})


async def wall_add(request):
    from .server import broadcast_all
    DB_KEY, _, USER_KEY = _keys()
    body = await _json(request)
    try:
        mark = clean_mark(body.get("mark"))
    except (ValueError, TypeError):
        return err("bad wall mark")
    saved = request.app[DB_KEY].add_wall_mark(request[USER_KEY]["id"], mark)
    await broadcast_all(request.app, {"type": "wall", "op": "add", "mark": saved})
    return web.json_response({"mark": saved})


async def wall_delete(request):
    from .server import broadcast_all
    DB_KEY, _, USER_KEY = _keys()
    u = request[USER_KEY]
    try:
        mid = int(request.match_info["id"])
    except ValueError:
        return err("bad id")
    if not request.app[DB_KEY].delete_wall_mark(mid, u["id"], bool(u["is_admin"])):
        return err("not your mark (or already gone)", 404)
    await broadcast_all(request.app, {"type": "wall", "op": "delete", "id": mid})
    return web.json_response({"ok": True})


async def wall_clear(request):
    from .server import broadcast_all
    DB_KEY, _, _ = _keys()
    request.app[DB_KEY].clear_wall()
    await broadcast_all(request.app, {"type": "wall", "op": "clear"})
    return web.json_response({"ok": True})


# ---- the app page ------------------------------------------------------------------------------
SECURITY_HEADERS = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
}
APP_CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; font-src 'self'; "
           "connect-src 'self' ws: wss:; img-src 'self' data: blob:; media-src 'self' blob: mediastream:; "
           "frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
STATIC = {"/": ("app.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
          "/app.css": ("app.css", "text/css")}


class WebFiles:
    """The web app's files: a copy in the hotfix folder (cfg.web_dir) wins over the built-in one, file by file.

    `version()` is a short hash over the files being served; it changes when a hotfix lands, and
    the web app shows "new version available" when the hash it was loaded with is stale."""
    NAMES = ("app.html", "app.js", "app.css", "kit/hud.css", "kit/hud.js", "kit/xp.css", "kit/xp.js")

    def __init__(self, override: Path | None):
        self.override = Path(override) if override else None
        self._sig = None
        self._version = ""

    def path(self, fname: str) -> Path:
        if self.override is not None:
            p = self.override / fname
            try:
                if p.is_file():
                    return p
            except OSError:
                pass
        return WEB_DIR / fname

    def _signature(self):
        out = []
        for n in self.NAMES:
            p = self.path(n)
            try:
                st = p.stat()
                out.append((str(p), st.st_mtime_ns, st.st_size))
            except OSError:
                out.append((str(p), 0, 0))
        return tuple(out)

    def version(self) -> str:
        sig = self._signature()
        if sig != self._sig:
            h = hashlib.sha256()
            for n in self.NAMES:
                try:
                    h.update(self.path(n).read_bytes())
                except OSError:
                    pass
                h.update(b"\0")
            self._sig, self._version = sig, h.hexdigest()[:16]
        return self._version

    def read(self, fname: str) -> bytes:
        return self.path(fname).read_bytes()


    def kit_path(self, rel: str) -> Path | None:
        """A file under web/kit/ (the hotfix folder's kit/ wins), or None for anything unsafe or missing."""
        if not KIT_REL_RE.match(rel) or any(part in ("", ".", "..") or part.startswith(".") for part in rel.split("/")):
            return None
        roots = ([self.override / "kit"] if self.override is not None else []) + [WEB_DIR / "kit"]
        for root in roots:
            try:
                base = root.resolve()
                p = (root / rel).resolve()
                p.relative_to(base)          # still inside kit/ after resolving links
                if p.is_file():
                    return p
            except (OSError, ValueError):
                continue
        return None


# The UI's own files (HUD stylesheet and script, fonts, portraits, the backdrop still, icons), served from web/kit/.
KIT_TYPES = {".css": "text/css", ".js": "text/javascript", ".ttf": "font/ttf", ".woff2": "font/woff2",
             ".jpg": "image/jpeg", ".png": "image/png", ".webp": "image/webp", ".svg": "image/svg+xml",
             ".txt": "text/plain", ".webm": "audio/webm"}
KIT_REL_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.\-]*(/[A-Za-z0-9_][A-Za-z0-9_.\-]*){0,4}$")
KIT_MAX = 4 * 1024 * 1024

WEB_KEY = web.AppKey("web_files", WebFiles)
VERSION_MARK = b"__DISNUTS_WEB_VERSION__"


async def static(request):
    fname, ctype = STATIC[request.path]
    files = request.app[WEB_KEY]
    headers = dict(SECURITY_HEADERS)
    body = files.read(fname)
    if ctype == "text/html":
        headers["Content-Security-Policy"] = APP_CSP
        body = body.replace(VERSION_MARK, files.version().encode())
    return web.Response(body=body, content_type=ctype, charset="utf-8", headers=headers)


async def kit_file(request):
    """GET /kit/<path>: a UI asset. Only known file types, only inside web/kit/, never a directory listing."""
    rel = request.match_info.get("tail", "")
    ext = ("." + rel.rsplit(".", 1)[-1].lower()) if "." in rel else ""
    ctype = KIT_TYPES.get(ext)
    p = request.app[WEB_KEY].kit_path(rel) if ctype else None
    if p is None:
        return web.Response(status=404, text="not found", headers={"X-Content-Type-Options": "nosniff"})
    try:
        body = p.read_bytes()
    except OSError:
        return web.Response(status=404, text="not found", headers={"X-Content-Type-Options": "nosniff"})
    if len(body) > KIT_MAX:
        return web.Response(status=404, text="not found", headers={"X-Content-Type-Options": "nosniff"})
    headers = {"X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
               # code and styles follow hotfixes at once; pictures and fonts never change under the same name
               "Cache-Control": "no-cache" if ext in (".css", ".js") else "public, max-age=604800"}
    if ext == ".svg":
        headers["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'; sandbox"
    text = ctype.startswith("text/")
    return web.Response(body=body, content_type=ctype, charset="utf-8" if text else None, headers=headers)


async def web_version(request):
    """GET /api/version (public): the server program version and the web app files' hash."""
    from . import __version__
    return web.json_response({"version": __version__, "web": request.app[WEB_KEY].version()})


PUBLIC = {"/api/signup", "/api/login", "/api/logout", "/api/session/code", "/api/version"}


def setup(app: web.Application, web_dir: Path | None = None):
    app[LIMITER_KEY] = LoginLimiter()
    app[WEB_KEY] = WebFiles(web_dir)
    r = app.router
    r.add_get("/api/version", web_version)
    r.add_get("/api/settings", get_settings)
    r.add_put("/api/settings", put_settings)
    r.add_get("/api/sessions", list_sessions)
    r.add_delete("/api/sessions/{id}", end_session)
    r.add_post("/api/logout-all", logout_all)
    for path in STATIC:
        r.add_get(path, static)
    r.add_get("/kit/{tail:.+}", kit_file)
    r.add_post("/api/signup", signup)
    r.add_post("/api/login", login)
    r.add_post("/api/logout", logout)
    r.add_post("/api/session/code", session_from_code)
    r.add_post("/api/session", session_from_token)
    r.add_post("/api/password", set_password)
    r.add_post("/api/me/theme", set_theme)
    r.add_get("/api/members", members)
    r.add_post("/api/hangout/session", hangout_session)
    r.add_get("/api/admin/users", admin_users)
    r.add_post("/api/admin/invite", admin_invite)
    r.add_post("/api/admin/kick", admin_kick)
    r.add_post("/api/admin/reset", admin_reset)
    r.add_get("/api/wall", wall_get)
    r.add_post("/api/wall", wall_add)
    r.add_post("/api/wall/clear", wall_clear)
    r.add_delete("/api/wall/{id}", wall_delete)
