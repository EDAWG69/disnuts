"""Disnuts client: talks to a Disnuts server over HTTP + WebSocket."""
from __future__ import annotations

import asyncio
import hashlib
import os
import re
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import aiohttp

from .config import load_client_config, normalize_server_url, save_client_config

CHUNK = 1 << 20


class ClientError(SystemExit):
    pass


def fmt_size(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return str(n)


def fmt_time(ts: float | None, with_date: bool = False) -> str:
    if not ts:
        return "-"
    d = datetime.fromtimestamp(ts)
    if with_date or d.date() != datetime.now().date():
        return d.strftime("%Y-%m-%d %H:%M")
    return d.strftime("%H:%M")


def fmt_message(m: dict) -> str:
    t = fmt_time(m["created_at"])
    if m.get("kind") == "clip":
        return f"[{t}] * {m['user']} {m['text']}"
    return f"[{t}] {m['user']}: {m['text']}"


class Progress:
    def __init__(self, total: int, label: str):
        self.total, self.label, self.done = total, label, 0
        self.start = self.last = time.monotonic()

    def add(self, n: int):
        self.done += n
        now = time.monotonic()
        if now - self.last >= 0.25 or self.done >= self.total:
            self.last = now
            self.draw()

    def draw(self):
        el = max(time.monotonic() - self.start, 1e-6)
        pct = 100.0 * self.done / self.total if self.total else 100.0
        rate = self.done / el
        sys.stderr.write(f"\r{self.label} {pct:5.1f}%  {fmt_size(self.done)} / {fmt_size(self.total)}  "
                         f"{fmt_size(rate)}/s   ")
        sys.stderr.flush()

    def finish(self):
        self.draw()
        sys.stderr.write("\n")


# ---- API session -------------------------------------------------------------
def require_login() -> dict:
    cfg = load_client_config()
    if not cfg.get("token") or not cfg.get("server"):
        raise ClientError("Not joined to a server yet. Ask the host for an invite, then run:\n"
                          "  disnuts join <server-address> <code> --name <your name>")
    return cfg


def ssl_for(ca_pem: str | None):
    """Trust the server's own CA (saved at join) for HTTPS; plain default checks otherwise."""
    if not ca_pem:
        return True
    import ssl
    ctx = ssl.create_default_context(cadata=ca_pem)
    return ctx


def _session(cfg: dict | None = None, timeout: aiohttp.ClientTimeout | None = None, ssl_ctx=None) -> aiohttp.ClientSession:
    headers = {"Authorization": f"Bearer {cfg['token']}"} if cfg else {}
    ctx = ssl_ctx if ssl_ctx is not None else ssl_for((cfg or {}).get("ca"))
    return aiohttp.ClientSession(headers=headers, connector=aiohttp.TCPConnector(ssl=ctx),
                                 timeout=timeout or aiohttp.ClientTimeout(total=30, sock_connect=10))


async def _json(resp: aiohttp.ClientResponse) -> dict:
    try:
        data = await resp.json(content_type=None)
    except Exception:
        data = {"error": (await resp.text())[:200]}
    if resp.status >= 400:
        raise ClientError(f"Server said: {data.get('error', resp.status)}")
    return data


def _unreachable(url: str, e: Exception) -> ClientError:
    return ClientError(f"Can't reach the server at {url} ({e.__class__.__name__}).\n"
                       "Is it running, and is your VPN (WireGuard) connected on both PCs?")


async def api(method: str, path: str, cfg: dict | None = None, **kw) -> dict:
    cfg = cfg or require_login()
    try:
        async with _session(cfg) as s:
            async with s.request(method, cfg["server"] + path, **kw) as r:
                return await _json(r)
    except aiohttp.ClientConnectionError as e:
        raise _unreachable(cfg["server"], e)
    except asyncio.TimeoutError as e:
        raise _unreachable(cfg["server"], e)


# ---- commands ------------------------------------------------------------------
async def fetch_ca(url: str) -> str | None:
    """Get the server's CA certificate (trust on first use; the host can compare the fingerprint)."""
    try:
        async with _session(ssl_ctx=False) as s:
            async with s.get(url + "/ca.crt") as r:
                if r.status == 200:
                    pem = await r.text()
                    return pem if "BEGIN CERTIFICATE" in pem else None
    except (aiohttp.ClientError, asyncio.TimeoutError):
        pass
    return None


def ca_fingerprint_of(pem: str) -> str:
    import base64, ssl
    der = ssl.PEM_cert_to_DER_cert(pem.split("-----END CERTIFICATE-----")[0] + "-----END CERTIFICATE-----\n")
    fp = hashlib.sha256(der).hexdigest().upper()
    return ":".join(fp[i:i + 2] for i in range(0, len(fp), 2))


async def join(server: str, code: str, name: str) -> dict:
    raw = server.strip()
    url = normalize_server_url(raw)
    ca = None
    if "://" not in raw or raw.startswith("https://"):
        # Disnuts servers speak HTTPS with their own certificate by default: try that first.
        https = "https://" + url.split("://", 1)[1]
        ca = await fetch_ca(https)
        if ca:
            url = https
            print(f"Server certificate authority fingerprint: {ca_fingerprint_of(ca)}")
            print("(the host sees the same one in `disnuts ca`; if it differs, stop and ask them)")
    try:
        async with _session(ssl_ctx=ssl_for(ca)) as s:
            async with s.post(url + "/api/join", json={"code": code, "name": name}) as r:
                data = await _json(r)
    except (aiohttp.ClientConnectionError, asyncio.TimeoutError) as e:
        raise _unreachable(url, e)
    old = load_client_config()
    save_client_config({"server": url, "name": data["name"], "token": data["token"], **({"ca": ca} if ca else {})})
    if old.get("server") and old.get("server") != url:
        print(f"(replaced your old login for {old['server']})")
    return {"server": url, "name": data["name"]}


async def say(channel: str, text: str):
    return await api("POST", "/api/messages", json={"channel": channel, "text": text})


async def channels():
    return (await api("GET", "/api/channels"))["channels"]


async def channel_state() -> dict:
    return await api("GET", "/api/channels")


async def _channel_id(name: str) -> int:
    key = name.strip().lstrip("#").lower()
    for c in (await channel_state())["channels"]:
        if c["name"] == key:
            return c["id"]
    raise ClientError(f"There's no channel called {key}. See them with: disnuts channel list")


async def _category_id(name: str) -> int:
    st = await channel_state()
    hits = [c for c in st["categories"] if c["name"].lower() == name.strip().lower() or str(c["id"]) == name.strip()]
    if not hits:
        raise ClientError(f"There's no category called {name}. See them with: disnuts channel list")
    return hits[0]["id"]


async def create_channel(name: str, kind: str = "text", category: str | None = None, topic: str = "") -> dict:
    body = {"name": name, "kind": kind, "topic": topic}
    if category:
        body["category_id"] = await _category_id(category)
    return (await api("POST", "/api/channels", json=body))["channel"]


async def update_channel(channel: str, **changes) -> dict:
    cid = await _channel_id(channel)
    if changes.get("category_id") is not None and not isinstance(changes["category_id"], int):
        changes["category_id"] = await _category_id(changes["category_id"]) if changes["category_id"] else None
    return (await api("PATCH", f"/api/channels/{cid}", json=changes))["channel"]


async def delete_channel(name: str) -> dict:
    return await api("DELETE", f"/api/channels/{await _channel_id(name)}")


async def create_category(name: str) -> dict:
    return (await api("POST", "/api/categories", json={"name": name}))["category"]


async def update_category(category: str, **changes) -> dict:
    return (await api("PATCH", f"/api/categories/{await _category_id(category)}", json=changes))["category"]


async def delete_category(name: str) -> dict:
    return await api("DELETE", f"/api/categories/{await _category_id(name)}")


async def rename_server(name: str) -> dict:
    return (await api("PUT", "/api/server", json={"name": name}))["server"]


async def server_icon(path: str | None) -> dict:
    if path is None:
        return (await api("DELETE", "/api/server/icon"))["server"]
    data = Path(path).read_bytes()
    return (await api("PUT", "/api/server/icon", data=data))["server"]


async def history(channel: str, limit: int = 50):
    return (await api("GET", "/api/messages", params={"channel": channel, "limit": str(limit)}))["messages"]


async def clips(limit: int = 50):
    return (await api("GET", "/api/clips", params={"limit": str(limit)}))["clips"]


async def send_file(path: str | Path, channel: str) -> dict:
    cfg = require_login()
    path = Path(path).expanduser()
    if not path.is_file():
        raise ClientError(f"No such file: {path}")
    size = path.stat().st_size
    hasher = hashlib.sha256()
    prog = Progress(size, f"Uploading {path.name}")

    async def body():
        with open(path, "rb") as f:
            while chunk := f.read(CHUNK):
                hasher.update(chunk)
                prog.add(len(chunk))
                yield chunk

    timeout = aiohttp.ClientTimeout(total=None, sock_connect=15, sock_read=600)
    try:
        async with _session(cfg, timeout) as s:
            async with s.post(cfg["server"] + "/api/clips",
                              params={"name": path.name, "channel": channel},
                              headers={"X-File-Size": str(size)}, data=body()) as r:
                data = await _json(r)
    except (aiohttp.ClientConnectionError, asyncio.TimeoutError) as e:
        sys.stderr.write("\n")
        raise _unreachable(cfg["server"], e)
    prog.finish()
    clip = data["clip"]
    if clip["sha256"] != hasher.hexdigest() or clip["size"] != size:
        raise ClientError("Upload finished but the server's copy doesn't match (hash mismatch). Try again.")
    return clip


def _unique_path(p: Path) -> Path:
    if not p.exists():
        return p
    i = 1
    while True:
        cand = p.with_name(f"{p.stem} ({i}){p.suffix}")
        if not cand.exists():
            return cand
        i += 1


async def get_clip(clip_id: str, out: str | None = None) -> Path:
    cfg = require_login()
    timeout = aiohttp.ClientTimeout(total=None, sock_connect=15, sock_read=600)
    try:
        async with _session(cfg, timeout) as s:
            async with s.get(f"{cfg['server']}/api/clips/{clip_id}") as r:
                if r.status >= 400:
                    await _json(r)
                cd = r.content_disposition
                raw = (cd.filename if cd and cd.filename else None) or f"{clip_id}.bin"
                name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", os.path.basename(raw.replace("\\", "/"))) or f"{clip_id}.bin"
                if out:
                    dest = Path(out).expanduser()
                    if dest.is_dir():
                        dest = _unique_path(dest / name)
                else:
                    dest = _unique_path(Path.cwd() / name)
                total = int(r.headers.get("Content-Length", 0))
                expected = r.headers.get("X-Sha256", "")
                part = dest.with_name(dest.name + ".part")
                hasher = hashlib.sha256()
                prog = Progress(total, f"Downloading {dest.name}")
                try:
                    with open(part, "wb") as f:
                        async for chunk in r.content.iter_chunked(CHUNK):
                            f.write(chunk)
                            hasher.update(chunk)
                            prog.add(len(chunk))
                    prog.finish()
                    if expected and hasher.hexdigest() != expected:
                        raise ClientError("Download finished but the file is damaged (hash mismatch). Try again.")
                    os.replace(part, dest)
                finally:
                    if part.exists():
                        part.unlink()
    except (aiohttp.ClientConnectionError, asyncio.TimeoutError) as e:
        raise _unreachable(cfg["server"], e)
    return dest


# ---- interactive chat -----------------------------------------------------------
class Term:
    """Prints incoming lines without trampling what the user is typing.

    On a Windows console we read keys one by one (msvcrt) so we can redraw the
    half-typed line. Anywhere else (Linux, pipes) we fall back to plain lines.
    """

    def __init__(self, prompt: str):
        self.prompt = prompt
        self.buf: list[str] = []
        self.lock = threading.Lock()
        self.keys = os.name == "nt" and sys.stdin.isatty()

    def _clear(self):
        sys.stdout.write("\r" + " " * (len(self.prompt) + len(self.buf) + 1) + "\r")

    def show(self, text: str):
        with self.lock:
            if self.keys:
                self._clear()
                sys.stdout.write(text + "\n" + self.prompt + "".join(self.buf))
            else:
                sys.stdout.write(text + "\n")
            sys.stdout.flush()

    def set_prompt(self, prompt: str):
        with self.lock:
            if self.keys:
                self._clear()
            self.prompt = prompt
            if self.keys:
                sys.stdout.write(self.prompt + "".join(self.buf))
                sys.stdout.flush()

    def reader(self, deliver):
        """Runs in a thread. Calls deliver(line) per line, deliver(None) on quit."""
        if not self.keys:
            for line in sys.stdin:
                deliver(line.rstrip("\r\n"))
            deliver(None)
            return
        import msvcrt
        with self.lock:
            sys.stdout.write(self.prompt)
            sys.stdout.flush()
        while True:
            ch = msvcrt.getwch()
            with self.lock:
                if ch in ("\r", "\n"):
                    line = "".join(self.buf)
                    self._clear()
                    self.buf.clear()
                    sys.stdout.write(self.prompt)
                    sys.stdout.flush()
                    deliver(line)
                    continue
                if ch in ("\x03", "\x04", "\x1a"):  # Ctrl+C / Ctrl+D / Ctrl+Z
                    sys.stdout.write("\n")
                    deliver(None)
                    return
                if ch in ("\x00", "\xe0"):  # arrow/function keys: ignore
                    msvcrt.getwch()
                    continue
                if ch == "\x08":
                    if self.buf:
                        self.buf.pop()
                        sys.stdout.write("\b \b")
                elif ch == "\x1b":  # Esc clears the line
                    self._clear()
                    self.buf.clear()
                    sys.stdout.write(self.prompt)
                elif ch.isprintable():
                    self.buf.append(ch)
                    sys.stdout.write(ch)
                sys.stdout.flush()


CHAT_HELP = ("Commands: /join <channel>  /channels  /who  /clips  /help  /quit\n"
             "Send clips from another window with: disnuts send <file> [channel]")


async def chat(channel: str, limit: int = 50):
    cfg = require_login()
    server = cfg["server"]
    state = {"channel": channel, "last_id": 0, "ws": None}
    term = Term(f"#{channel}> ")

    msgs = await history(channel, limit)
    print(f"Disnuts - #{channel} on {server} as {cfg['name']}.  /help for commands, /quit to leave.")
    for m in msgs:
        print(fmt_message(m))
        state["last_id"] = m["id"]
    sys.stdout.flush()

    loop = asyncio.get_running_loop()
    lines: asyncio.Queue = asyncio.Queue()
    threading.Thread(target=term.reader, args=(lambda l: loop.call_soon_threadsafe(lines.put_nowait, l),),
                     daemon=True).start()

    async def receiver():
        ws_url = server.replace("http://", "ws://", 1).replace("https://", "wss://", 1) + "/ws"
        delay = 1
        first = True
        async with _session(cfg, aiohttp.ClientTimeout(total=None, sock_connect=10)) as s:
            while True:
                try:
                    async with s.ws_connect(ws_url, heartbeat=30) as ws:
                        state["ws"] = ws
                        await ws.send_json({"type": "join", "channel": state["channel"]})
                        if not first:
                            term.show("[reconnected]")
                            missed = await api("GET", "/api/messages", cfg, params={
                                "channel": state["channel"], "after": str(state["last_id"]), "limit": "500"})
                            for m in missed["messages"]:
                                state["last_id"] = m["id"]
                                term.show(fmt_message(m))
                        first, delay = False, 1
                        async for msg in ws:
                            if msg.type != aiohttp.WSMsgType.TEXT:
                                continue
                            data = msg.json()
                            if data["type"] == "message":
                                m = data["message"]
                                if m["channel"] == state["channel"] and m["id"] > state["last_id"]:
                                    state["last_id"] = m["id"]
                                    term.show(fmt_message(m))
                            elif data["type"] == "error":
                                term.show(f"[server] {data['error']}")
                except aiohttp.WSServerHandshakeError as e:
                    if e.status == 401:
                        term.show("[server] you are not allowed in (kicked?). Ask the host for a new invite.")
                        await lines.put(None)
                        return
                except (aiohttp.ClientError, asyncio.TimeoutError, ClientError):
                    pass
                state["ws"] = None
                if not first:
                    term.show(f"[disconnected, retrying in {delay}s]")
                await asyncio.sleep(delay)
                delay = min(delay * 2, 30)

    recv = asyncio.create_task(receiver())
    try:
        while True:
            line = await lines.get()
            if line is None:
                break
            line = line.strip()
            if not line:
                continue
            if line.startswith("/"):
                cmd, _, arg = line[1:].partition(" ")
                cmd, arg = cmd.lower(), arg.strip()
                try:
                    if cmd in ("quit", "exit", "q"):
                        break
                    elif cmd == "help":
                        term.show(CHAT_HELP)
                    elif cmd == "who":
                        term.show("online: " + (", ".join((await api("GET", "/api/online", cfg))["online"]) or "nobody"))
                    elif cmd == "channels":
                        term.show("channels: " + "  ".join(f"#{c['channel']}" for c in await channels()))
                    elif cmd == "clips":
                        for c in (await clips(10))[::-1]:
                            term.show(f"  {c['id']}  {fmt_size(c['size']):>9}  {c['filename']}  ({c['uploader']})")
                    elif cmd == "join" and arg:
                        new = arg.lstrip("#").lower()
                        msgs = await history(new, limit)
                        state["channel"], state["last_id"] = new, 0
                        term.set_prompt(f"#{new}> ")
                        term.show(f"--- #{new} ---")
                        for m in msgs:
                            state["last_id"] = m["id"]
                            term.show(fmt_message(m))
                        if state["ws"] is not None:
                            await state["ws"].send_json({"type": "join", "channel": new})
                    else:
                        term.show(CHAT_HELP)
                except ClientError as e:
                    term.show(f"[error] {e}")
                continue
            ws = state["ws"]
            if ws is None or ws.closed:
                term.show("[not connected right now; message not sent]")
                continue
            await ws.send_json({"type": "say", "channel": state["channel"], "text": line})
    finally:
        recv.cancel()
        try:
            await recv
        except (asyncio.CancelledError, Exception):
            pass
