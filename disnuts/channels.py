"""Channels, categories and the server's name + icon.

Channels are rows (db.channels): a normalised unique name, text or voice, an optional category,
a topic and a position. Who may:
  * the host (users.is_admin): everything;
  * members: create channels and categories when the server setting "members_can_create_channels"
    is on (the default for a friends server); edit, reorder or delete only what they created.
Every change goes out at once to every open web app ({"type": "channels", ...}) so nobody reloads.

The server icon is one small picture (PNG, JPEG or WebP, checked by its first bytes) stored in the
server's data folder. Only logged-in members can fetch it. Nothing here is logged.
"""
from __future__ import annotations

from aiohttp import web

from .avatars import TYPES, image_type
from .db import NotFound

MAX_ICON = 256 * 1024


def _keys():
    from .server import CFG_KEY, DB_KEY, USER_KEY
    return DB_KEY, CFG_KEY, USER_KEY


def err(msg: str, status: int = 400):
    return web.json_response({"error": msg}, status=status)


async def _body(request) -> dict:
    try:
        b = await request.json()
    except Exception:
        b = None
    return b if isinstance(b, dict) else {}


def can_create(db, user) -> bool:
    return bool(user["is_admin"]) or bool(db.server_settings()["members_can_create_channels"])


def can_manage(user, row: dict) -> bool:
    return bool(user["is_admin"]) or (row.get("created_by") is not None and row["created_by"] == user["id"])


def server_info(db) -> dict:
    s = db.server_settings()
    return {"name": s["server_name"], "icon": s["server_icon"] or None,
            "members_can_create_channels": s["members_can_create_channels"]}


def state(db, user=None) -> dict:
    out = {"channels": db.channels(), "categories": db.categories(), "server": server_info(db)}
    if user is not None:
        out["can_create"] = can_create(db, user)
    return out


async def tell_all(app, **extra):
    """Send the whole channel list to every web app (small: a friends server has a few dozen at most)."""
    from .server import broadcast_all
    DB_KEY, _, _ = _keys()
    await broadcast_all(app, {"type": "channels", **state(app[DB_KEY]), **extra})


def _id(request) -> int | None:
    try:
        return int(request.match_info["id"])
    except ValueError:
        return None


async def ensure_text(app, user, name) -> str:
    """The text channel a message goes to. An unknown name is made on the spot (older clients and
    `disnuts say --channel NEW` did that) when this person may create channels. Raises ValueError."""
    from .db import normalize_channel
    DB_KEY, _, _ = _keys()
    db = app[DB_KEY]
    name = normalize_channel(name)
    ch = db.channel(name)
    if ch:
        if ch["kind"] != "text":
            raise ValueError(f"{name} is a voice channel")
        return name
    if not can_create(db, user):
        raise ValueError(f"there's no channel called {name}")
    ch = db.create_channel(name, "text", created_by=user["id"])
    await tell_all(app, created=ch["id"])
    return name


# ---- channels ------------------------------------------------------------------------------
async def list_channels(request):
    DB_KEY, _, USER_KEY = _keys()
    return web.json_response(state(request.app[DB_KEY], request[USER_KEY]))


async def create_channel(request):
    """POST /api/channels {name, kind: text|voice, category_id?, topic?}"""
    DB_KEY, _, USER_KEY = _keys()
    db, u, b = request.app[DB_KEY], request[USER_KEY], await _body(request)
    if not can_create(db, u):
        return err("only the host can make channels on this server", 403)
    try:
        ch = db.create_channel(str(b.get("name", "")), str(b.get("kind") or "text"), b.get("category_id"),
                               str(b.get("topic") or ""), created_by=u["id"])
    except NotFound as e:
        return err(str(e), 404)
    except ValueError as e:
        return err(str(e))
    await tell_all(request.app, created=ch["id"])
    return web.json_response({"channel": ch})


async def update_channel(request):
    """PATCH /api/channels/{id} {name?, topic?, category_id?, position?, user_limit?}: its creator or the host."""
    DB_KEY, _, USER_KEY = _keys()
    db, u, cid = request.app[DB_KEY], request[USER_KEY], _id(request)
    ch = db.channel(cid) if cid is not None else None
    if not ch:
        return err("that channel is gone", 404)
    if not can_manage(u, ch):
        return err("only the person who made this channel, or the host, can change it", 403)
    b = await _body(request)
    try:
        new, old = db.update_channel(ch["id"], name=b.get("name"), topic=b.get("topic"),
                                     category_id=b["category_id"] if "category_id" in b else ...,
                                     position=b.get("position"), user_limit=b.get("user_limit"))
    except NotFound as e:
        return err(str(e), 404)
    except ValueError as e:
        return err(str(e))
    if old:
        await _renamed(request.app, new, old)
    await tell_all(request.app, **({"renamed": {"from": old, "to": new["name"]}} if old else {}))
    return web.json_response({"channel": new})


async def _renamed(app, ch: dict, old: str):
    from .server import SOCKETS_KEY
    from . import hangout
    for c in list(app[SOCKETS_KEY]):     # terminal chats sitting in the old name follow it
        if c.channel == old:
            c.channel = ch["name"]
    if ch["kind"] == "voice":
        await hangout.rename_room(app, old, ch["name"])


async def delete_channel(request):
    """DELETE /api/channels/{id}: its creator or the host. Every message and clip in it goes too."""
    DB_KEY, CFG_KEY, USER_KEY = _keys()
    db, u, cid = request.app[DB_KEY], request[USER_KEY], _id(request)
    ch = db.channel(cid) if cid is not None else None
    if not ch:
        return err("that channel is gone", 404)
    if not can_manage(u, ch):
        return err("only the person who made this channel, or the host, can delete it", 403)
    try:
        ch, rows = db.delete_channel(ch["id"])
    except ValueError as e:
        return err(str(e))
    for clip_id in {r["clip_id"] for r in rows if r.get("clip_id")}:
        (request.app[CFG_KEY].clips_dir / f"{clip_id}.bin").unlink(missing_ok=True)
    if ch["kind"] == "voice":
        from . import hangout
        await hangout.close_room(request.app, ch["name"])
    await tell_all(request.app, removed=ch["name"])
    return web.json_response({"deleted": ch["name"], "messages": len([r for r in rows if r["id"] is not None])})


# ---- categories ----------------------------------------------------------------------------
async def create_category(request):
    DB_KEY, _, USER_KEY = _keys()
    db, u = request.app[DB_KEY], request[USER_KEY]
    if not can_create(db, u):
        return err("only the host can make categories on this server", 403)
    try:
        cat = db.create_category(str((await _body(request)).get("name", "")), created_by=u["id"])
    except ValueError as e:
        return err(str(e))
    await tell_all(request.app)
    return web.json_response({"category": cat})


async def update_category(request):
    DB_KEY, _, USER_KEY = _keys()
    db, u, cid = request.app[DB_KEY], request[USER_KEY], _id(request)
    cat = db.category(cid) if cid is not None else None
    if not cat:
        return err("that category is gone", 404)
    if not can_manage(u, cat):
        return err("only the person who made this category, or the host, can change it", 403)
    b = await _body(request)
    try:
        cat = db.update_category(cat["id"], name=b.get("name"), position=b.get("position"))
    except ValueError as e:
        return err(str(e))
    await tell_all(request.app)
    return web.json_response({"category": cat})


async def delete_category(request):
    """DELETE /api/categories/{id}: its channels stay, uncategorised."""
    DB_KEY, _, USER_KEY = _keys()
    db, u, cid = request.app[DB_KEY], request[USER_KEY], _id(request)
    cat = db.category(cid) if cid is not None else None
    if not cat:
        return err("that category is gone", 404)
    if not can_manage(u, cat):
        return err("only the person who made this category, or the host, can delete it", 403)
    db.delete_category(cat["id"])
    await tell_all(request.app)
    return web.json_response({"deleted": cat["id"]})


# ---- the server: name + icon ---------------------------------------------------------------
def _icon_files(cfg):
    return [cfg.data_dir / f"server-icon.{t}" for t in TYPES]


async def get_server(request):
    DB_KEY, _, USER_KEY = _keys()
    db, u = request.app[DB_KEY], request[USER_KEY]
    return web.json_response({"server": server_info(db), "is_admin": bool(u["is_admin"]), "can_create": can_create(db, u)})


async def put_server(request):
    """PUT /api/server {name?, members_can_create_channels?}: host only."""
    DB_KEY, _, USER_KEY = _keys()
    db, u = request.app[DB_KEY], request[USER_KEY]
    if not u["is_admin"]:
        return err("host only", 403)
    b = await _body(request)
    try:
        if "name" in b:
            db.set_server_setting("server_name", b["name"] if isinstance(b["name"], str) else None)
        if "members_can_create_channels" in b:
            db.set_server_setting("members_can_create_channels", b["members_can_create_channels"])
    except ValueError as e:
        return err(str(e))
    await tell_all(request.app)
    return web.json_response({"server": server_info(db)})


async def put_icon(request):
    """PUT /api/server/icon (the picture's bytes): host only, at most MAX_ICON bytes."""
    DB_KEY, CFG_KEY, USER_KEY = _keys()
    db, cfg = request.app[DB_KEY], request.app[CFG_KEY]
    if not request[USER_KEY]["is_admin"]:
        return err("host only", 403)
    data = bytearray()
    async for chunk in request.content.iter_chunked(64 * 1024):
        data += chunk
        if len(data) > MAX_ICON:
            return err(f"server icons can be at most {MAX_ICON // 1024} KB", 413)
    kind = image_type(bytes(data))
    if not kind:
        return err("server icons must be PNG, JPEG or WebP pictures")
    for p in _icon_files(cfg):
        p.unlink(missing_ok=True)
    (cfg.data_dir / f"server-icon.{kind}").write_bytes(bytes(data))
    db.set_server_setting("server_icon", db.server_settings()["server_icon"] + 1)
    await tell_all(request.app)
    return web.json_response({"server": server_info(db)})


async def delete_icon(request):
    DB_KEY, CFG_KEY, USER_KEY = _keys()
    db = request.app[DB_KEY]
    if not request[USER_KEY]["is_admin"]:
        return err("host only", 403)
    for p in _icon_files(request.app[CFG_KEY]):
        p.unlink(missing_ok=True)
    db.set_server_setting("server_icon", 0)
    await tell_all(request.app)
    return web.json_response({"server": server_info(db)})


async def get_icon(request):
    _, CFG_KEY, _ = _keys()
    for p in _icon_files(request.app[CFG_KEY]):
        if p.is_file():
            return web.FileResponse(p, headers={
                "Content-Type": TYPES[p.suffix[1:]], "X-Content-Type-Options": "nosniff",
                "Content-Security-Policy": "default-src 'none'; sandbox", "Cache-Control": "private, max-age=3600"})
    return err("this server has no icon", 404)


def setup(app: web.Application):
    r = app.router
    r.add_get("/api/channels", list_channels)
    r.add_post("/api/channels", create_channel)
    r.add_patch("/api/channels/{id}", update_channel)
    r.add_delete("/api/channels/{id}", delete_channel)
    r.add_post("/api/categories", create_category)
    r.add_patch("/api/categories/{id}", update_category)
    r.add_delete("/api/categories/{id}", delete_category)
    r.add_get("/api/server", get_server)
    r.add_put("/api/server", put_server)
    r.add_get("/api/server/icon", get_icon)
    r.add_put("/api/server/icon", put_icon)
    r.add_delete("/api/server/icon", delete_icon)
