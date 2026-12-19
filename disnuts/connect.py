"""The friend's double-click: tunnel up, app window open, tunnel down when the window closes.

  disnuts-NAME.exe            (profile baked in by package-for.ps1), or
  disnuts.exe                 (generic; first start asks for the text invite code from
                               `disnuts invite NAME` and saves it, see invitecode.py)
    1. asks for admin once (UAC) and starts a hidden helper: `disnuts tunnel-up --parent PID`
       which creates the "Disnuts" WireGuard adapter (bundled wireguard-nt, no WireGuard install)
    2. waits until the server answers through the tunnel
    3. opens Chrome/Edge as an app window with its own profile folder
       (%LOCALAPPDATA%\\Disnuts\\browser) that trusts only the Disnuts server's certificate
       authority (--ignore-certificate-errors-spki-list), so nothing is installed and the
       person's normal browser is unchanged
    4. when that window closes this process exits; the helper sees that and removes the adapter.
The app window itself never runs as admin.

Mic permission: an app window has no address bar, so a blocked or dismissed mic prompt can't be
undone the normal way. Before each launch Disnuts clears *blocked* mic/camera decisions (and
Chrome's "dismissed too often" embargo) from its own browser profile, and while the window is
open a tiny helper on 127.0.0.1 (random port + random key, passed to the page in the #fragment)
lets the page's "Reset mic permission" button restart the window with those cleared.
"""
from __future__ import annotations

import json
import os
import secrets
import socket
import threading
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

from . import wg as wgmod


def local_dir() -> Path:
    env = os.environ.get("DISNUTS_LOCAL_DIR")   # tests / portable use
    if env:
        return Path(env)
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "Disnuts"


def exe_path() -> Path:
    """The real .exe on disk (with Nuitka onefile, sys.executable is the unpacked interpreter)."""
    main = sys.modules.get("__main__")
    compiled = getattr(main, "__compiled__", None)
    if compiled is not None:   # Nuitka
        orig = getattr(compiled, "original_argv0", None) or sys.argv[0]
        p = Path(orig)
        if not p.exists():
            import shutil
            found = shutil.which(orig) or shutil.which(orig + ".exe")
            p = Path(found) if found else p
        return p.resolve()
    if getattr(sys, "frozen", False):   # PyInstaller
        return Path(sys.executable).resolve()
    return Path(sys.argv[0]).resolve()


def load_profile(path: str | None = None) -> dict | None:
    """Profile to use: --profile file, else the one baked into this exe, else a .profile.json next
    to it, else the one saved from a pasted invite code."""
    if path:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    p = wgmod.read_embedded_profile(exe_path())
    if p:
        return p
    side = exe_path().with_suffix(".profile.json")
    if side.exists():
        return json.loads(side.read_text(encoding="utf-8"))
    from .invitecode import load_saved_profile
    return load_saved_profile()


def profile_source(path: str | None = None) -> str | None:
    """The file the helper should read the profile from (None = the one inside the exe)."""
    if path:
        return str(Path(path).resolve())
    if wgmod.read_embedded_profile(exe_path()):
        return None
    side = exe_path().with_suffix(".profile.json")
    if side.exists():
        return str(side.resolve())
    from .invitecode import saved_profile_path
    saved = saved_profile_path()
    return str(saved.resolve()) if saved.exists() else None


def reachable(url: str, timeout: float = 1.5) -> bool:
    u = urlsplit(url)
    try:
        with socket.create_connection((u.hostname, u.port or 443), timeout=timeout):
            return True
    except OSError:
        return False


def app_url(profile: dict, helper: str | None = None) -> str:
    base = profile["server_url"].rstrip("/") + "/"
    login = profile.get("login") or {}
    frag = []
    if login.get("token"):
        frag.append("k=" + login["token"])
    elif login.get("invite"):
        frag += ["i=" + login["invite"], "n=" + profile.get("name", "")]
        if profile.get("from"):
            frag.append("f=" + profile["from"])
    if helper:
        frag.append("lh=" + helper)
    return base + ("#" + "&".join(frag) if frag else "")


# ---- site permissions in the app window's own browser profile ----------------------------------------
MEDIA_SETTINGS = ("media_stream_mic", "media_stream_camera")
BLOCK = 2


def clear_blocked_media(profile_dir: Path) -> int:
    """Forget blocked mic/camera decisions and the prompt embargo in this (Disnuts-only) profile.

    Only works while that browser profile is closed (Chrome rewrites Preferences on exit).
    Returns how many entries were removed. Allowed decisions are kept."""
    pref = Path(profile_dir) / "Default" / "Preferences"
    try:
        data = json.loads(pref.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0
    ex = data.get("profile", {}).get("content_settings", {}).get("exceptions", {})
    if not isinstance(ex, dict):
        return 0
    removed = 0
    for key in MEDIA_SETTINGS:
        d = ex.get(key)
        if isinstance(d, dict):
            for site in [k for k, v in d.items() if isinstance(v, dict) and v.get("setting") == BLOCK]:
                d.pop(site)
                removed += 1
    emb = ex.get("permission_autoblocking_data")
    if isinstance(emb, dict) and emb:
        removed += len(emb)
        ex["permission_autoblocking_data"] = {}
    if removed:
        prof = data.setdefault("profile", {})
        prof["exit_type"] = "Normal"   # no "restore pages?" bubble after a forced restart
        prof["exited_cleanly"] = True
        tmp = pref.with_suffix(".disnuts-tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        os.replace(tmp, pref)
    return removed


class LocalHelper:
    """127.0.0.1-only helper the app window can reach by navigating to it (no fetch, no CORS).

    GET /reset-mic?k=KEY -> remembers the request and answers a page that closes the window;
    connect() then clears the blocked permissions and opens the window again."""

    def __init__(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        self.key = secrets.token_urlsafe(18)
        self.restart = threading.Event()
        helper = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                from urllib.parse import parse_qs, urlsplit as us
                u = us(self.path)
                ok = u.path == "/reset-mic" and secrets.compare_digest(
                    (parse_qs(u.query).get("k") or [""])[0], helper.key)
                if ok:
                    helper.restart.set()
                body = (RESTART_PAGE if ok else b"<!doctype html><title>Disnuts</title>Not found.")
                self.send_response(200 if ok else 404)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def ref(self) -> str:
        return f"{self.server.server_address[1]}.{self.key}"

    def close(self):
        self.server.shutdown()
        self.server.server_close()


RESTART_PAGE = b"""<!doctype html><meta charset="utf-8"><title>Disnuts</title>
<body style="background:#1b2430;color:#f3f0e7;font:16px Consolas,monospace;display:grid;place-items:center;height:90vh">
<div>Resetting the mic permission and reopening Disnuts...</div>
<script>setTimeout(function(){window.close()},300)</script></body>"""


def kill_profile_browser(profile_dir: Path):
    """Last resort if the window didn't close itself: end the browser that uses this profile folder."""
    if os.name != "nt":
        return
    needle = str(profile_dir).replace("'", "''")
    ps = ("Get-CimInstance Win32_Process -Filter \"Name='chrome.exe' or Name='msedge.exe'\" | "
          f"Where-Object {{ $_.CommandLine -like '*{needle}*' -and $_.CommandLine -notlike '*--type=*' }} | "
          "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }")
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                   capture_output=True, timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def run_window(browser: str, profile: dict, pdir: Path, helper: LocalHelper | None = None,
               poll: float = 0.5, close_grace: float = 8.0) -> int:
    """Open the app window and wait for it to close; reopen it when the page asked for a mic reset.
    Returns how many times it restarted."""
    restarts = 0
    while True:
        clear_blocked_media(pdir)
        proc = subprocess.Popen(browser_args(browser, app_url(profile, helper.ref if helper else None),
                                             profile["ca_spki"], pdir), creationflags=window_creationflags())
        started = time.time()
        while True:
            if helper and helper.restart.is_set():
                break
            if proc.poll() is not None and time.time() - started > 2 and not browser_running(pdir):
                break
            time.sleep(poll)
        if not (helper and helper.restart.is_set()):
            return restarts
        helper.restart.clear()
        deadline = time.time() + close_grace
        while time.time() < deadline and (proc.poll() is None or browser_running(pdir)):
            time.sleep(poll)
        if proc.poll() is None or browser_running(pdir):
            kill_profile_browser(pdir)
            try:
                proc.wait(10)
            except subprocess.TimeoutExpired:
                proc.kill()
            for _ in range(20):
                if not browser_running(pdir):
                    break
                time.sleep(0.5)
        restarts += 1
        say("Reopening Disnuts with the mic permission reset.")


def find_browser() -> str | None:
    roots = [os.environ.get(k, "") for k in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA")]
    for rel in (("Google", "Chrome", "Application", "chrome.exe"), ("Microsoft", "Edge", "Application", "msedge.exe")):
        for r in roots:
            if r and os.path.exists(os.path.join(r, *rel)):
                return os.path.join(r, *rel)
    return None


# Disnuts runs next to games, so its window asks Windows for less CPU time than the game. Chrome's own
# background throttling stays ON: never add --disable-background-timer-throttling,
# --disable-renderer-backgrounding or --disable-backgrounding-occluded-windows here. Hardware video decode
# and encode (H.264 through the graphics card) are on by default in Chrome and Edge; never add --disable-gpu
# or --disable-accelerated-video-decode/encode either (tests/test_lean.py checks all of this).
BELOW_NORMAL_PRIORITY_CLASS = 0x00004000


def window_creationflags() -> int:
    """Below-normal priority for the app window (its child processes inherit it). DISNUTS_NORMAL_PRIORITY=1 opts out."""
    if os.name != "nt" or os.environ.get("DISNUTS_NORMAL_PRIORITY") == "1":
        return 0
    return BELOW_NORMAL_PRIORITY_CLASS


def browser_args(browser: str, url: str, spki: str, profile_dir: Path) -> list[str]:
    return [browser, f"--app={url}", f"--user-data-dir={profile_dir}",
            f"--ignore-certificate-errors-spki-list={spki}",
            "--test-type",   # hides Chrome's "unsupported command-line flag" bar in this window only
            # Show real (VPN) addresses to WebRTC even before mic permission is granted: Chrome otherwise
            # hides them behind mDNS names, which don't resolve across WireGuard, so a listen-only friend
            # (mic blocked or not yet allowed) could not connect to anyone.
            "--disable-features=WebRtcHideLocalIpsWithMdns",
            "--no-first-run", "--no-default-browser-check", "--window-size=1400,900"]


def browser_running(profile_dir: Path) -> bool:
    """Chrome keeps <user-data-dir>\\lockfile open (no sharing) while that profile is running."""
    lock = profile_dir / "lockfile"
    if not lock.exists():
        return False
    try:
        with open(lock, "a"):
            return False
    except OSError:
        return True


def status_path() -> Path:
    return local_dir() / "tunnel-status.json"


def write_status(state: str, msg: str = "", addr: str | None = None):
    p = status_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"state": state, "msg": msg, "addr": addr, "pid": os.getpid(), "at": time.time()}),
                 encoding="utf-8")


def read_status() -> dict:
    try:
        return json.loads(status_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


# ---- elevated helper ---------------------------------------------------------------------------
def _mtime(path: str | None):
    try:
        return os.stat(path).st_mtime_ns if path else None
    except OSError:
        return None


def tunnel_up(parent_pid: int, profile_path: str | None = None, adapter: str = "Disnuts"):
    """Runs as admin. Brings the adapter up, then holds it until the parent process exits.

    If the profile file changes meanwhile (a first start swapping its one-time invite key for the
    person's own key), the adapter is rebuilt with the new settings: no second admin prompt."""
    from .tunnel import Tunnel, check_wg, wait_for_pid
    profile = load_profile(profile_path)
    if not profile:
        write_status("error", "No connection profile in this exe.")
        raise SystemExit(2)
    try:
        w = check_wg(profile.get("wg"))
    except ValueError as e:
        write_status("error", f"This profile can't be used ({e}).")
        raise SystemExit(2)
    t = Tunnel(adapter)
    try:
        t.up(w)
    except Exception as e:
        write_status("error", str(e))
        t.close()
        raise SystemExit(3)
    write_status("up", adapter, w["address"])
    seen = _mtime(profile_path)
    try:
        while not wait_for_pid(parent_pid, 1.0):
            now = _mtime(profile_path)
            if now == seen:
                continue
            seen = now
            try:
                w2 = check_wg((load_profile(profile_path) or {}).get("wg"))
            except (ValueError, OSError):
                continue
            if w2 == w:
                continue
            t.close()
            try:
                t.up(w2)
                w = w2
                write_status("up", adapter, w["address"])
            except Exception as e:
                write_status("error", str(e))
                t.close()
                raise SystemExit(3)
    finally:
        t.close()
        write_status("down")


# ---- the double-click --------------------------------------------------------------------------
def say(msg: str):
    try:
        print(msg, flush=True)
    except (OSError, ValueError):
        pass


def fail(msg: str) -> int:
    """Tell the person something went wrong: a message box when the console is hidden."""
    from .firstrun import console_hidden, message_box
    say(msg)
    if os.name == "nt" and console_hidden():
        message_box(msg)
    else:
        _pause()
    return 1


# ---- claiming a one-time invite (see invites.py) ---------------------------------------------------
class ClaimError(Exception):
    def __init__(self, msg: str, final: bool):
        super().__init__(msg)
        self.final = final          # True: the invite is used up / expired / unknown, forget it


def pinned_context(server_url: str, spki: str):
    """HTTPS that trusts only the Disnuts server's own certificate authority, the one the invite pins."""
    import ssl
    import urllib.request
    raw = ssl.create_default_context()
    raw.check_hostname = False
    raw.verify_mode = ssl.CERT_NONE                       # only to fetch the CA, which is checked next
    with urllib.request.urlopen(server_url.rstrip("/") + "/ca.crt", context=raw, timeout=15) as r:
        pem = r.read(64 * 1024)
    if wgmod.spki_sha256_b64(pem) != spki:
        raise ClaimError("Disnuts couldn't confirm it's talking to the right server. Ask for a new link.", False)
    ctx = ssl.create_default_context(cadata=pem.decode("ascii"))
    ctx.check_hostname = False                            # the chain must still lead to that exact CA
    return ctx


def claim_invite(profile: dict, post=None) -> dict:
    """Swap a one-time invite for the person's own profile. Raises ClaimError."""
    import urllib.error
    import urllib.request
    from .invitecode import validate
    url = profile["server_url"].rstrip("/") + "/api/invite/claim"
    body = json.dumps({"claim": profile["login"]["claim"]}).encode()
    try:
        if post:
            status, data = post(url, body)
        else:
            ctx = pinned_context(profile["server_url"], profile["ca_spki"])
            req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
            try:
                with urllib.request.urlopen(req, context=ctx, timeout=20) as r:
                    status, data = r.status, r.read(256 * 1024)
            except urllib.error.HTTPError as e:
                status, data = e.code, e.read(64 * 1024)
    except ClaimError:
        raise
    except (OSError, ValueError) as e:
        raise ClaimError(f"Disnuts couldn't reach your friend's server ({e.__class__.__name__}). Try again in a minute.",
                         False) from None
    try:
        j = json.loads(data)
    except ValueError:
        j = {}
    if status != 200:
        msg = j.get("error") if isinstance(j.get("error"), str) else "This invite doesn't work any more. Ask for a new link."
        raise ClaimError(msg[:300], status in (403, 404, 410))
    try:
        new = validate(j["profile"])
    except Exception:
        raise ClaimError("The server sent something Disnuts didn't understand. Try again later.", False) from None
    if profile.get("adapter"):
        new["adapter"] = profile["adapter"]
    return new


def _start_tunnel(profile: dict, profile_path: str | None, wait_seconds: float):
    """Bring the tunnel up: through the Disnuts service when it's installed (no prompt), else through
    the admin helper (one UAC prompt). Returns (ok, how) where how is "service" or "helper"."""
    from . import tunsvc
    src = profile_source(profile_path)
    if src and tunsvc.usable_for(src):
        r = tunsvc.request("up")
        if r.get("ok"):
            return True, "service"
        say("The Disnuts service couldn't connect (" + str(r.get("error", "")) + "); asking Windows instead.")
    from .tunnel import run_elevated
    st = status_path()
    if st.exists():
        st.unlink()
    args = ["tunnel-up", "--parent", str(os.getpid()), "--adapter", profile.get("adapter", "Disnuts")]
    if src:   # the admin helper may not see this user's folders the same way: give it the file
        args += ["--profile", src]
    say("Connecting... (click Yes on the Windows prompt)")
    try:
        run_elevated(args)
    except PermissionError:
        return False, "Disnuts needs that Windows permission once per start to connect. Open it again and click Yes."
    return True, "helper"


def _wait_up(url: str, how: str, wait_seconds: float, addr: str | None = None) -> str | None:
    """None when the server answers through the tunnel, else a message for the person."""
    deadline = time.time() + wait_seconds
    while time.time() < deadline:
        if how == "helper":
            s = read_status()
            if s.get("state") == "error":
                return "Disnuts couldn't connect: " + s.get("msg", "")
            ready = s.get("state") == "up" and (addr is None or s.get("addr") == addr)
        else:
            ready = True
        if ready and reachable(url, 1.0):
            return None
        time.sleep(0.5)
    return "Your friend's Disnuts server isn't answering. Is their PC on? Try again in a minute."


def connect(profile_path: str | None = None, no_browser: bool = False, wait_seconds: float = 90,
            force_browser: bool = False, tray: bool = False) -> int:
    profile = load_profile(profile_path)
    if not profile:
        raise SystemExit("This copy of Disnuts has no connection profile yet. Start it with no arguments "
                         "and paste the invite link you were sent (or run `disnuts use-code`).")
    from .appwindow import BROWSER, WEBVIEW, choose_window
    mode = BROWSER if no_browser else choose_window(force_browser)[0]
    inst = None
    if mode == WEBVIEW:
        inst = claim_window()
        if inst is None:
            say("Disnuts is already open: bringing its window to the front.")
            return 0
    try:
        return _connect(profile, profile_path, no_browser, wait_seconds, mode, inst, tray)
    finally:
        if inst:
            inst.release()


def claim_window():
    """The single-instance lock for the WebView2 window: a SingleInstance, or None when another
    Disnuts window already runs (it has been asked to come to the front)."""
    from .appwindow import SingleInstance, instance_name
    inst = SingleInstance(instance_name(local_dir()))
    if inst.acquire():
        return inst
    inst.signal()
    return None


def _connect(profile: dict, profile_path: str | None, no_browser: bool, wait_seconds: float,
             mode: str, inst, tray: bool) -> int:
    url = profile["server_url"]
    say(f"=== Disnuts: {profile.get('name', '')} ===")
    how = None
    if reachable(url):
        say("Already connected.")
    elif not profile.get("wg"):
        # a plain sign-up invite: no private-network key, so the server must be reachable as it is
        return fail(f"Disnuts can't reach the server at {urlsplit(url).netloc}. Is it on, and is this PC "
                    "where it can reach it (for example, the same home Wi-Fi)? Try again in a minute.")
    else:
        ok, how = _start_tunnel(profile, profile_path, wait_seconds)
        if not ok:
            return fail(how)
        problem = _wait_up(url, how, wait_seconds)
        if problem:
            return fail(problem)
        say("Connected.")
    if (profile.get("login") or {}).get("claim"):
        rc, profile = _claim_and_switch(profile, profile_path, how, wait_seconds)
        if rc:
            return rc
    if no_browser:
        say(app_url(profile).split("#")[0])
        if how:
            input("Press Enter to disconnect...")
        return 0
    from .appwindow import WEBVIEW, WindowSpec, launch_after
    if mode == WEBVIEW:
        from .webshell import ShellUnavailable, run_shell
        spec = WindowSpec(url=app_url(profile), server_url=profile["server_url"], pin=profile.get("ca_spki"), start_hidden=tray)
        say("Opening Disnuts. Close its window (or Quit from its tray icon) to disconnect.")
        result = None
        try:
            from .selfupdate import updater_for
            result = run_shell(spec, updater_for(spec.server_url, spec.pin), instance=inst)
        except ShellUnavailable as e:
            say(f"The Disnuts window couldn't start ({e}); using Chrome or Edge instead.")
        if result is not None:
            if how == "service":
                from . import tunsvc
                tunsvc.request("down")
            say("Disconnected.")
            launch_after(result.after)       # e.g. a later self-update's installer
            return 0
    browser = find_browser()
    if not browser:
        return fail("Disnuts needs Google Chrome or Microsoft Edge for its window.")
    pdir = local_dir() / "browser"
    pdir.mkdir(parents=True, exist_ok=True)
    say("Opening Disnuts. Close the Disnuts window to disconnect.")
    try:
        helper = LocalHelper()
    except OSError:
        helper = None
    try:
        run_window(browser, profile, pdir, helper)
    finally:
        if helper:
            helper.close()
        if how == "service":
            from . import tunsvc
            tunsvc.request("down")
    say("Disconnected.")
    return 0


def _claim_and_switch(profile: dict, profile_path: str | None, how: str | None, wait_seconds: float):
    """First start with a one-time invite: get this person's own key, save it, switch the tunnel to it."""
    from .invitecode import save_profile, saved_profile_path
    src = profile_source(profile_path)
    target = Path(src) if src else saved_profile_path()
    try:
        new = claim_invite(profile)
    except ClaimError as e:
        if e.final and src and target.exists():
            target.unlink()                      # used up: next start asks for a new link
        return fail(str(e)), profile
    save_profile(new, target)
    if how == "service":
        from . import tunsvc
        r = tunsvc.request("up")                 # the service re-reads the saved profile
        if not r.get("ok"):
            return fail("Disnuts couldn't switch over: " + str(r.get("error", ""))), new
    problem = _wait_up(new["server_url"], how or "service", wait_seconds, new["wg"]["address"] if how == "helper" else None)
    if problem:
        return fail(problem), new
    return 0, new


def _pause():
    try:
        if sys.stdin and sys.stdin.isatty():
            input("Press Enter to close.")
        else:
            time.sleep(8)
    except EOFError:
        pass
