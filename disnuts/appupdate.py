"""App updates, served by the host's own server: friends' apps get new versions from here, not GitHub.

The host publishes one installer (`disnuts publish-update dist\\DisnutsSetup.exe`), which lands in
<data>/app-update/ as DisnutsSetup.exe plus latest.json ({"version", "sha256", "size"}). Then:

  GET /api/app/update        (public) {"version", "sha256", "size", "url"}, or 404 when none is published
  GET /download/DisnutsSetup.exe     the installer itself

Both are public on purpose: the server only listens on the private network, the same installer is on
the public download page anyway, and an app that checks in the background has no session cookie.
Retired addresses are still refused by the server's middleware before anything here runs.

The app (selfupdate.py) fetches latest.json over HTTPS pinned to the server's own CA, downloads the
installer, checks its size and SHA-256 against it, and only then offers "Update ready". Windows asks
the person to approve the installer (UAC): the update never runs without that click.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from pathlib import Path

from aiohttp import web

SETUP_NAME = "DisnutsSetup.exe"
INFO_NAME = "latest.json"
VERSION_RE = re.compile(r"^\d+(\.\d+){1,3}$")


def update_dir(data_dir: Path) -> Path:
    return Path(data_dir) / "app-update"


def parse_version(v) -> tuple[int, ...] | None:
    """"1.0.5" -> (1, 0, 5); anything else (None, "dev", "1.0.5-beta") -> None, which never counts as newer."""
    if not isinstance(v, str) or not VERSION_RE.match(v.strip()):
        return None
    return tuple(int(p) for p in v.strip().split("."))


def is_newer(candidate, current) -> bool:
    a, b = parse_version(candidate), parse_version(current)
    if a is None or b is None:
        return False
    n = max(len(a), len(b))
    return a + (0,) * (n - len(a)) > b + (0,) * (n - len(b))


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_info(data_dir: Path) -> dict | None:
    """The published update, or None. Checked every call (a tiny file), so publishing needs no restart."""
    d = update_dir(data_dir)
    try:
        info = json.loads((d / INFO_NAME).read_text(encoding="utf-8"))
        size = (d / SETUP_NAME).stat().st_size
    except (OSError, ValueError):
        return None
    if (not isinstance(info, dict) or parse_version(info.get("version")) is None
            or not re.fullmatch(r"[0-9a-f]{64}", str(info.get("sha256", ""))) or info.get("size") != size):
        return None
    return {"version": info["version"], "sha256": info["sha256"], "size": size}


def publish(data_dir: Path, setup: Path, version: str) -> dict:
    """Copy `setup` in as the update everyone is offered. The old one stays served until the new one is
    fully in place (copy to a temp name, then rename), so an app mid-download never gets half a file
    whose hash matches nothing: it just fails that try and checks again later."""
    if parse_version(version) is None:
        raise ValueError(f"not a version number: {version!r} (expected like 1.0.5)")
    setup = Path(setup)
    if not setup.is_file():
        raise FileNotFoundError(setup)
    d = update_dir(data_dir)
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / (SETUP_NAME + ".part")
    shutil.copyfile(setup, tmp)
    info = {"version": version, "sha256": sha256_file(tmp), "size": tmp.stat().st_size}
    (d / (INFO_NAME + ".part")).write_text(json.dumps(info), encoding="utf-8")
    os.replace(tmp, d / SETUP_NAME)
    os.replace(d / (INFO_NAME + ".part"), d / INFO_NAME)
    return info


async def get_update(request):
    from .server import CFG_KEY
    info = read_info(request.app[CFG_KEY].data_dir)
    if not info:
        return web.json_response({"error": "no update published"}, status=404)
    return web.json_response({**info, "url": "/download/" + SETUP_NAME}, headers={"Cache-Control": "no-cache"})


async def get_setup(request):
    from .server import CFG_KEY
    data_dir = request.app[CFG_KEY].data_dir
    if not read_info(data_dir):
        return web.json_response({"error": "no update published"}, status=404)
    return web.FileResponse(update_dir(data_dir) / SETUP_NAME, headers={
        "Content-Type": "application/octet-stream",
        "Content-Disposition": f'attachment; filename="{SETUP_NAME}"',
        "Cache-Control": "no-cache", "X-Content-Type-Options": "nosniff"})


PUBLIC = {"/api/app/update"}


def setup(app: web.Application):
    app.router.add_get("/api/app/update", get_update)
    app.router.add_get("/download/" + SETUP_NAME, get_setup)
