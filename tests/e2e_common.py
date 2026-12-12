"""Shared bits for the browser end-to-end scripts (tests/e2e_*.py, not part of pytest).

Every script runs its throwaway server on 127.0.0.1 only, in a temp DISNUTS_HOME that is deleted
afterwards, and drives Chromium headless (never a visible window). Screenshots go inside that
temp folder unless --shots DIR is given, so nothing is left behind by default.
"""
from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def make_home(prefix: str = "disnuts-e2e-") -> Path:
    """A temp DISNUTS_HOME with a server.toml that listens on 127.0.0.1 only."""
    from disnuts.config import DEFAULT_SERVER_TOML
    home = Path(tempfile.mkdtemp(prefix=prefix))
    lines = [('host = "127.0.0.1"' if ln.startswith("host = ") else ln) for ln in DEFAULT_SERVER_TOML.splitlines()]
    (home / "server.toml").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return home


def shots_dir(arg: str | None, home: Path) -> Path:
    d = Path(arg) if arg else home / "shots"
    d.mkdir(parents=True, exist_ok=True)
    return d


def cleanup(home: Path, srv=None):
    """Stop the server (if given) and delete the temp home."""
    if srv is not None:
        srv.terminate()
        try:
            srv.wait(5)
        except Exception:
            srv.kill()
            try:
                srv.wait(5)
            except Exception:
                pass
    import time
    for _ in range(20):            # Windows releases the server's files a moment after it exits
        shutil.rmtree(home, ignore_errors=True)
        if not home.exists():
            return
        time.sleep(0.5)
    print(f"[e2e] couldn't delete {home}", flush=True)


def launch(p, args=()):
    """Chromium in the new headless mode (the full browser, no window)."""
    import os
    channel = os.environ.get("E2E_CHANNEL", "chromium") or None    # E2E_CHANNEL= : the old headless shell
    gpu = ["--headless=new", "--use-angle=d3d11", "--ignore-gpu-blocklist", "--enable-gpu"] if os.name == "nt" else []
    browser = p.chromium.launch(headless=True, channel=channel, args=gpu + list(args))
    # The full browser asks for /favicon.ico (the server has none); answer it so the scripts'
    # "no failed requests" checks only see the app's own requests.
    make = browser.new_context

    def new_context(*a, **kw):
        ctx = make(*a, **kw)
        ctx.route("**/favicon.ico", lambda route: route.fulfill(status=204, body=""))
        return ctx

    browser.new_context = new_context
    browser.new_page = lambda *a, **kw: new_context(*a, **kw).new_page()
    return browser
