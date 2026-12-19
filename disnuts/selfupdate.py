"""The app's own updates, from the host's server (see appupdate.py for the server side).

What happens, all in this file:
  * only an installed copy updates itself: disnuts.exe in Program Files\\Disnuts (what DisnutsSetup.exe
    installs). The host's own copy, dev runs and portable copies never do;
  * when the page first reports the server's version, and then every few hours, the app asks the
    server for /api/app/update over HTTPS pinned to the server's own CA (the one the invite pinned);
  * if that version is newer, it downloads the installer in the background into
    %LOCALAPPDATA%\\Disnuts\\updates, and keeps it only if its size and SHA-256 match what the server said;
  * then the tray, the window title and the page show "Update ready". Nothing installs until the
    person clicks it (never during a voice call) and says Yes to Windows' admin prompt. Then the
    installer runs quietly, Disnuts closes, and the installer opens the new Disnuts when it's done.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import sys
import threading
from pathlib import Path
from urllib.parse import urlsplit

from .appupdate import SETUP_NAME, is_newer, parse_version
from .appwindow import ShellState, Updater

log = logging.getLogger("disnuts.selfupdate")

CHECK_EVERY = 6 * 3600          # seconds between checks while Disnuts stays open
INSTALLER_ARGS = "/SILENT /SUPPRESSMSGBOXES /NORESTART /CLOSEAPPLICATIONS"


def installed_exe(program_files: str | None = None, candidates=None) -> Path | None:
    """This program's exe if it is the installed copy in Program Files\\Disnuts, else None.
    (sys.executable is the exe in a PyInstaller build; Nuitka's onefile has it in sys.argv[0].)"""
    pf = program_files if program_files is not None else os.environ.get("ProgramFiles", "")
    if not pf:
        return None
    if candidates is None:
        candidates = (sys.executable, sys.argv[0] if sys.argv else "")
    want = os.path.normcase(os.path.abspath(os.path.join(pf, "Disnuts", "disnuts.exe")))
    for c in candidates:
        if c and os.path.normcase(os.path.abspath(c)) == want:
            return Path(c)
    return None


def updates_dir() -> Path:
    from .connect import local_dir
    return local_dir() / "updates"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def url_context(server_url: str, pin: str | None):
    """The TLS context to talk to the server with, or None for plain http to this PC only.
    Raises ValueError when the server can't be verified (https without a pin, or plain http elsewhere)."""
    u = urlsplit(server_url)
    if u.scheme == "https":
        if not pin:
            raise ValueError("no pinned certificate authority for this server")
        from .connect import pinned_context
        return pinned_context(server_url, pin)
    if u.scheme == "http" and u.hostname in ("127.0.0.1", "localhost", "::1"):
        return None
    raise ValueError("won't download updates over plain http from another computer")


class ServerUpdater(Updater):
    def __init__(self, server_url: str, pin: str | None, current: str | None = None,
                 folder: Path | None = None, check_every: float = CHECK_EVERY, launcher=None):
        super().__init__(current)
        self.server_url = server_url.rstrip("/")
        self.pin = pin
        self.folder = folder
        self.check_every = check_every
        self.launcher = launcher or launch_elevated
        self.shell = None
        self.ready: Path | None = None          # the verified installer
        self.ready_version: str | None = None
        self.ready_sha: str | None = None
        self.installing = False
        self._thread: threading.Thread | None = None
        self._closing = threading.Event()
        self._lock = threading.Lock()

    # ---- hooks the window calls ---------------------------------------------------------------
    def attach(self, shell):
        self.shell = shell

    def on_server_version(self, version: str | None, state: ShellState) -> str | None:
        self.server_version = version
        with self._lock:
            if self._thread is None:
                self._thread = threading.Thread(target=self._loop, name="disnuts-update", daemon=True)
                self._thread.start()
        return self.label()

    def label(self) -> str | None:
        return f"Update to {self.ready_version}" if self.ready else None

    def on_click(self, shell) -> None:
        """Run the installer (Windows asks the person first). Called off the window thread."""
        with self._lock:
            if self.installing or not self.ready:
                return
            self.installing = True
        try:
            path = self.ready
            if not path.is_file() or sha256_file(path) != self.ready_sha:   # changed since we checked it
                log.warning("update installer changed on disk: downloading it again")
                self.ready = None
                self._publish_label()
                threading.Thread(target=self._check_quietly, daemon=True).start()
                return
            if self.launcher(str(path), INSTALLER_ARGS):
                shell.quit("update")       # the installer opens the new Disnuts when it's done
        finally:
            self.installing = False

    def stop(self):
        self._closing.set()

    # ---- background ------------------------------------------------------------------------
    def _loop(self):
        while not self._closing.is_set():
            self._check_quietly()
            self._closing.wait(self.check_every)

    def _check_quietly(self):
        try:
            self.check_once()
        except Exception as e:      # never let an update problem touch the app
            log.info("update check failed: %s", e)

    def check_once(self) -> bool:
        """Ask the server, download and verify if newer. True when an update is ready."""
        import urllib.request
        ctx = url_context(self.server_url, self.pin)
        with urllib.request.urlopen(self.server_url + "/api/app/update", context=ctx, timeout=20) as r:
            info = json.loads(r.read(16 * 1024))
        version, sha, size = info.get("version"), str(info.get("sha256", "")).lower(), info.get("size")
        if parse_version(version) is None or len(sha) != 64 or not isinstance(size, int) or size <= 0:
            raise ValueError("the server's update info doesn't look right")
        if not is_newer(version, self.current):
            return False
        if self.ready and self.ready_version == version:
            return True
        folder = self.folder or updates_dir()
        folder.mkdir(parents=True, exist_ok=True)
        dest = folder / f"DisnutsSetup-{version}.exe"
        if not (dest.is_file() and dest.stat().st_size == size and sha256_file(dest) == sha):
            part = dest.with_suffix(".part")
            h = hashlib.sha256()
            got = 0
            with urllib.request.urlopen(self.server_url + "/download/" + SETUP_NAME, context=ctx, timeout=60) as r, \
                    open(part, "wb") as f:
                while True:
                    chunk = r.read(1 << 20)
                    if not chunk:
                        break
                    got += len(chunk)
                    if got > size:
                        break
                    h.update(chunk)
                    f.write(chunk)
            if got != size or h.hexdigest() != sha:
                part.unlink(missing_ok=True)
                raise ValueError("the downloaded update didn't match: not keeping it")
            os.replace(part, dest)
        for old in folder.glob("DisnutsSetup-*"):       # earlier versions and broken leftovers
            if old != dest:
                try:
                    old.unlink()
                except OSError:
                    pass
        self.ready, self.ready_version, self.ready_sha = dest, version, sha
        self._publish_label()
        return True

    def _publish_label(self):
        if self.shell is not None:
            self.shell.set_update_label(self.label())


def launch_elevated(exe: str, params: str) -> bool:
    """Start exe as administrator (Windows shows its Yes/No prompt). False if they said No or it failed."""
    if os.name != "nt":
        return False
    import ctypes
    SW_SHOWNORMAL = 1
    rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, params, None, SW_SHOWNORMAL)
    if rc <= 32:
        log.info("installer didn't start (ShellExecute %s: cancelled or refused)", rc)
        return False
    return True


def updater_for(server_url: str, pin: str | None) -> Updater:
    """The updater the window uses: a real one only for the installed copy, else the do-nothing one."""
    if installed_exe() is None:
        return Updater()
    return ServerUpdater(server_url, pin)
