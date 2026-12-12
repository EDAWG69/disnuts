"""Editing and deleting messages and clips.

Deleting really deletes: the database row goes, and a clip's file is removed from disk. Every
open window is told at once so the message disappears everywhere. Editing replaces the text and
marks it "(edited)"; old versions are not kept anywhere.

Who may:
  * your own messages: edit and delete; your own clips: delete;
  * the host (users.is_admin): delete anyone's message or clip, purge a channel, delete
    everything older than N days, and choose whether a "message deleted" placeholder shows.
"""
from __future__ import annotations

import time

from aiohttp import web

from .db import normalize_channel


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


def _mine(msg: dict, user) -> bool:
    return msg["user"].lower() == user["name"].lower()


async def _send_channel(app, channel: str, payload: dict):
    from .server import SOCKETS_KEY
    for c in list(app[SOCKETS_KEY]):
        if (c.watch_all or c.channel == channel) and not c.ws.closed:
            try:
                await c.ws.send_json(payload)
            except Exception:
                pass


async def tell_deleted(app, rows: list[dict]):
    """Remove files of deleted clips and tell every window which message ids are gone."""
    DB_KEY, CFG_KEY, _ = _keys()
    for cid in {r["clip_id"] for r in rows if r.get("clip_id")}:
        (app[CFG_KEY].clips_dir / f"{cid}.bin").unlink(missing_ok=True)
    if not rows:
        return
    placeholder = app[DB_KEY].server_settings()["deleted_placeholder"]
    by_ch: dict[str, list[int]] = {}
    for r in rows:
        by_ch.setdefault(r["channel"], []).append(r["id"])
    for ch, ids in by_ch.items():
        await _send_channel(app, ch, {"type": "deleted", "channel": ch, "ids": ids, "placeholder": placeholder})


def _msg_id(request) -> int | None:
    try:
        return int(request.match_info["id"])
    except ValueError:
        return None


async def edit_message(request):
    """PATCH /api/messages/{id} {text}: your own text messages only (not even the host edits others)."""
    DB_KEY, _, USER_KEY = _keys()
    db, u, mid = request.app[DB_KEY], request[USER_KEY], _msg_id(request)
    msg = db.message(mid) if mid is not None else None
    if not msg:
        return err("that message is gone", 404)
    if not _mine(msg, u):
        return err("you can only edit your own messages", 403)
    if msg["kind"] != "text":
        return err("clips can't be edited")
    try:
        new = db.edit_message(mid, str((await _body(request)).get("text", "")))
    except ValueError as e:
        return err(str(e))
    await _send_channel(request.app, new["channel"], {"type": "edited", "message": new})
    return web.json_response({"message": new})


async def delete_message(request):
    """DELETE /api/messages/{id}: yours, or anyone's for the host. A clip message takes its file with it."""
    DB_KEY, _, USER_KEY = _keys()
    db, u, mid = request.app[DB_KEY], request[USER_KEY], _msg_id(request)
    msg = db.message(mid) if mid is not None else None
    if not msg:
        return err("that message is gone", 404)
    if not (_mine(msg, u) or u["is_admin"]):
        return err("you can only delete your own messages", 403)
    rows = db.delete_clip(msg["clip_id"]) if msg["clip_id"] else db.delete_messages("id=?", (mid,))
    await tell_deleted(request.app, rows)
    return web.json_response({"deleted": [r["id"] for r in rows]})


async def delete_clip(request):
    """DELETE /api/clips/{id}: the uploader or the host. Removes the file and the messages that posted it."""
    DB_KEY, CFG_KEY, USER_KEY = _keys()
    db, u = request.app[DB_KEY], request[USER_KEY]
    clip = db.clip(request.match_info["id"])
    if not clip:
        return err("no clip with that id", 404)
    if not (clip["uploader"].lower() == u["name"].lower() or u["is_admin"]):
        return err("you can only delete your own clips", 403)
    rows = db.delete_clip(clip["id"])
    request.app[CFG_KEY].clips_dir.joinpath(f"{clip['id']}.bin").unlink(missing_ok=True)
    await tell_deleted(request.app, rows)
    return web.json_response({"deleted": [r["id"] for r in rows]})


async def delete_all_mine(request):
    """POST /api/me/delete-all {confirm: "DELETE"}: every message and clip you ever posted."""
    DB_KEY, CFG_KEY, USER_KEY = _keys()
    db, u = request.app[DB_KEY], request[USER_KEY]
    if (await _body(request)).get("confirm") != "DELETE":
        return err("type DELETE to confirm")
    rows = db.delete_messages("user=? COLLATE NOCASE", (u["name"],))
    for c in db.conn.execute("SELECT id FROM clips WHERE uploader=? COLLATE NOCASE", (u["name"],)).fetchall():
        rows += db.delete_clip(c["id"])
        request.app[CFG_KEY].clips_dir.joinpath(f"{c['id']}.bin").unlink(missing_ok=True)
    await tell_deleted(request.app, rows)
    return web.json_response({"deleted": len(rows)})


async def host_purge(request):
    """POST /api/host/purge {channel} or {older_than_days}: host only."""
    DB_KEY, _, USER_KEY = _keys()
    if not request[USER_KEY]["is_admin"]:
        return err("host only", 403)
    db, body = request.app[DB_KEY], await _body(request)
    if body.get("channel"):
        try:
            ch = normalize_channel(str(body["channel"]))
        except ValueError as e:
            return err(str(e))
        rows = db.delete_messages("channel=?", (ch,))
    elif isinstance(body.get("older_than_days"), (int, float)) and body["older_than_days"] >= 0:
        rows = db.delete_messages("created_at<?", (time.time() - float(body["older_than_days"]) * 86400,))
    else:
        return err("say which channel, or how many days")
    await tell_deleted(request.app, rows)
    return web.json_response({"deleted": len(rows)})


async def host_settings_get(request):
    DB_KEY, _, USER_KEY = _keys()
    return web.json_response({"settings": request.app[DB_KEY].server_settings(),
                              "is_host": bool(request[USER_KEY]["is_admin"])})


async def host_settings_put(request):
    DB_KEY, _, USER_KEY = _keys()
    if not request[USER_KEY]["is_admin"]:
        return err("host only", 403)
    try:
        for k, v in (await _body(request)).items():
            if k == "server_icon":
                raise ValueError("change the icon with PUT /api/server/icon")
            request.app[DB_KEY].set_server_setting(k, v)
    except ValueError as e:
        return err(str(e))
    return web.json_response({"settings": request.app[DB_KEY].server_settings()})


def setup(app: web.Application):
    r = app.router
    r.add_patch("/api/messages/{id}", edit_message)
    r.add_delete("/api/messages/{id}", delete_message)
    r.add_delete("/api/clips/{id}", delete_clip)
    r.add_post("/api/me/delete-all", delete_all_mine)
    r.add_post("/api/host/purge", host_purge)
    r.add_get("/api/server-settings", host_settings_get)
    r.add_put("/api/server-settings", host_settings_put)
