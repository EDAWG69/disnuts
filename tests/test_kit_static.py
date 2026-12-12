"""The UI's asset route, /kit/<path>: right content types, nothing outside web/kit/, hotfix folder wins."""
import pytest
from yarl import URL

from disnuts import auth
from disnuts.config import ServerConfig
from disnuts.server import create_app


@pytest.fixture
async def cli(aiohttp_client, tmp_path):
    hot = tmp_path / "hotfix"
    (hot / "kit").mkdir(parents=True)
    (hot / "kit" / "hud.css").write_text("/* hotfix */", encoding="utf-8")
    (tmp_path / "secret.txt").write_text("nope", encoding="utf-8")
    cfg = ServerConfig(data_dir=tmp_path / "data", low_priority=False, web_dir=hot)
    return await aiohttp_client(create_app(cfg, sweep_seconds=0.2))


@pytest.mark.parametrize("path,ctype", [
    ("/kit/hud.js", "text/javascript"),
    ("/kit/fonts/ShareTechMono-Regular.ttf", "font/ttf"),
    ("/kit/fonts/OFL.txt", "text/plain"),
    ("/kit/backdrop.webp", "image/webp"),
    ("/kit/disnuts-icon.svg", "image/svg+xml"),
    ("/kit/avatars/mixamo-ch01.jpg", "image/jpeg"),
    ("/kit/sfx/join.webm", "audio/webm"),
])
async def test_kit_types(cli, path, ctype):
    r = await cli.get(path)
    assert r.status == 200, path
    assert r.headers["Content-Type"].split(";")[0] == ctype
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert len(await r.read()) > 0


async def test_kit_public_no_login_needed_and_svg_sandboxed(cli):
    r = await cli.get("/kit/disnuts-icon.svg")
    assert "sandbox" in r.headers["Content-Security-Policy"]
    r = await cli.get("/kit/avatars/mixamo-ch01.jpg")
    assert "max-age" in r.headers["Cache-Control"]
    r = await cli.get("/kit/hud.js")
    assert r.headers["Cache-Control"] == "no-cache"


async def test_kit_hotfix_folder_wins(cli):
    r = await cli.get("/kit/hud.css")
    assert r.status == 200 and (await r.text()) == "/* hotfix */"


# (A plain "/kit/../app.js" is cleaned up by the server into "/app.js", the public app script, before any route
#  sees it; that isn't the kit route, so it isn't listed here. Everything that reaches the kit route must stay in kit/.)
@pytest.mark.parametrize("path", [
    "/kit/..%2fapp.js", "/kit/%2e%2e/app.js", "/kit/..%5capp.js", "/kit/%2e%2e%2f%2e%2e%2fsecret.txt",
    "/kit/../../secret.txt", "/kit/.hidden.css", "/kit/avatars", "/kit/avatars/", "/kit/nothere.css",
    "/kit/app.py", "/kit/x.exe", "/kit/C:/Windows/win.ini", "/kit//etc/passwd.txt", "/kit/fonts/OFL.txt/..",
])
async def test_kit_refuses_escapes_and_unknown(cli, path):
    r = await cli.get(URL(path, encoded=True))      # sent exactly as written (no client-side clean-up of "..")
    assert r.status == 404, path


def test_kit_path_unit(tmp_path):
    wf = auth.WebFiles(None)
    assert wf.kit_path("hud.css") is not None
    for bad in ("../app.js", "a/../../app.js", "/abs.css", "a\\b.css", ".x.css", "a//b.css", "fonts/.", "x" * 300):
        assert wf.kit_path(bad) is None, bad


async def test_app_page_links_kit_and_csp_allows_fonts(cli):
    r = await cli.get("/")
    html = await r.text()
    assert 'href="/kit/hud.css' in html and 'src="/kit/hud.js' in html
    assert "font-src 'self'" in r.headers["Content-Security-Policy"]
