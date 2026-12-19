"""Which window Disnuts opens in, and the small Windows pieces around it (no GUI code here).

Windows: Disnuts' own window is WebView2 (the Edge engine that ships with Windows 10/11), driven by
pywebview (see webshell.py). It falls back to Chrome/Edge in app mode (connect.py) when:
  - the WebView2 runtime or the pywebview library is missing (automatic), or
  - the person asks for it: `disnuts --browser`, `disnuts app --browser`, `disnuts connect --browser`,
    or DISNUTS_WINDOW=browser.
Linux and anything else always uses the browser.

This module also holds what the window needs from Windows that is plain logic and easy to test:
the single-instance lock, the opt-in "Start with Windows" entry (per-user Run key, off by default),
the certificate check that trusts only the Disnuts server's own CA, the permission rule for mic,
camera and the rest, and the slot a later self-update fills (Updater).
"""
from __future__ import annotations

import base64
import hashlib
import os
import sys
import threading
from dataclasses import dataclass, field
from urllib.parse import urlsplit

WEBVIEW = "webview"
BROWSER = "browser"
MODE_ENV = "DISNUTS_WINDOW"

# Evergreen WebView2 runtime's "client" key; pv is its version ("" or 0.0.0.0 = not installed).
WEBVIEW2_CLIENT = r"Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"


# ---- which window ---------------------------------------------------------------------------------
def webview2_version(reg=None) -> str | None:
    """Installed WebView2 runtime version, or None. Checks machine-wide (both views) and per-user."""
    if reg is None:
        if os.name != "nt":
            return None
        import winreg as reg
    places = [(reg.HKEY_LOCAL_MACHINE, "SOFTWARE\\WOW6432Node\\" + WEBVIEW2_CLIENT),
              (reg.HKEY_LOCAL_MACHINE, "SOFTWARE\\" + WEBVIEW2_CLIENT),
              (reg.HKEY_CURRENT_USER, "Software\\" + WEBVIEW2_CLIENT)]
    for root, path in places:
        try:
            with reg.OpenKey(root, path) as k:
                v, _ = reg.QueryValueEx(k, "pv")
        except OSError:
            continue
        if v and str(v).strip() not in ("", "0.0.0.0"):
            return str(v).strip()
    return None


def pywebview_present() -> bool:
    """pywebview and pythonnet are importable (they are bundled into disnuts.exe)."""
    import importlib.util
    try:
        return importlib.util.find_spec("webview") is not None and importlib.util.find_spec("clr") is not None
    except (ImportError, ValueError):
        return False


def choose_window(force_browser: bool = False, os_name: str | None = None, env: dict | None = None,
                  runtime=webview2_version, library=pywebview_present) -> tuple[str, str]:
    """(WEBVIEW or BROWSER, why). Cheap: a few registry reads, nothing is started."""
    os_name = os.name if os_name is None else os_name
    env = os.environ if env is None else env
    if os_name != "nt":
        return BROWSER, "not Windows"
    if force_browser:
        return BROWSER, "asked for the browser window"
    if (env.get(MODE_ENV) or "").strip().lower() == BROWSER:
        return BROWSER, f"{MODE_ENV}=browser"
    if not runtime():
        return BROWSER, "the WebView2 runtime is not installed"
    if not library():
        return BROWSER, "this build has no WebView2 support"
    return WEBVIEW, "WebView2"


# ---- one Disnuts window per Windows session ------------------------------------------------------
def instance_name(local_dir) -> str:
    """Per session (Local\\) and per Disnuts data folder, so test runs never meet the real app."""
    key = hashlib.sha1(str(local_dir).lower().encode("utf-8")).hexdigest()[:12]
    return "Local\\Disnuts-App-" + key


class SingleInstance:
    """A named mutex says "a Disnuts window is running"; a named event asks it to come to the front.

    The first start: acquire() is True, then listen(callback) runs callback() each time a later start
    calls signal(). The listener thread sleeps in WaitForMultipleObjects: no polling, no CPU."""

    ASFW_ANY = 0xFFFFFFFF

    def __init__(self, name: str):
        self.name = name
        self._mutex = None
        self._event = None
        self._stop = None
        self._thread = None
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes as wt
            self._k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            self._k32.CreateMutexW.restype = wt.HANDLE
            self._k32.CreateEventW.restype = wt.HANDLE
            self._k32.OpenEventW.restype = wt.HANDLE
            self._ctypes = ctypes

    def acquire(self) -> bool:
        if os.name != "nt":
            return True
        h = self._k32.CreateMutexW(None, False, self.name + ".lock")
        already = self._ctypes.get_last_error() == 183   # ERROR_ALREADY_EXISTS
        if not h:
            return True                                  # can't tell: don't block the start
        if already:
            self._k32.CloseHandle(h)
            return False
        self._mutex = h
        self._event = self._k32.CreateEventW(None, False, False, self.name + ".show")   # auto-reset
        return True

    def signal(self) -> bool:
        """From a second start: ask the running window to show itself. True if it was asked."""
        if os.name != "nt":
            return False
        try:
            self._ctypes.windll.user32.AllowSetForegroundWindow(self.ASFW_ANY)
        except Exception:
            pass
        h = self._k32.OpenEventW(0x0002, False, self.name + ".show")   # EVENT_MODIFY_STATE
        if not h:
            return False
        try:
            return bool(self._k32.SetEvent(h))
        finally:
            self._k32.CloseHandle(h)

    def listen(self, callback):
        if os.name != "nt" or not self._event:
            return
        self._stop = self._k32.CreateEventW(None, True, False, None)
        handles = (self._ctypes.c_void_p * 2)(self._event, self._stop)

        def run():
            while True:
                r = self._k32.WaitForMultipleObjects(2, handles, False, 0xFFFFFFFF)
                if r != 0:
                    return
                try:
                    callback()
                except Exception:
                    pass
        self._thread = threading.Thread(target=run, name="disnuts-show", daemon=True)
        self._thread.start()

    def release(self):
        if os.name != "nt":
            return
        if self._stop:
            self._k32.SetEvent(self._stop)
            if self._thread:
                self._thread.join(2)
        for h in (self._stop, self._event, self._mutex):
            if h:
                self._k32.CloseHandle(h)
        self._stop = self._event = self._mutex = None


# ---- Start with Windows (opt-in, per user) -------------------------------------------------------
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE = "Disnuts"
TRAY_FLAG = "--tray"


def autostart_command(exe=None, frozen: bool | None = None) -> str:
    """What Windows runs at sign-in: this Disnuts, straight to the tray (no window)."""
    from .connect import exe_path
    exe = exe or exe_path()
    if frozen is None:
        main = sys.modules.get("__main__")
        frozen = getattr(main, "__compiled__", None) is not None or bool(getattr(sys, "frozen", False))
    if frozen:
        return f'"{exe}" {TRAY_FLAG}'
    return f'"{sys.executable}" "{exe}" {TRAY_FLAG}'     # running from source: python run_disnuts.py


def autostart_enabled(reg=None, key: str = RUN_KEY) -> bool:
    if reg is None:
        if os.name != "nt":
            return False
        import winreg as reg
    try:
        with reg.OpenKey(reg.HKEY_CURRENT_USER, key) as k:
            v, _ = reg.QueryValueEx(k, RUN_VALUE)
            return bool(v)
    except OSError:
        return False


def set_autostart(on: bool, reg=None, key: str = RUN_KEY, command: str | None = None) -> bool:
    """Add or remove this user's Run entry. Returns the new state."""
    if reg is None:
        if os.name != "nt":
            return False
        import winreg as reg
    if on:
        with reg.CreateKeyEx(reg.HKEY_CURRENT_USER, key, 0, reg.KEY_SET_VALUE) as k:
            reg.SetValueEx(k, RUN_VALUE, 0, reg.REG_SZ, command or autostart_command())
        return True
    try:
        with reg.OpenKey(reg.HKEY_CURRENT_USER, key, 0, reg.KEY_SET_VALUE) as k:
            reg.DeleteValue(k, RUN_VALUE)
    except OSError:
        pass
    return False


# ---- trusting the Disnuts server's own certificate authority -------------------------------------
def spki_of(cert) -> str:
    """Chrome's --ignore-certificate-errors-spki-list format, from a cryptography certificate."""
    from cryptography.hazmat.primitives import serialization as s
    der = cert.public_key().public_bytes(s.Encoding.DER, s.PublicFormat.SubjectPublicKeyInfo)
    return base64.b64encode(hashlib.sha256(der).digest()).decode()


def pin_from_pem(pem: str | bytes | None) -> str | None:
    if not pem:
        return None
    from .wg import spki_sha256_b64
    return spki_sha256_b64(pem.encode("ascii") if isinstance(pem, str) else pem)


def chain_is_pinned(leaf_pem: str, chain_pems: list[str], pin: str, now=None) -> bool:
    """True only if the server's certificate is signed by the pinned CA (or is that CA) and in date.

    Same trust as the Chrome window's --ignore-certificate-errors-spki-list, but stricter: the
    signature is checked here, not just the presence of the CA in what the server sent. Everything
    else still goes through Windows' normal checks (this runs only when those fail)."""
    import datetime as dt
    from cryptography import x509
    if not pin or not leaf_pem:
        return False
    try:
        leaf = x509.load_pem_x509_certificate(leaf_pem.encode("ascii"))
        chain = [x509.load_pem_x509_certificate(p.encode("ascii")) for p in chain_pems or [] if p]
    except Exception:
        return False
    now = now or dt.datetime.now(dt.timezone.utc)
    if not (leaf.not_valid_before_utc <= now <= leaf.not_valid_after_utc):
        return False
    if spki_of(leaf) == pin:
        return True
    for ca in chain:
        if spki_of(ca) != pin:
            continue
        try:
            leaf.verify_directly_issued_by(ca)
            return True
        except Exception:
            return False
    return False


# ---- permissions inside the window ----------------------------------------------------------------
# The page is the Disnuts server's own app: let it use what Chrome's app window would after one
# "Allow", without asking every start. Anything from another origin gets the default (ask/deny).
ALLOW_KINDS = {"Microphone", "Camera", "Notifications", "ClipboardRead", "Autoplay"}


def same_origin(a: str, b: str) -> bool:
    pa, pb = urlsplit(a), urlsplit(b)
    port = lambda p: p.port or {"https": 443, "http": 80}.get(p.scheme)
    return (pa.scheme, (pa.hostname or "").lower(), port(pa)) == (pb.scheme, (pb.hostname or "").lower(), port(pb))


def permission_allowed(kind: str, uri: str, server_url: str) -> bool | None:
    """True: allow without a prompt. None: leave it to WebView2 (its own prompt / default)."""
    if kind in ALLOW_KINDS and same_origin(uri, server_url):
        return True
    return None


# ---- what the window knows about the page, and the slot for a later self-update ---------------------
@dataclass
class ShellState:
    in_voice: bool = False
    muted: bool = False
    server_version: str | None = None
    hidden: bool = False


class Updater:
    """Where a later self-update plugs in. Today it only remembers what the server said.

    The plan it is shaped for (not built, not approved yet): the version comes from the "hello" the
    page already gets when it connects (no timers, no polling, no extra process); when it's newer
    the window and tray show "Update ready"; the download starts only when the person clicks Update
    and never during a voice call; installing is close, run the installer, reopen, through
    Shell.restart_into(command). Subclass and pass one to webshell.run_shell to switch it on."""

    def __init__(self, current: str | None = None):
        from . import __version__
        self.current = current or __version__
        self.server_version: str | None = None

    def on_server_version(self, version: str | None, state: ShellState) -> str | None:
        """Called when the page reports the server's version. Return a short label to show
        "update ready" in the tray (e.g. "Update to 1.1"), or None for nothing. Default: None."""
        self.server_version = version
        return None

    def on_click(self, shell) -> None:
        """The person clicked the update item. Never called during a voice call."""
        return None

    def attach(self, shell) -> None:
        """The window, so a background update can show "Update ready" later (shell.set_update_label)."""
        return None

    def stop(self) -> None:
        """The window is closing."""
        return None


@dataclass
class ShellResult:
    """How the window ended. `after` is a command to start once Disnuts has fully shut down
    (tunnel down, window gone): the restart-into-installer path for a later self-update."""
    quit_reason: str = "closed"
    after: list[str] | None = None


def launch_after(cmd: list[str] | None):
    """Start `cmd` detached from this process (it outlives us). No-op for None."""
    if not cmd:
        return
    import subprocess
    flags = 0
    if os.name == "nt":
        flags = 0x00000008 | 0x00000200   # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    subprocess.Popen(cmd, creationflags=flags, close_fds=True)


WINDOW_SHARE = 0.8          # the window opens at this share of the monitor's work area


def initial_bounds(work: tuple[int, int, int, int], min_size: tuple[int, int],
                   saved: tuple[int, int] | None = None, share: float = WINDOW_SHARE) -> tuple[int, int, int, int]:
    """Where the window opens (x, y, w, h), all in the same pixels as `work` (the monitor's work area:
    the screen minus the taskbar). `share` of it, never under min_size nor over the work area;
    centred, or at the saved top-left, pulled back inside the work area if it would hang off it."""
    wx, wy, ww, wh = work
    w = min(ww, max(min_size[0], round(ww * share)))
    h = min(wh, max(min_size[1], round(wh * share)))
    if saved is None:
        return wx + (ww - w) // 2, wy + (wh - h) // 2, w, h
    return min(max(saved[0], wx), wx + ww - w), min(max(saved[1], wy), wy + wh - h), w, h


@dataclass
class WindowSpec:
    """Everything the window needs to open, decided before any GUI code runs."""
    url: str
    server_url: str
    pin: str | None = None              # base64 SPKI of the server's CA; None for plain http
    title: str = "Disnuts"
    start_hidden: bool = False
    extra_args: list[str] = field(default_factory=list)
    x: int | None = None                # saved top-left (None: centred on the monitor under the mouse)
    y: int | None = None
