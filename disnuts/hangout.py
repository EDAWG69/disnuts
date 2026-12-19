"""Hangout: voice + screen share in the browser (WebRTC mesh, up to 12 people, 4 watching each stream).

The server only does three things here:
  * serves the page at /hangout (one self-contained HTML file, no CDN),
  * swaps a short-lived one-time code (made by `disnuts hangout` with the user's
    token) for a browser session, so nobody pastes tokens,
  * relays WebRTC signaling (offers, answers, ICE candidates) between the people
    in the call over /hangout/ws.
Audio and video go straight between browsers over your VPN; they never touch the
server. Nothing said or shown is logged or recorded, and signaling isn't logged either.
"""
from __future__ import annotations

import json
import secrets
import time
from pathlib import Path

from aiohttp import WSMsgType, web

from .db import MAX_VOICE  # most people in one voice channel (mesh); each channel can set fewer

CODE_SECONDS = 120          # one-time link lifetime (disnuts hangout)
HOST_CODE_SECONDS = 30 * 60  # links the host makes for a friend (disnuts hangout --for NAME)
SESSION_SECONDS = 12 * 3600  # browser session lifetime
MAX_SHARE_VIEWERS = 4  # people watching one screen share (the sharer encodes one copy per viewer)


def voice_full_msg(room: str | None = None, limit: int = MAX_VOICE) -> str:
    where = room or "Voice"
    return f"{where} is full ({limit}/{limit}). Try again when someone leaves."


class HangoutState:
    def __init__(self):
        self.sessions: dict[str, tuple[int, str, float]] = {}  # session -> (user_id, name, expires)
        self.peers: dict[str, "Peer"] = {}                  # peer id -> Peer

    def _prune(self):
        now = time.time()
        for k in [k for k, v in self.sessions.items() if v[-1] < now]:
            self.sessions.pop(k, None)

    def new_session(self, user_id: int, name: str) -> str:
        s = secrets.token_urlsafe(32)
        self.sessions[s] = (user_id, name, time.time() + SESSION_SECONDS)
        return s

    def session(self, s: str | None):
        self._prune()
        return self.sessions.get(s or "")


class Peer:
    __slots__ = ("id", "ws", "user_id", "name", "mic", "deaf", "muted", "sharing", "screen_stream", "room", "viewers")

    def __init__(self, ws, user_id, name, room="squad"):
        self.id = secrets.token_hex(6)
        self.ws, self.user_id, self.name, self.room = ws, user_id, name, room
        self.mic, self.sharing, self.screen_stream = True, False, None
        self.deaf = False   # deafened (pages before 1.0.4 never say: False)
        self.muted = None   # muted on purpose, vs mic off because there's no mic (None: the page didn't say)
        self.viewers = 0   # how many people watch this peer's share (the sharer counts and reports it)

    def info(self):
        return {"id": self.id, "name": self.name, "mic": self.mic, "deaf": self.deaf, "muted": self.muted, "sharing": self.sharing,
                "screen_stream": self.screen_stream, "viewers": self.viewers}


HANGOUT_KEY = web.AppKey("hangout", HangoutState)


def page_html() -> bytes:
    return (Path(__file__).parent / "hangout.html").read_bytes()


# ---- handlers ---------------------------------------------------------------------
async def page(request):
    return web.Response(body=page_html(), content_type="text/html", charset="utf-8", headers={
        "Cache-Control": "no-store",
        "Referrer-Policy": "no-referrer",
        "Content-Security-Policy": (
            "default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
            "connect-src 'self' ws: wss:; img-src 'self' data:; media-src 'self' blob: mediastream:"),
    })


async def make_code(request):
    """POST /api/hangout/code (Bearer token) -> one-time code for the browser."""
    from .server import CFG_KEY, DB_KEY, USER_KEY
    user = request[USER_KEY]
    code = request.app[DB_KEY].create_hangout_code(user["id"], CODE_SECONDS)
    cfg = request.app[CFG_KEY]
    https = cfg.public_url if cfg.public_url.startswith("https://") else None
    return web.json_response({"code": code, "expires_in": CODE_SECONDS, "https_url": https})


async def make_session(request):
    """POST /hangout/session {code} -> {session, name}. The code works once."""
    from .server import DB_KEY
    try:
        body = await request.json()
        code = str(body.get("code", ""))
    except Exception:
        return web.json_response({"error": "expected JSON {code}"}, status=400)
    st = request.app[HANGOUT_KEY]
    user = request.app[DB_KEY].redeem_hangout_code(code)
    if not user:
        return web.json_response({"error": "this hangout link is used up or expired: run `disnuts hangout` again, or ask the host for a new link"},
                                 status=403)
    return web.json_response({"session": st.new_session(user["id"], user["name"]), "name": user["name"]})


def voice_msg(app) -> dict:
    """Who is in which voice channel (for the web app's channel list): names, room and mic/deafen/share flags only."""
    return {"type": "voice", "max": MAX_VOICE,
            "peers": [{"name": p.name, "mic": p.mic, "deaf": p.deaf, "muted": p.muted, "sharing": p.sharing, "room": p.room}
                      for p in app[HANGOUT_KEY].peers.values()]}


def pick_room(db, wanted: str | None) -> str | None:
    """The voice channel to join: the one asked for, else the default (squad), else the first one."""
    from .db import DEFAULT_VOICE, normalize_channel
    rooms = db.voice_channels()
    if wanted:
        try:
            w = normalize_channel(wanted)
        except ValueError:
            return None
        return w if w in rooms else None
    return DEFAULT_VOICE if DEFAULT_VOICE in rooms else (rooms[0] if rooms else None)


async def _voice_changed(app):
    from .server import broadcast_all
    await broadcast_all(app, voice_msg(app))


async def _send(peer: Peer, msg: dict):
    if peer.ws.closed:
        return
    try:
        await peer.ws.send_str(json.dumps(msg))
    except Exception:
        pass


async def _broadcast(st: HangoutState, msg: dict, skip: str | None = None, room: str | None = None):
    for p in list(st.peers.values()):
        if p.id != skip and (room is None or p.room == room):
            await _send(p, msg)


async def ws_handler(request):
    from .server import DB_KEY
    st = request.app[HANGOUT_KEY]
    sess = st.session(request.query.get("s"))
    if not sess or sess[0] not in request.app[DB_KEY].user_ids():
        return web.json_response({"error": "not logged in: run `disnuts hangout` again, or ask the host for a new link"}, status=401)
    room = pick_room(request.app[DB_KEY], request.query.get("room"))
    ws = web.WebSocketResponse(heartbeat=20, max_msg_size=256 * 1024)
    await ws.prepare(request)
    if room is None:
        await ws.send_json({"type": "error", "error": "that voice channel is gone"})
        await ws.close()
        return ws
    db = request.app[DB_KEY]
    limit = db.voice_limit(db.channel(room))
    if sum(1 for p in st.peers.values() if p.room == room) >= limit:
        await ws.send_json({"type": "error", "error": voice_full_msg(room, limit)})
        await ws.close()
        return ws
    peer = Peer(ws, sess[0], sess[1], room)
    others = [p.info() for p in st.peers.values() if p.room == room]
    st.peers[peer.id] = peer
    await _send(peer, {"type": "welcome", "id": peer.id, "name": peer.name, "peers": others, "room": room,
                       "voice_max": MAX_VOICE, "share_max": MAX_SHARE_VIEWERS})
    await _broadcast(st, {"type": "peer-joined", "peer": peer.info()}, skip=peer.id, room=room)
    await _voice_changed(request.app)
    try:
        async for m in ws:
            if m.type != WSMsgType.TEXT:
                continue
            try:
                data = json.loads(m.data)
                kind = data.get("type")
            except (ValueError, AttributeError):
                continue
            if kind == "signal":
                target = st.peers.get(str(data.get("to", "")))
                if target and target.room == peer.room and isinstance(data.get("data"), dict):
                    await _send(target, {"type": "signal", "from": peer.id, "data": data["data"]})
            elif kind == "state":
                peer.mic = bool(data.get("mic", peer.mic))
                peer.deaf = bool(data.get("deaf", peer.deaf))
                if "muted" in data:
                    peer.muted = bool(data["muted"])
                peer.sharing = bool(data.get("sharing", peer.sharing))
                ss = data.get("screen_stream")
                peer.screen_stream = str(ss)[:100] if ss and peer.sharing else None
                try:
                    peer.viewers = max(0, min(MAX_VOICE, int(data.get("viewers", 0)))) if peer.sharing else 0
                except (TypeError, ValueError):
                    peer.viewers = 0
                await _broadcast(st, {"type": "state", "peer": peer.info()}, skip=peer.id, room=peer.room)
                await _voice_changed(request.app)
            elif kind == "ping":
                await _send(peer, {"type": "pong"})
    finally:
        st.peers.pop(peer.id, None)
        await _broadcast(st, {"type": "peer-left", "id": peer.id}, room=peer.room)
        await _voice_changed(request.app)
    return ws


async def drop_kicked(app, live_ids: set[int]):
    """Called by the server sweeper: close hangout sockets of removed users."""
    st = app[HANGOUT_KEY]
    for k in [k for k, v in st.sessions.items() if v[0] not in live_ids]:
        st.sessions.pop(k, None)
    for p in list(st.peers.values()):
        if p.user_id not in live_ids:
            st.peers.pop(p.id, None)
            try:
                await p.ws.close()
            except Exception:
                pass


async def drop_user(app, user_id: int):
    """Log out everywhere: forget this user's voice sessions and close their voice connections."""
    st = app[HANGOUT_KEY]
    for k in [k for k, v in st.sessions.items() if v[0] == user_id]:
        st.sessions.pop(k, None)
    for p in list(st.peers.values()):
        if p.user_id == user_id:
            try:
                await p.ws.close()
            except Exception:
                pass


async def rename_room(app, old: str, new: str):
    for p in app[HANGOUT_KEY].peers.values():
        if p.room == old:
            p.room = new
    await _voice_changed(app)


async def close_room(app, room: str):
    """A voice channel was deleted: everyone in it is hung up."""
    for p in list(app[HANGOUT_KEY].peers.values()):
        if p.room == room:
            await _send(p, {"type": "error", "error": "this voice channel was deleted"})
            try:
                await p.ws.close()
            except Exception:
                pass


async def close_all(app):
    for p in list(app[HANGOUT_KEY].peers.values()):
        try:
            await p.ws.close()
        except Exception:
            pass


def setup(app: web.Application):
    app[HANGOUT_KEY] = HangoutState()
    app.router.add_get("/hangout", page)
    app.router.add_post("/hangout/session", make_session)
    app.router.add_get("/hangout/ws", ws_handler)
    app.router.add_post("/api/hangout/code", make_code)
