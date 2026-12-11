"""Phase 1 server pieces: per-user settings, login sessions list / log out everywhere,
the DB migration from an older database, and the web hotfix folder + version hash."""
import asyncio
import sqlite3
import time

import pytest

from disnuts import auth
from disnuts.config import ServerConfig, load_server_config, set_home
from disnuts.db import DB
from disnuts.server import DB_KEY, create_app

PW = "correct horse 9"


@pytest.fixture
def cfg(tmp_path):
    return ServerConfig(data_dir=tmp_path / "data", low_priority=False, web_dir=tmp_path / "web")


@pytest.fixture
async def cli(aiohttp_client, cfg):
    return await aiohttp_client(create_app(cfg, sweep_seconds=0.1))


@pytest.fixture
async def cli2(aiohttp_client, cli):
    return await aiohttp_client(cli.server)


async def signup(cli, name, pw=PW):
    code, _ = cli.server.app[DB_KEY].create_invite(5)
    r = await cli.post("/api/signup", json={"code": code, "name": name, "password": pw})
    assert r.status == 200, await r.text()
    return (await r.json())["me"]


# ---- settings ---------------------------------------------------------------------------------
async def test_settings_roundtrip_per_user(cli, cli2):
    await signup(cli, "alice")
    await signup(cli2, "bob")
    r = await cli.get("/api/settings")
    assert r.status == 200 and (await r.json())["settings"] is None
    s = {"v": 1, "inputMode": "ptt", "keybinds": {"ptt": ["Backquote"]}, "volumes": {"bob": 0.5}}
    r = await cli.put("/api/settings", json={"settings": s})
    assert r.status == 200
    got = await (await cli.get("/api/settings")).json()
    assert got["settings"] == s and got["updated_at"]
    assert (await (await cli2.get("/api/settings")).json())["settings"] is None   # bob's are his own
    s["inputMode"] = "vad"
    await cli.put("/api/settings", json={"settings": s})
    assert (await (await cli.get("/api/settings")).json())["settings"]["inputMode"] == "vad"


async def test_settings_validation(cli, cli2):
    await signup(cli, "alice")
    assert (await cli.put("/api/settings", json={"settings": [1, 2]})).status == 400
    assert (await cli.put("/api/settings", json={"settings": "x"})).status == 400
    assert (await cli.put("/api/settings", json={"settings": {"big": "x" * 70000}})).status == 413
    assert (await cli2.get("/api/settings")).status == 401          # not logged in
    assert (await cli2.put("/api/settings", json={"settings": {}})).status == 401


async def test_settings_cross_site_refused(cli):
    await signup(cli, "alice")
    r = await cli.put("/api/settings", json={"settings": {}}, headers={"Origin": "http://evil.example"})
    assert r.status == 403


async def test_kick_removes_settings(cli):
    await signup(cli, "alice")
    await signup(cli, "bob")
    db = cli.server.app[DB_KEY]
    bob = db.user_by_name("bob")
    db.save_settings(bob["id"], {"x": 1})
    db.kick("bob")
    assert db.settings(bob["id"]) == (None, None)


# ---- sessions -----------------------------------------------------------------------------------
async def test_sessions_list_and_end_one(cli, cli2):
    await signup(cli, "alice")
    assert (await cli2.post("/api/login", json={"name": "alice", "password": PW})).status == 200
    lst = (await (await cli.get("/api/sessions")).json())["sessions"]
    assert len(lst) == 2 and sum(s["current"] for s in lst) == 1
    assert all(len(s["id"]) == 16 and s["created_at"] for s in lst)
    other = [s for s in lst if not s["current"]][0]
    r = await cli.delete("/api/sessions/" + other["id"])
    assert r.status == 200 and not (await r.json())["was_current"]
    assert (await cli2.get("/api/me")).status == 401                 # that device is logged out
    assert (await cli.get("/api/me")).status == 200                  # this one isn't
    assert (await cli.delete("/api/sessions/" + other["id"])).status == 404
    assert (await cli.delete("/api/sessions/nothex")).status == 404


async def test_cannot_end_someone_elses_session(cli, cli2):
    await signup(cli, "alice")
    await signup(cli2, "bob")
    bob_s = (await (await cli2.get("/api/sessions")).json())["sessions"][0]["id"]
    assert (await cli.delete("/api/sessions/" + bob_s)).status == 404
    assert (await cli2.get("/api/me")).status == 200


async def test_logout_all_devices(cli, cli2):
    await signup(cli, "alice")
    db = cli.server.app[DB_KEY]
    alice = db.user_by_name("alice")
    tok = "tok-" + "x" * 30
    from disnuts.db import sha
    db.conn.execute("UPDATE users SET token_hash=? WHERE id=?", (sha(tok), alice["id"]))
    assert (await cli2.post("/api/login", json={"name": "alice", "password": PW})).status == 200
    ws = await cli2.ws_connect("/ws")
    r = await cli.post("/api/logout-all")
    assert r.status == 200
    assert (await cli.get("/api/me")).status == 401
    assert (await cli2.get("/api/me")).status == 401
    assert db.user_by_token(tok) is None                                # old link / CLI key revoked
    msg = await ws.receive_json(timeout=2)
    assert msg.get("logged_out")
    # password still works
    assert (await cli.post("/api/login", json={"name": "alice", "password": PW})).status == 200


async def test_change_password_then_sessions(cli, cli2):
    await signup(cli, "alice")
    await cli2.post("/api/login", json={"name": "alice", "password": PW})
    r = await cli.post("/api/password", json={"old_password": PW, "password": "a new password"})
    assert r.status == 200
    assert (await cli2.get("/api/me")).status == 401
    assert len((await (await cli.get("/api/sessions")).json())["sessions"]) == 1


# ---- DB migration from a v0.4 database ---------------------------------------------------------
V04_SCHEMA = """
CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE, token_hash TEXT NOT NULL UNIQUE,
  created_at REAL NOT NULL, last_seen REAL, pw_hash TEXT, must_change INTEGER NOT NULL DEFAULT 0,
  is_admin INTEGER NOT NULL DEFAULT 0, theme TEXT);
CREATE TABLE invites (code_hash TEXT PRIMARY KEY, created_at REAL NOT NULL, expires_at REAL NOT NULL, used_at REAL, used_by TEXT);
CREATE TABLE messages (id INTEGER PRIMARY KEY, channel TEXT NOT NULL, user TEXT NOT NULL, text TEXT NOT NULL,
  kind TEXT NOT NULL DEFAULT 'text', clip_id TEXT, created_at REAL NOT NULL);
CREATE TABLE hangout_codes (code_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL, expires_at REAL NOT NULL);
CREATE TABLE sessions (id_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL, expires_at REAL NOT NULL);
CREATE TABLE wall_marks (id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, data TEXT NOT NULL);
CREATE TABLE clips (id TEXT PRIMARY KEY, filename TEXT NOT NULL, size INTEGER NOT NULL, sha256 TEXT NOT NULL,
  uploader TEXT NOT NULL, channel TEXT NOT NULL, created_at REAL NOT NULL);
"""


def test_migrates_v04_database_keeping_data(tmp_path):
    from disnuts.db import hash_password, sha
    path = tmp_path / "disnuts.db"
    c = sqlite3.connect(path)
    c.executescript(V04_SCHEMA)
    now = time.time()
    c.execute("INSERT INTO users(name, token_hash, created_at, pw_hash, is_admin) VALUES ('host', ?, ?, ?, 1)",
              (sha("t1"), now, hash_password(PW)))
    c.execute("INSERT INTO messages(channel, user, text, created_at) VALUES ('general','host','hello',?)", (now,))
    c.execute("INSERT INTO sessions(id_hash, user_id, expires_at) VALUES (?, 1, ?)", (sha("old-sid"), now + 3600))
    c.execute("INSERT INTO wall_marks(user_id, data) VALUES (1, '{\"k\":\"line\"}')")
    c.commit(); c.close()

    db = DB(path)
    assert db.check_login("host", PW)["name"] == "host"
    assert db.messages("general")[0]["text"] == "hello"
    assert db.user_by_session("old-sid")["name"] == "host"           # existing logins survive
    lst = db.sessions(1, "old-sid")
    assert lst[0]["current"] and lst[0]["created_at"] is None
    assert len(db.wall_marks()) == 1
    db.save_settings(1, {"a": 1})
    assert db.settings(1)[0] == {"a": 1}
    sid = db.create_session(1)
    assert [s for s in db.sessions(1, sid) if s["current"]][0]["created_at"]
    db.close()
    db = DB(path)    # opening again is a no-op
    assert db.settings(1)[0] == {"a": 1} and len(db.sessions(1)) == 2
    db.close()


# ---- web hotfix folder + version ---------------------------------------------------------------
async def test_hotfix_folder_overrides_per_file(cli, cfg):
    base_js = await (await cli.get("/app.js")).text()
    v1 = (await (await cli.get("/api/version")).json())["web"]
    html = await (await cli.get("/")).text()
    assert f'content="{v1}"' in html and "__DISNUTS_WEB_VERSION__" not in html
    cfg.web_dir.mkdir()
    (cfg.web_dir / "app.js").write_text("/* hotfix */", encoding="utf-8")
    assert await (await cli.get("/app.js")).text() == "/* hotfix */"
    assert "app.js" in await (await cli.get("/")).text()                  # html still the built-in one
    v2 = (await (await cli.get("/api/version")).json())["web"]
    assert v2 != v1
    (cfg.web_dir / "app.js").unlink()
    assert await (await cli.get("/app.js")).text() == base_js
    assert (await (await cli.get("/api/version")).json())["web"] == v1


async def test_version_pushed_over_websocket(cli, cfg):
    await signup(cli, "alice")
    ws = await cli.ws_connect("/ws")
    await ws.send_json({"type": "watch"})
    hello = await ws.receive_json(timeout=2)
    assert hello["type"] == "hello" and hello["web"]
    cfg.web_dir.mkdir()
    (cfg.web_dir / "app.css").write_text("body{}", encoding="utf-8")
    deadline = asyncio.get_running_loop().time() + 3
    while True:
        m = await ws.receive_json(timeout=3)
        if m["type"] == "version":
            assert m["web"] != hello["web"]
            break
        assert asyncio.get_running_loop().time() < deadline


def test_server_toml_web_dir(tmp_path, monkeypatch):
    set_home(str(tmp_path))
    try:
        cfg = load_server_config()
        assert cfg.web_dir == tmp_path / "web"
        assert "web_dir" in (tmp_path / "server.toml").read_text(encoding="utf-8")
        (tmp_path / "server.toml").write_text('web_dir = "hot"\ntls = false\n', encoding="utf-8")
        assert load_server_config().web_dir == tmp_path / "hot"
    finally:
        set_home(None)
