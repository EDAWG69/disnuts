"""Profile pictures: an initials tile, one of the bundled portraits, or a small uploaded photo.

  users.avatar = {"kind": "initials", "c": 0-7}          colored tile with the first letter
               | {"kind": "preset", "id": "pug"}         a portrait from web/kit/avatars/ (when bundled)
               | {"kind": "photo", "t": "jpeg", "v": N}  an uploaded photo, stored in data/avatars/
               | NULL                                    the default initials tile

Photos are resized in the browser (128x128) before upload; the server only accepts PNG, JPEG or
WebP (checked by their first bytes, not by what the browser claims), at most MAX_PHOTO bytes,
stores one file per person (replacing the old one) and serves it with nosniff and a sandbox CSP.
Only logged-in members can fetch photos. The portraits are public files (the sign-up page shows them).
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

from aiohttp import web

PRESET_DIR = Path(__file__).parent / "web" / "kit" / "avatars"
PRESET_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,40}$")
MAX_PHOTO = 64 * 1024
COLORS = 8
TYPES = {"png": "image/png", "jpeg": "image/jpeg", "webp": "image/webp"}


def presets() -> list[str]:
    try:
        return sorted(p.stem for p in PRESET_DIR.iterdir()
                      if p.suffix.lower() in (".jpg", ".png", ".webp") and PRESET_RE.match(p.stem))
    except OSError:
        return []


def preset_file(pid: str) -> Path | None:
    if not PRESET_RE.match(pid or ""):
        return None
    for ext in (".jpg", ".png", ".webp"):
        p = PRESET_DIR / (pid + ext)
        if p.is_file():
            return p
    return None


def clean(spec) -> dict | None:
    """A stored avatar from what the browser sent (raises ValueError). Photos go through upload_photo."""
    if spec is None:
        return None
    if not isinstance(spec, dict):
        raise ValueError("bad avatar")
    kind = spec.get("kind")
    if kind == "initials":
        c = spec.get("c", 0)
        if not isinstance(c, int) or not 0 <= c < COLORS:
            raise ValueError("bad avatar color")
        return {"kind": "initials", "c": c}
    if kind == "preset":
        pid = str(spec.get("id", ""))
        if not preset_file(pid):
            raise ValueError("unknown picture")
        return {"kind": "preset", "id": pid}
    raise ValueError("bad avatar")


def parse(raw: str | None) -> dict | None:
    try:
        v = json.loads(raw) if raw else None
    except ValueError:
        return None
    return v if isinstance(v, dict) else None


def image_type(data: bytes) -> str | None:
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:3] == b"\xff\xd8\xff":
        return "jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def photo_dir(app) -> Path:
    from .server import CFG_KEY
    return app[CFG_KEY].data_dir / "avatars"


def photo_path(app, user_id: int) -> Path:
    return photo_dir(app) / f"{int(user_id)}.img"


def delete_photo(app, user_id: int):
    try:
        photo_path(app, user_id).unlink()
    except OSError:
        pass


# ---- endpoints ------------------------------------------------------------------------------------
def _keys():
    from .server import DB_KEY, USER_KEY
    return DB_KEY, USER_KEY


def err(msg: str, status: int = 400):
    return web.json_response({"error": msg}, status=status)


async def list_presets(request):
    """GET /avatars/presets.json (public: the sign-up page shows them)."""
    return web.json_response({"presets": presets()}, headers={"Cache-Control": "max-age=3600"})


async def get_preset(request):
    p = preset_file(request.match_info["id"])
    if not p:
        return err("no such picture", 404)
    ctype = {".jpg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}[p.suffix.lower()]
    return web.Response(body=p.read_bytes(), content_type=ctype,
                        headers={"Cache-Control": "max-age=86400", "X-Content-Type-Options": "nosniff"})


async def set_avatar(request):
    """PUT /api/me/avatar {avatar: {...}}: initials or a portrait (a photo uses PUT /api/me/avatar/photo)."""
    DB_KEY, USER_KEY = _keys()
    try:
        body = await request.json()
        spec = clean(body.get("avatar") if isinstance(body, dict) else None)
    except ValueError as e:
        return err(str(e))
    except Exception:
        return err("expected JSON")
    u = request[USER_KEY]
    request.app[DB_KEY].set_avatar(u["id"], spec)
    delete_photo(request.app, u["id"])
    await _changed(request.app)
    return web.json_response({"avatar": spec})


async def upload_photo(request):
    """PUT /api/me/avatar/photo (raw image bytes, already resized by the app)."""
    DB_KEY, USER_KEY = _keys()
    if request.content_length is not None and request.content_length > MAX_PHOTO:
        return err(f"pictures can be at most {MAX_PHOTO // 1024} KB", 413)
    data = bytearray()
    async for chunk in request.content.iter_chunked(16 * 1024):
        data += chunk
        if len(data) > MAX_PHOTO:
            return err(f"pictures can be at most {MAX_PHOTO // 1024} KB", 413)
    kind = image_type(bytes(data))
    if not kind:
        return err("use a PNG, JPEG or WebP picture", 415)
    u = request[USER_KEY]
    d = photo_dir(request.app)
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / f"{int(u['id'])}.tmp"
    tmp.write_bytes(bytes(data))
    os.replace(tmp, photo_path(request.app, u["id"]))
    spec = {"kind": "photo", "t": kind, "v": int(time.time() * 1000)}
    request.app[DB_KEY].set_avatar(u["id"], spec)
    await _changed(request.app)
    return web.json_response({"avatar": spec})


async def get_photo(request):
    """GET /api/avatars/{user_id} (members only)."""
    DB_KEY, _ = _keys()
    try:
        uid = int(request.match_info["id"])
    except ValueError:
        return err("bad id")
    u = request.app[DB_KEY].user(uid)
    spec = parse(u["avatar"]) if u else None
    p = photo_path(request.app, uid)
    if not spec or spec.get("kind") != "photo" or not p.is_file():
        return err("no picture", 404)
    return web.Response(body=p.read_bytes(), content_type=TYPES.get(spec.get("t"), "application/octet-stream"),
                        headers={"Cache-Control": "private, max-age=86400", "X-Content-Type-Options": "nosniff",
                                 "Content-Security-Policy": "default-src 'none'; sandbox"})


async def _changed(app):
    from .server import broadcast_all
    await broadcast_all(app, {"type": "members"})


def setup(app: web.Application):
    r = app.router
    r.add_get("/avatars/presets.json", list_presets)
    r.add_get("/avatars/preset/{id}", get_preset)
    r.add_put("/api/me/avatar", set_avatar)
    r.add_put("/api/me/avatar/photo", upload_photo)
    r.add_get("/api/avatars/{id}", get_photo)
