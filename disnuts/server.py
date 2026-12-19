"""Disnuts server: HTTP API + WebSocket on one port (aiohttp)."""
from __future__ import annotations

import asyncio
import hashlib
import json
import mimetypes
import os
import re
import secrets
import shutil
import sys
from pathlib import Path
from urllib.parse import quote

from aiohttp import WSMsgType, web

from . import __version__, appupdate, auth, avatars, channels, hangout, hostadmin, invites, messages, profiles, xp
from .config import ServerConfig
from .db import DB, normalize_channel

CHUNK = 1 << 20  # 1 MiB
DB_KEY = web.AppKey("db", DB)
CFG_KEY = web.AppKey("cfg", ServerConfig)
SOCKETS_KEY = web.AppKey("sockets", set)
SWEEP_KEY = web.AppKey("sweep_seconds", float)
SWEEPER_KEY = web.AppKey("sweeper", asyncio.Task)
USER_KEY = web.RequestKey("user", object)
PUBLIC_PATHS = {"/api/health", "/api/join"} | auth.PUBLIC | invites.PUBLIC | appupdate.PUBLIC


class Conn:
    """One live WebSocket client."""
    __slots__ = ("ws", "user_id", "name", "channel", "watch_all")

    def __init__(self, ws, user_id, name):
        self.ws, self.user_id, self.name, self.channel = ws, user_id, name, "general"
        self.watch_all = False   # the web app wants every channel (unread dots); the CLI wants one


def err(msg: str, status: int = 400):
    return web.json_response({"error": msg}, status=status)


def human_size(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


def safe_filename(name: str) -> str:
    name = os.path.basename(name.replace("\\", "/")).strip()
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(". ")
    return name[:180] or "clip"


def bearer(request: web.Request) -> str | None:
    h = request.headers.get("Authorization", "")
    if h.startswith("Bearer "):
        return h[7:].strip()
    return None


def peer_ip(request: web.Request) -> str:
    ip = (request.remote or "").split("%")[0]
    return ip[7:] if ip.startswith("::ffff:") else ip


@web.middleware
async def auth_middleware(request: web.Request, handler):
    path = request.path
    # A retired invite slot or a removed person's network address: refused at once, before anything
    # else, even though the tunnel only drops their peer at the host's next admin moment.
    why = request.app[invites.POOL_KEY].retired_ips().get(peer_ip(request))
    if why:
        return err(why, 403)
    if (path.startswith("/api/") and path not in PUBLIC_PATHS) or path == "/ws":
        db = request.app[DB_KEY]
        token = bearer(request)
        if token:
            row = db.user_by_token(token)
            user = db.user(row["id"]) if row else None
        else:   # browser: session cookie
            user = db.user_by_session(request.cookies.get(auth.COOKIE))
            if user and (request.method not in ("GET", "HEAD") or path == "/ws") and not auth.same_origin(request):
                return err("cross-site request refused", 403)
        if not user:
            return err("not logged in (or kicked): log in again, or ask the host for a new invite", 401)
        request[USER_KEY] = user
    return await handler(request)


async def broadcast_all(app: web.Application, msg: dict):
    """To every chat socket that is the web app (presence, voice roster, stall walls)."""
    payload = json.dumps(msg)
    for c in list(app[SOCKETS_KEY]):
        if c.watch_all and not c.ws.closed:
            try:
                await c.ws.send_str(payload)
            except Exception:
                pass


def presence_msg(app) -> dict:
    return {"type": "presence", "online": sorted({c.name for c in app[SOCKETS_KEY]}, key=str.lower)}


async def broadcast(app: web.Application, message: dict):
    payload = json.dumps({"type": "message", "message": message})
    for c in list(app[SOCKETS_KEY]):
        if (c.channel == message["channel"] or c.watch_all) and not c.ws.closed:
            try:
                await c.ws.send_str(payload)
            except Exception:
                pass


# ---- handlers --------------------------------------------------------------
async def ca_cert(request):
    """The server's own CA certificate (public, not secret): devices install it once to trust HTTPS."""
    p = request.app[CFG_KEY].tls_dir / "ca.crt"
    if not p.exists():
        return err("this server has no certificate authority (HTTPS is off)", 404)
    return web.Response(body=p.read_bytes(), headers={
        "Content-Type": "application/x-x509-ca-cert",
        "Content-Disposition": 'attachment; filename="disnuts-ca.crt"'})


async def health(request):
    return web.json_response({"ok": True, "app": "disnuts", "version": __version__})


async def join(request):
    try:
        body = await request.json()
    except Exception:
        return err("expected JSON {code, name}")
    from .db import InviteError
    try:
        token = request.app[DB_KEY].redeem_invite(str(body.get("code", "")), str(body.get("name", "")))
    except InviteError as e:
        return err(str(e), 403)
    return web.json_response({"token": token, "name": str(body.get("name", "")).strip()})


async def online(request):
    names = sorted({c.name for c in request.app[SOCKETS_KEY]})
    return web.json_response({"online": names})


async def get_messages(request):
    try:
        ch = normalize_channel(request.query.get("channel"))
        limit = int(request.query.get("limit", 50))
        after = request.query.get("after")
        after = int(after) if after not in (None, "") else None
        before = request.query.get("before")
        before = int(before) if before not in (None, "") else None
    except ValueError as e:
        return err(str(e))
    return web.json_response({"channel": ch, "messages": request.app[DB_KEY].messages(ch, limit, after, before)})


async def post_message(request):
    try:
        body = await request.json()
        ch = await channels.ensure_text(request.app, request[USER_KEY], body.get("channel"))
        msg = request.app[DB_KEY].add_message(ch, request[USER_KEY]["name"], str(body.get("text", "")),
                                              reply_to=body.get("reply_to"))
    except ValueError as e:
        return err(str(e))
    await broadcast(request.app, msg)
    await xp.on_posted(request.app, msg, request[USER_KEY]["id"])
    return web.json_response({"message": msg})


async def upload_clip(request):
    app = request.app
    db, cfg = app[DB_KEY], app[CFG_KEY]
    try:
        ch = await channels.ensure_text(app, request[USER_KEY], request.query.get("channel"))
    except ValueError as e:
        return err(str(e))
    name = safe_filename(request.query.get("name") or "clip")
    expected = request.headers.get("X-File-Size")
    expected = int(expected) if expected and expected.isdigit() else None
    if expected is None and request.content_length is not None:
        expected = request.content_length
    cfg.clips_dir.mkdir(parents=True, exist_ok=True)
    room = clip_room(cfg, db)
    if expected is not None:
        problem = clip_too_big(cfg, room, expected)
        if problem:
            return err(problem, 413)

    clip_id = secrets.token_hex(4)
    while db.clip(clip_id) or (cfg.clips_dir / f"{clip_id}.bin").exists():
        clip_id = secrets.token_hex(4)
    part = cfg.clips_dir / f"{clip_id}.part"
    final = cfg.clips_dir / f"{clip_id}.bin"
    hasher = hashlib.sha256()
    size = 0
    done = False
    try:
        with open(part, "wb") as f:
            checked = 0
            async for chunk in request.content.iter_chunked(CHUNK):
                size += len(chunk)
                # a client that sent no size (or a wrong one) is held to the same limits while it streams
                if size > room["max"] or size - checked >= 64 * CHUNK:
                    if size - checked >= 64 * CHUNK:
                        room = clip_room(cfg, db)
                        checked = size
                    problem = clip_too_big(cfg, room, size)
                    if problem:
                        return err(problem, 413)
                f.write(chunk)
                hasher.update(chunk)
        if expected is not None and size != expected:
            return err(f"upload incomplete: got {size} of {expected} bytes", 400)
        os.replace(part, final)
        done = True
    except OSError as e:
        return err(f"server could not save the clip: {e}", 507)
    finally:
        if not done:
            part.unlink(missing_ok=True)

    user = request[USER_KEY]["name"]
    clip = db.add_clip(clip_id, name, size, hasher.hexdigest(), user, ch)
    msg = db.add_message(ch, user, f"posted a clip: {name} ({human_size(size)})  ->  disnuts get {clip_id}",
                         kind="clip", clip_id=clip_id)
    await broadcast(app, msg)
    await xp.on_posted(app, msg, request[USER_KEY]["id"])
    return web.json_response({"clip": clip})


GB = 1024 ** 3


def clip_room(cfg: ServerConfig, db: DB) -> dict:
    """How much one more clip may use: the per-clip cap, what's left of the clip quota, the disk."""
    inf = float("inf")
    used = db.clips_total_bytes()
    free = shutil.disk_usage(cfg.clips_dir).free - cfg.keep_free_gb * GB
    quota_left = cfg.clips_total_gb * GB - used if cfg.clips_total_gb else inf
    return {"max": cfg.max_clip_gb * GB if cfg.max_clip_gb else inf,
            "quota_left": quota_left, "disk_left": free, "used": used}


def clip_too_big(cfg: ServerConfig, room: dict, size: int) -> str | None:
    """A plain message when a clip of this size doesn't fit, else None."""
    if size > room["max"]:
        return (f"That clip is {human_size(size)}. This server takes clips up to {cfg.max_clip_gb:g} GB "
                "each. Trim it, or ask the host to raise max_clip_gb.")
    if size > room["quota_left"]:
        return (f"The server's clip space is full ({human_size(room['used'])} of {cfg.clips_total_gb:g} GB used). "
                "Delete some old clips, or ask the host to raise clips_total_gb.")
    if size > room["disk_left"]:
        return (f"The server's disk is nearly full ({human_size(max(0, room['disk_left']))} left for clips). "
                "Delete some old clips, or ask the host to free up space.")
    return None


async def list_clips(request):
    try:
        limit = int(request.query.get("limit", 50))
    except ValueError:
        return err("bad limit")
    cfg = request.app[CFG_KEY]
    return web.json_response({"clips": request.app[DB_KEY].clips(limit),
                              "limits": {"max_clip_bytes": int(cfg.max_clip_gb * GB) if cfg.max_clip_gb else None,
                                         "total_bytes": int(cfg.clips_total_gb * GB) if cfg.clips_total_gb else None}})


async def download_clip(request):
    clip = request.app[DB_KEY].clip(request.match_info["id"])
    path = request.app[CFG_KEY].clips_dir / f"{request.match_info['id']}.bin"
    if not clip or not path.exists():
        return err("no clip with that id", 404)
    ascii_name = clip["filename"].encode("ascii", "replace").decode().replace('"', "_")
    ctype, how = "application/octet-stream", "attachment"
    if request.query.get("inline"):   # the web app plays videos in the chat (Range requests work)
        guess = mimetypes.guess_type(clip["filename"])[0] or ""
        if guess.split("/")[0] in ("video", "audio") or guess in ("image/png", "image/jpeg", "image/gif", "image/webp"):
            ctype, how = guess, "inline"
    return web.FileResponse(path, chunk_size=256 * 1024, headers={
        "Content-Disposition": f"{how}; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(clip['filename'])}",
        "X-Sha256": clip["sha256"],
        "Content-Type": ctype,
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "private, max-age=86400",
    })


async def ws_handler(request):
    app = request.app
    db = app[DB_KEY]
    ws = web.WebSocketResponse(heartbeat=30, max_msg_size=64 * 1024)
    await ws.prepare(request)
    user = request[USER_KEY]
    conn = Conn(ws, user["id"], user["name"])
    app[SOCKETS_KEY].add(conn)
    await broadcast_all(app, presence_msg(app))
    try:
        async for m in ws:
            if m.type != WSMsgType.TEXT:
                continue
            try:
                data = json.loads(m.data)
                kind = data.get("type")
                if kind == "join":
                    conn.channel = normalize_channel(data.get("channel"))
                    await ws.send_json({"type": "joined", "channel": conn.channel})
                elif kind == "watch":   # web app: every channel + presence + voice roster + walls
                    conn.watch_all = True
                    await ws.send_json({"type": "hello", "version": __version__,
                                        "web": app[auth.WEB_KEY].version()})
                    await ws.send_json(presence_msg(app))
                    await ws.send_json(hangout.voice_msg(app))
                elif kind == "ping":
                    await ws.send_json({"type": "pong", "t": data.get("t")})
                elif kind == "say":
                    ch = await channels.ensure_text(app, user, data.get("channel") or conn.channel)
                    msg = db.add_message(ch, conn.name, str(data.get("text", "")), reply_to=data.get("reply_to"))
                    await broadcast(app, msg)
                    await xp.on_posted(app, msg, conn.user_id)
                else:
                    await ws.send_json({"type": "error", "error": f"unknown type {kind!r}"})
            except (ValueError, AttributeError) as e:
                await ws.send_json({"type": "error", "error": str(e)})
    finally:
        app[SOCKETS_KEY].discard(conn)
        await broadcast_all(app, presence_msg(app))
    return ws


async def close_user_sockets(app: web.Application, user_id: int, why: str = "you were logged out"):
    """Close this user's chat sockets and voice connections (log out everywhere)."""
    for c in list(app[SOCKETS_KEY]):
        if c.user_id == user_id:
            app[SOCKETS_KEY].discard(c)
            try:
                await c.ws.send_json({"type": "error", "error": why, "logged_out": True})
                await c.ws.close()
            except Exception:
                pass
    await hangout.drop_user(app, user_id)


async def sweeper(app: web.Application):
    """Every few seconds: close sockets of kicked users; tell web apps when a web hotfix landed."""
    db = app[DB_KEY]
    last_web = app[auth.WEB_KEY].version()
    try:
        while True:
            await asyncio.sleep(app[SWEEP_KEY])
            try:
                v = app[auth.WEB_KEY].version()
            except Exception:
                v = last_web
            if v != last_web:
                last_web = v
                await broadcast_all(app, {"type": "version", "version": __version__, "web": v})
            try:
                await invites.sweep(app)
            except Exception:
                pass
            live = db.user_ids()
            await hangout.drop_kicked(app, live)
            for c in list(app[SOCKETS_KEY]):
                if c.user_id not in live:
                    app[SOCKETS_KEY].discard(c)
                    try:
                        await c.ws.send_json({"type": "error", "error": "you were removed from this server"})
                        await c.ws.close()
                    except Exception:
                        pass
    except asyncio.CancelledError:
        pass


async def _start_bg(app):
    app[SWEEPER_KEY] = asyncio.create_task(sweeper(app))


async def _stop_bg(app):
    app[SWEEPER_KEY].cancel()
    await hangout.close_all(app)
    for c in list(app[SOCKETS_KEY]):
        await c.ws.close()
    app[DB_KEY].close()


def create_app(cfg: ServerConfig, sweep_seconds: float = 5) -> web.Application:
    cfg.data_dir.mkdir(parents=True, exist_ok=True)
    cfg.clips_dir.mkdir(parents=True, exist_ok=True)
    for stale in cfg.clips_dir.glob("*.part"):  # leftovers from a crash
        stale.unlink(missing_ok=True)
    app = web.Application(middlewares=[auth_middleware])
    app[CFG_KEY] = cfg
    app[DB_KEY] = DB(cfg.db_path)
    app[SOCKETS_KEY] = set()
    app[SWEEP_KEY] = sweep_seconds
    app.router.add_get("/api/health", health)
    app.router.add_get("/ca.crt", ca_cert)
    app.router.add_post("/api/join", join)
    app.router.add_get("/api/me", auth.me)
    app.router.add_get("/api/online", online)
    app.router.add_get("/api/messages", get_messages)
    app.router.add_post("/api/messages", post_message)
    app.router.add_post("/api/clips", upload_clip)
    app.router.add_get("/api/clips", list_clips)
    app.router.add_get("/api/clips/{id}", download_clip)
    app.router.add_get("/ws", ws_handler)
    hangout.setup(app)
    auth.setup(app, cfg.web_dir)
    hostadmin.setup(app)
    invites.setup(app)
    avatars.setup(app)
    messages.setup(app)
    channels.setup(app)
    profiles.setup(app)
    xp.setup(app)
    appupdate.setup(app)
    app.on_startup.append(_start_bg)
    app.on_cleanup.append(_stop_bg)
    return app


# ---- running ---------------------------------------------------------------
def lower_priority():
    try:
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes
            k = ctypes.windll.kernel32
            k.GetCurrentProcess.restype = wintypes.HANDLE
            k.SetPriorityClass.argtypes = (wintypes.HANDLE, wintypes.DWORD)
            k.SetPriorityClass(k.GetCurrentProcess(), 0x00004000)  # BELOW_NORMAL_PRIORITY_CLASS
        else:
            os.nice(10)
    except Exception:
        pass


def listen_sockets(addrs: list[str], port: int) -> tuple[list, list[str]]:
    """Bound, listening sockets for each address. An address that isn't up yet (e.g. the private
    network adapter on Windows before its tunnel starts) is skipped and reported; on Linux it is
    bound anyway (IP_FREEBIND), so it starts answering as soon as the interface comes up."""
    import errno
    import ipaddress as ipa
    import socket
    socks, skipped = [], []
    for a in addrs:
        ip = ipa.ip_address(a)
        s = socket.socket(socket.AF_INET6 if ip.version == 6 else socket.AF_INET, socket.SOCK_STREAM)
        try:
            if os.name != "nt":
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                if not ip.is_loopback and not ip.is_unspecified and sys.platform.startswith("linux"):
                    s.setsockopt(socket.IPPROTO_IP if ip.version == 4 else socket.IPPROTO_IPV6,
                                 getattr(socket, "IP_FREEBIND", 15), 1)
            s.bind((a, port))
            s.listen(128)
            s.setblocking(False)
        except OSError as e:
            s.close()
            if (e.errno == errno.EADDRNOTAVAIL or getattr(e, "winerror", None) == 10049) and not ip.is_loopback:
                skipped.append(a)
                continue
            for o in socks:
                o.close()
            raise
        socks.append(s)
    return socks, skipped


def run_server(cfg: ServerConfig):
    if cfg.low_priority:
        lower_priority()
    from .config import base_url, listen_addresses, network_address
    ctx = None
    if cfg.tls:
        from . import tls
        names = tuple(cfg.tls_hosts)
        wg = network_address()          # the address friends actually use must be in the certificate
        if wg:
            names += (wg,)
        ctx = tls.ssl_context(cfg.tls_dir, names)
    addrs = listen_addresses(cfg)
    try:
        socks, skipped = listen_sockets(addrs, cfg.port)
    except (OSError, ValueError) as e:
        raise SystemExit(f"Could not open port {cfg.port} on {', '.join(addrs)}: {e}\n"
                         f"Something else may be using it, or `host` in {cfg.path} is wrong. "
                         "Change it and try again.")
    app = create_app(cfg)
    print(f"Disnuts server {__version__}")
    print(f"  settings: {cfg.path}")
    print(f"  data:     {cfg.data_dir}")
    if cfg.web_dir and any((cfg.web_dir / n).is_file() for n in auth.WebFiles.NAMES):
        print(f"  web app:  hotfix files from {cfg.web_dir}")
    for a in skipped:
        print(f"  NOT listening on {a} yet (that network isn't up): restart Disnuts once it is")
    print(f"  listening on {', '.join(a for a in addrs if a not in skipped)} port {cfg.port}"
          + (" (HTTPS, own certificate)" if ctx else " (plain HTTP)")
          + ("  (low CPU priority)" if cfg.low_priority else ""))
    print(f"  friends open: {base_url(cfg)}/")
    if ctx:
        from .tls import ca_fingerprint
        print(f"  devices trust this once: {base_url(cfg)}/ca.crt  (or `disnuts ca --out FILE`)")
        print(f"  CA fingerprint (SHA-256): {ca_fingerprint(cfg.tls_dir)}")
    print("  Make invites with `disnuts invite`. Press Ctrl+C to stop.")
    sys.stdout.flush()
    try:
        web.run_app(app, sock=socks, print=None, access_log=None, handle_signals=True, ssl_context=ctx)
    except OSError as e:
        raise SystemExit(f"Could not open port {cfg.port}: {e}\n"
                         f"Something else is using it. Change `port` in {cfg.path} and try again.")
