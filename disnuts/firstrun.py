"""The generic Disnuts app's very first start, with no questions asked when possible.

  1. If the clipboard already holds an invite (the join page copies it there), use it silently.
  2. Otherwise open a small window (same app-window browser as Disnuts itself, served from
     127.0.0.1 only, behind a random key) with one box: paste the link your friend sent.
  3. No browser at all: fall back to the console prompt (invitecode.first_run).

The friend never sees technical words here: messages talk about "invites" and "links" only.
"""
from __future__ import annotations

import json
import secrets
import subprocess
import threading
import time
from pathlib import Path

from .invitecode import InviteError, decode, read_clipboard, save_profile
from .joinparse import JoinError, profile_from_text

GENERIC = ("That doesn't look like a whole Disnuts invite. Copy the full link your friend sent you and paste "
           "it here.")


def friendly(e: InviteError) -> str:
    msg = str(e)
    if isinstance(e, JoinError) or msg.startswith("This invite has expired"):
        return msg
    return GENERIC


def clipboard_profile(clipboard=None, now: float | None = None) -> dict | None:
    """A valid invite from the clipboard, or None (nothing there, something else, broken or expired)."""
    try:
        text = (clipboard or read_clipboard)() or ""
    except Exception:
        return None
    if "DN" not in text.upper() or len(text) > 20000:
        return None
    try:
        return decode(text, now)
    except InviteError:
        return None


PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; img-src data:; base-uri 'none'; form-action 'none'">
<meta name="referrer" content="no-referrer"><title>Disnuts</title>
<style>
html,body{margin:0;height:100%;background:#1b2430;color:#f3f0e7;font:15px/1.45 "Segoe UI",system-ui,sans-serif}
body{display:grid;place-items:center}
.box{width:min(440px,90vw)}
.brand{font:700 28px Consolas,monospace;letter-spacing:2px;margin-bottom:18px}.brand b{color:#e8a33d}
label{display:block;margin-bottom:8px}
textarea{width:100%;box-sizing:border-box;height:84px;background:#0f151d;color:#f3f0e7;border:1px solid #3a4656;border-radius:6px;padding:10px;font:13px Consolas,monospace;resize:none}
button{margin-top:12px;width:100%;padding:12px;border:0;border-radius:6px;background:#e8a33d;color:#1b2430;font:700 16px "Segoe UI",sans-serif;cursor:pointer}
button:disabled{opacity:.6;cursor:default}
.err{color:#ff8a7a;min-height:1.4em;margin-top:10px}
</style></head><body><div class="box">
<div class="brand">DIS<b>/</b>NUTS</div>
<label for="t">Paste the invite your friend sent you (the link, or the server address and short invite)</label>
<textarea id="t" autofocus spellcheck="false" placeholder="https://edawg69.github.io/disnuts/join#..."></textarea>
<button id="go">Continue</button>
<div class="err" id="e"></div></div>
<script>
var t=document.getElementById("t"),go=document.getElementById("go"),e=document.getElementById("e");
function send(){var v=t.value.trim();if(!v)return;go.disabled=true;e.textContent="";
fetch("use",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({text:v})})
.then(function(r){return r.json().then(function(j){if(!r.ok)throw new Error(j.error||"That didn't work.");return j;});})
.then(function(j){var esc=function(v){return String(v||"").replace(/[&<>"']/g,function(c){return "&#"+c.charCodeAt(0)+";";});};
document.querySelector(".box").innerHTML='<div class="brand">DIS<b>/</b>NUTS</div><p>Welcome'+(j.name?', '+esc(j.name):'')+
'! Starting Disnuts\\u2026</p>'+(j.note?'<p>'+esc(j.note)+'</p>':'');setTimeout(function(){window.close();},j.note?4000:600);})
.catch(function(x){e.textContent=x.message;go.disabled=false;});}
go.onclick=send;t.addEventListener("paste",function(){setTimeout(send,50);});
t.addEventListener("keydown",function(k){if(k.key==="Enter"){k.preventDefault();send();}});
</script></body></html>"""


class PasteServer:
    """127.0.0.1-only page + one POST endpoint, under an unguessable path."""

    def __init__(self, path: Path | None = None, now=None):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        self.key = secrets.token_urlsafe(18)
        self.done = threading.Event()
        self.profile = None
        me = self

        class Handler(BaseHTTPRequestHandler):
            def _send(self, code, body: bytes, ctype):
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.path == f"/{me.key}/":
                    self._send(200, PAGE.encode("utf-8"), "text/html; charset=utf-8")
                else:
                    self._send(404, b"Not found", "text/plain")

            def do_POST(self):
                port = self.server.server_address[1]
                origin = self.headers.get("Origin")
                if self.path != f"/{me.key}/use" or origin not in (None, f"http://127.0.0.1:{port}"):
                    self._send(404, b"Not found", "text/plain")
                    return
                try:
                    n = int(self.headers.get("Content-Length") or 0)
                    if not 0 < n <= 20000:
                        raise ValueError
                    text = str(json.loads(self.rfile.read(n)).get("text", ""))
                    profile = profile_from_text(text, now() if now else None)
                except InviteError as e:
                    self._send(400, json.dumps({"error": friendly(e)}).encode(), "application/json")
                    return
                except (ValueError, AttributeError):
                    self._send(400, json.dumps({"error": GENERIC}).encode(), "application/json")
                    return
                save_profile(profile, path)
                me.profile = profile
                me.done.set()
                self._send(200, json.dumps({"ok": True, "name": profile["name"], "note": profile.get("note")}).encode(),
                           "application/json")

            def log_message(self, *a):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}/{self.key}/"

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def paste_window(browser: str, pdir: Path, poll: float = 0.3) -> dict | None:
    """Show the paste box in its own app window; returns the saved profile, or None if it was closed."""
    from .connect import browser_running, kill_profile_browser
    srv = PasteServer()
    try:
        pdir.mkdir(parents=True, exist_ok=True)
        proc = subprocess.Popen([browser, f"--app={srv.url}", f"--user-data-dir={pdir}", "--no-first-run",
                                 "--no-default-browser-check", "--window-size=560,420"])
        started = time.time()
        while not srv.done.is_set():
            if proc.poll() is not None and time.time() - started > 2 and not browser_running(pdir):
                return None
            time.sleep(poll)
        deadline = time.time() + 6          # the page closes itself; make sure before the next window
        while time.time() < deadline and (proc.poll() is None or browser_running(pdir)):
            time.sleep(poll)
        if proc.poll() is None or browser_running(pdir):
            kill_profile_browser(pdir)
        return srv.profile
    finally:
        srv.close()


def run(clipboard=None) -> dict | None:
    """First start of the generic app: an invite profile (saved), or None."""
    from .connect import find_browser, local_dir
    p = clipboard_profile(clipboard)
    if p:
        save_profile(p)
        return p
    browser = find_browser()
    if browser:
        return paste_window(browser, local_dir() / "browser")
    from .invitecode import first_run
    show_console()
    return first_run(ask=lambda prompt: input(prompt))


# ---- the console window (hidden on a double-click start) ------------------------------------------
def _process_tree() -> dict[int, tuple[int, str]]:
    """{pid: (parent pid, exe name)} for every process (Windows)."""
    import ctypes
    from ctypes import wintypes

    class PE(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                    ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD),
                    ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                    ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD), ("szExeFile", ctypes.c_wchar * 260)]
    k32 = ctypes.windll.kernel32
    k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    snap = k32.CreateToolhelp32Snapshot(2, 0)
    out = {}
    if not snap or snap == wintypes.HANDLE(-1).value:
        return out
    try:
        e = PE(dwSize=ctypes.sizeof(PE))
        ok = k32.Process32FirstW(wintypes.HANDLE(snap), ctypes.byref(e))
        while ok:
            out[e.th32ProcessID] = (e.th32ParentProcessID, e.szExeFile.lower())
            ok = k32.Process32NextW(wintypes.HANDLE(snap), ctypes.byref(e))
    finally:
        k32.CloseHandle(wintypes.HANDLE(snap))
    return out


def owns_console() -> bool:
    """True when the console window exists only for this program (a double-click or a shortcut),
    False when it belongs to a terminal someone typed `disnuts` into (never hide theirs)."""
    import ctypes
    import os
    k32 = ctypes.windll.kernel32
    if not k32.GetConsoleWindow():
        return False
    arr = (ctypes.c_uint32 * 16)()
    n = k32.GetConsoleProcessList(arr, 16)
    if not 0 < n <= 16:
        return False
    attached = set(arr[:n])
    tree = _process_tree()
    me = os.getpid()
    mine = {me}
    name = tree.get(me, (0, ""))[1]
    p = tree.get(me, (0, ""))[0]
    while p in tree and tree[p][1] == name and p not in mine:   # Nuitka onefile: the unpacking parent
        mine.add(p)
        p = tree[p][0]
    return attached <= mine


_hidden = []


def hide_console() -> bool:
    import ctypes
    try:
        if not owns_console():
            return False
        hwnd = ctypes.windll.kernel32.GetConsoleWindow()
        ctypes.windll.user32.ShowWindow(hwnd, 0)     # SW_HIDE
        _hidden.append(hwnd)
        return True
    except Exception:
        return False


def show_console():
    import ctypes
    for hwnd in _hidden:
        try:
            ctypes.windll.user32.ShowWindow(hwnd, 5)  # SW_SHOW
        except Exception:
            pass
    _hidden.clear()


def console_hidden() -> bool:
    return bool(_hidden)


def message_box(text: str, title: str = "Disnuts"):
    import ctypes
    try:
        ctypes.windll.user32.MessageBoxW(None, text, title, 0x40 | 0x10000)   # info icon, foreground
    except Exception:
        print(text)
