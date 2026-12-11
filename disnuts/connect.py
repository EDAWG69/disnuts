"""The friend's double-click: tunnel up, app window open, tunnel down when the window closes.

  disnuts-NAME.exe            (profile baked in by package-for.ps1)
    1. asks for admin once (UAC) and starts a hidden helper: `disnuts tunnel-up --parent PID`
       which creates the "Disnuts" WireGuard adapter (bundled wireguard-nt, no WireGuard install)
    2. waits until the server answers through the tunnel
    3. opens Chrome/Edge as an app window with its own profile folder
       (%LOCALAPPDATA%\\Disnuts\\browser) that trusts only the Disnuts server's certificate
       authority (--ignore-certificate-errors-spki-list), so nothing is installed and the
       person's normal browser is unchanged
    4. when that window closes this process exits; the helper sees that and removes the adapter.
The app window itself never runs as admin.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

from . import wg as wgmod


def local_dir() -> Path:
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
    if path:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    p = wgmod.read_embedded_profile(exe_path())
    if p:
        return p
    side = exe_path().with_suffix(".profile.json")
    if side.exists():
        return json.loads(side.read_text(encoding="utf-8"))
    return None


def reachable(url: str, timeout: float = 1.5) -> bool:
    u = urlsplit(url)
    try:
        with socket.create_connection((u.hostname, u.port or 443), timeout=timeout):
            return True
    except OSError:
        return False


def app_url(profile: dict) -> str:
    base = profile["server_url"].rstrip("/") + "/"
    login = profile.get("login") or {}
    if login.get("token"):
        return base + "#k=" + login["token"]
    if login.get("invite"):
        return base + "#i=" + login["invite"] + "&n=" + profile.get("name", "")
    return base


def find_browser() -> str | None:
    roots = [os.environ.get(k, "") for k in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA")]
    for rel in (("Google", "Chrome", "Application", "chrome.exe"), ("Microsoft", "Edge", "Application", "msedge.exe")):
        for r in roots:
            if r and os.path.exists(os.path.join(r, *rel)):
                return os.path.join(r, *rel)
    return None


def browser_args(browser: str, url: str, spki: str, profile_dir: Path) -> list[str]:
    return [browser, f"--app={url}", f"--user-data-dir={profile_dir}",
            f"--ignore-certificate-errors-spki-list={spki}",
            "--test-type",   # hides Chrome's "unsupported command-line flag" bar in this window only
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


def write_status(state: str, msg: str = ""):
    p = status_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"state": state, "msg": msg, "pid": os.getpid(), "at": time.time()}), encoding="utf-8")


def read_status() -> dict:
    try:
        return json.loads(status_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


# ---- elevated helper ---------------------------------------------------------------------------
def tunnel_up(parent_pid: int, profile_path: str | None = None, adapter: str = "Disnuts"):
    """Runs as admin. Brings the adapter up, then holds it until the parent process exits."""
    from .tunnel import Tunnel, wait_for_pid
    profile = load_profile(profile_path)
    if not profile:
        write_status("error", "No connection profile in this exe.")
        raise SystemExit(2)
    t = Tunnel(adapter)
    try:
        t.up(profile["wg"])
    except Exception as e:
        write_status("error", str(e))
        t.close()
        raise SystemExit(3)
    write_status("up", adapter)
    try:
        wait_for_pid(parent_pid)
    finally:
        t.close()
        write_status("down")


# ---- the double-click --------------------------------------------------------------------------
def say(msg: str):
    print(msg, flush=True)


def connect(profile_path: str | None = None, no_browser: bool = False, wait_seconds: float = 90) -> int:
    from .tunnel import run_elevated
    profile = load_profile(profile_path)
    if not profile:
        raise SystemExit("This copy of Disnuts has no connection profile. Ask the host for your own disnuts-NAME.exe.")
    url = profile["server_url"]
    say(f"=== Disnuts: {profile.get('name', '')} ===")
    helper = None
    if reachable(url):
        say("Already connected to the Disnuts network.")
    else:
        say("Connecting to the Disnuts network... (click Yes on the Windows prompt)")
        st = status_path()
        if st.exists():
            st.unlink()
        args = ["tunnel-up", "--parent", str(os.getpid()), "--adapter", profile.get("adapter", "Disnuts")]
        if profile_path:
            args += ["--profile", str(Path(profile_path).resolve())]
        try:
            helper = run_elevated(args)
        except PermissionError as e:
            say(str(e) + " Disnuts needs it once per start to switch on its private network.")
            _pause()
            return 1
        deadline = time.time() + wait_seconds
        while time.time() < deadline:
            s = read_status()
            if s.get("state") == "error":
                say("Couldn't start the private network: " + s.get("msg", ""))
                _pause()
                return 1
            if s.get("state") == "up" and reachable(url, 1.0):
                break
            time.sleep(0.5)
        else:
            s = read_status()
            say("The tunnel is " + ("up" if s.get("state") == "up" else "not up") +
                ", but the Disnuts server isn't answering. Is the host's PC on? Try again in a minute.")
            _pause()
            return 1
        say("Connected.")
    if no_browser:
        say(app_url(profile).split("#")[0])
        if helper:
            input("Press Enter to disconnect...")
        return 0
    browser = find_browser()
    if not browser:
        say("Chrome or Edge is needed for the Disnuts window.")
        _pause()
        return 1
    pdir = local_dir() / "browser"
    pdir.mkdir(parents=True, exist_ok=True)
    say("Opening Disnuts. Close the Disnuts window to disconnect.")
    proc = subprocess.Popen(browser_args(browser, app_url(profile), profile["ca_spki"], pdir))
    proc.wait()
    time.sleep(2)
    while browser_running(pdir):   # the first process can hand off to an already-open window
        time.sleep(2)
    say("Disconnected.")
    return 0


def _pause():
    try:
        if sys.stdin and sys.stdin.isatty():
            input("Press Enter to close.")
        else:
            time.sleep(8)
    except EOFError:
        pass
