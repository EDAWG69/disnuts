"""App updates from the host's server: publishing, the public routes, and the app's background
download that keeps an installer only when it matches what the server said."""
import asyncio
import hashlib
import json

import pytest

from disnuts import appupdate, selfupdate
from disnuts.config import ServerConfig
from disnuts.server import create_app

SETUP = b"MZ fake installer " * 5000


def test_versions():
    assert appupdate.is_newer("1.0.5", "1.0.4") and appupdate.is_newer("1.1", "1.0.9") and appupdate.is_newer("2.0.0", "1.9")
    assert not appupdate.is_newer("1.0.4", "1.0.4") and not appupdate.is_newer("1.0", "1.0.0")
    assert not appupdate.is_newer("1.0.3", "1.0.4")
    for bad in (None, "", "dev", "1.0.5-beta", "1", "1.0.x"):
        assert not appupdate.is_newer(bad, "1.0.0") and not appupdate.is_newer("9.9.9", bad)


def test_publish_checks_and_replaces(tmp_path):
    data = tmp_path / "data"
    f = tmp_path / "DisnutsSetup.exe"
    f.write_bytes(SETUP)
    with pytest.raises(ValueError):
        appupdate.publish(data, f, "latest")
    with pytest.raises(FileNotFoundError):
        appupdate.publish(data, tmp_path / "nope.exe", "1.0.5")
    assert appupdate.read_info(data) is None
    info = appupdate.publish(data, f, "1.0.5")
    assert info == {"version": "1.0.5", "sha256": hashlib.sha256(SETUP).hexdigest(), "size": len(SETUP)}
    assert appupdate.read_info(data) == info
    (appupdate.update_dir(data) / appupdate.SETUP_NAME).write_bytes(b"short")   # file and info disagree
    assert appupdate.read_info(data) is None


@pytest.fixture
def cfg(tmp_path):
    return ServerConfig(data_dir=tmp_path / "data", low_priority=False)


async def test_routes_are_public_and_404_without_update(aiohttp_client, cfg, tmp_path):
    c = await aiohttp_client(create_app(cfg))
    assert (await c.get("/api/app/update")).status == 404
    assert (await c.get("/download/DisnutsSetup.exe")).status == 404
    f = tmp_path / "s.exe"
    f.write_bytes(SETUP)
    appupdate.publish(cfg.data_dir, f, "1.0.5")
    r = await c.get("/api/app/update")              # no login needed
    assert r.status == 200
    j = await r.json()
    assert j["version"] == "1.0.5" and j["url"] == "/download/DisnutsSetup.exe" and j["size"] == len(SETUP)
    r = await c.get(j["url"])
    assert r.status == 200 and await r.read() == SETUP
    assert "attachment" in r.headers["Content-Disposition"]
    assert (await c.get("/api/me")).status == 401   # the rest of the API still needs a login


class FakeShell:
    def __init__(self):
        self.labels, self.quits = [], []

    def set_update_label(self, label):
        self.labels.append(label)

    def quit(self, reason="quit", after=None):
        self.quits.append(reason)


@pytest.fixture
async def served(aiohttp_server, cfg, tmp_path):
    f = tmp_path / "s.exe"
    f.write_bytes(SETUP)
    appupdate.publish(cfg.data_dir, f, "1.0.5")
    srv = await aiohttp_server(create_app(cfg), host="127.0.0.1")
    return f"http://127.0.0.1:{srv.port}"


async def test_downloads_verifies_and_installs_on_click(served, tmp_path):
    launched = []
    up = selfupdate.ServerUpdater(served, None, current="1.0.3", folder=tmp_path / "upd",
                                  launcher=lambda exe, args: launched.append((exe, args)) or True)
    sh = FakeShell()
    up.attach(sh)
    assert up.label() is None
    assert await asyncio.to_thread(up.check_once)
    dest = tmp_path / "upd" / "DisnutsSetup-1.0.5.exe"
    assert dest.read_bytes() == SETUP and up.label() == "Update to 1.0.5" and sh.labels == ["Update to 1.0.5"]
    assert not list((tmp_path / "upd").glob("*.part"))
    await asyncio.to_thread(up.on_click, sh)
    assert launched == [(str(dest), selfupdate.INSTALLER_ARGS)] and sh.quits == ["update"]


async def test_said_no_to_windows_keeps_disnuts_open(served, tmp_path):
    up = selfupdate.ServerUpdater(served, None, current="1.0.3", folder=tmp_path / "upd", launcher=lambda e, a: False)
    sh = FakeShell()
    up.attach(sh)
    assert await asyncio.to_thread(up.check_once)
    await asyncio.to_thread(up.on_click, sh)
    assert sh.quits == [] and up.label() == "Update to 1.0.5"     # still offered


async def test_tampered_installer_never_runs(served, tmp_path):
    launched = []
    up = selfupdate.ServerUpdater(served, None, current="1.0.3", folder=tmp_path / "upd",
                                  launcher=lambda e, a: launched.append(e) or True)
    sh = FakeShell()
    up.attach(sh)
    assert await asyncio.to_thread(up.check_once)
    up.ready.write_bytes(b"MZ something else")
    await asyncio.to_thread(up.on_click, sh)
    assert launched == [] and sh.quits == [] and up.label() is None


async def test_not_newer_does_nothing(served, tmp_path):
    up = selfupdate.ServerUpdater(served, None, current="1.0.5", folder=tmp_path / "upd")
    assert not await asyncio.to_thread(up.check_once)
    assert up.label() is None and not (tmp_path / "upd").exists()


async def test_mismatched_download_is_thrown_away(served, cfg, tmp_path):
    d = appupdate.update_dir(cfg.data_dir)
    info = json.loads((d / "latest.json").read_text())
    info["sha256"] = "0" * 64                       # server's info no longer matches its file
    (d / "latest.json").write_text(json.dumps(info))
    up = selfupdate.ServerUpdater(served, None, current="1.0.3", folder=tmp_path / "upd")
    with pytest.raises(ValueError):
        await asyncio.to_thread(up.check_once)
    assert up.label() is None and list((tmp_path / "upd").iterdir()) == []


def test_only_verifiable_servers():
    with pytest.raises(ValueError):
        selfupdate.url_context("https://10.77.0.1:7787", None)        # https with nothing pinned
    with pytest.raises(ValueError):
        selfupdate.url_context("http://10.77.0.1:7787", None)         # plain http to another PC
    assert selfupdate.url_context("http://127.0.0.1:7787", None) is None


def test_only_the_installed_copy_updates(tmp_path):
    pf = str(tmp_path / "Program Files")
    inst = str(tmp_path / "Program Files" / "Disnuts" / "disnuts.exe")
    assert selfupdate.installed_exe(pf, [inst]) is not None
    assert selfupdate.installed_exe(pf, [inst.upper()]) is not None or not __import__("os").name == "nt"
    assert selfupdate.installed_exe(pf, [str(tmp_path / "AppData" / "Programs" / "Disnuts" / "disnuts.exe")]) is None
    assert selfupdate.installed_exe(pf, [r"C:\Python\python.exe"]) is None
    assert selfupdate.installed_exe("", [inst]) is None
    # tests (and dev runs, and the host's own copy) get the do-nothing updater
    assert type(selfupdate.updater_for("https://10.77.0.1:7787", "pin")) is selfupdate.Updater
