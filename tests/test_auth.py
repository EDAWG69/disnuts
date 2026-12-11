"""Accounts: sign up, log in, log out, rate limits, password resets, session expiry, walls."""
import asyncio
import time

import pytest

from disnuts import auth
from disnuts.config import ServerConfig
from disnuts.db import DB, hash_password, verify_password
from disnuts.server import DB_KEY, create_app

PW = "correct horse 9"


@pytest.fixture
def cfg(tmp_path):
    return ServerConfig(data_dir=tmp_path / "data", low_priority=False)


@pytest.fixture
async def cli(aiohttp_client, cfg):
    return await aiohttp_client(create_app(cfg, sweep_seconds=0.2))


@pytest.fixture
async def cli2(aiohttp_client, cli):
    """A second browser (own cookie jar) on the same server."""
    return await aiohttp_client(cli.server)


def db_of(cli) -> DB:
    return cli.server.app[DB_KEY]


async def signup(cli, name, pw=PW):
    code, _ = db_of(cli).create_invite(5)
    r = await cli.post("/api/signup", json={"code": code, "name": name, "password": pw})
    assert r.status == 200, await r.text()
    return (await r.json())["me"]


def test_password_hashing():
    h = hash_password("hunter22!")
    assert h.startswith("scrypt$") and "hunter22" not in h
    assert verify_password("hunter22!", h)
    assert not verify_password("hunter22?", h)
    assert not verify_password("x", None) and not verify_password("x", "garbage")


async def test_app_page_served(cli):
    r = await cli.get("/")
    assert r.status == 200 and "app.js" in await r.text()
    assert "frame-ancestors 'none'" in r.headers["Content-Security-Policy"]
    assert (await cli.get("/app.js")).status == 200
    assert (await cli.get("/app.css")).status == 200


async def test_signup_login_logout(cli, cli2):
    code, _ = db_of(cli).create_invite(5)
    r = await cli.post("/api/signup", json={"code": code, "name": "alice", "password": PW})
    me = (await r.json())["me"]
    assert me["name"] == "alice" and me["is_admin"] and not me["needs_password"]
    set_cookie = r.headers["Set-Cookie"]
    assert "HttpOnly" in set_cookie and "SameSite=Strict" in set_cookie and "Max-Age=" in set_cookie
    assert "Secure" not in set_cookie                     # plain http test server
    cookie = cli.session.cookie_jar.filter_cookies(cli.make_url("/"))[auth.COOKIE]
    stored = db_of(cli).conn.execute("SELECT pw_hash FROM users").fetchone()[0]
    assert PW not in stored
    sid_stored = db_of(cli).conn.execute("SELECT id_hash FROM sessions").fetchone()[0]
    assert cookie.value not in sid_stored
    assert (await (await cli.get("/api/me")).json())["name"] == "alice"

    # another device logs in with name + password (name is case-insensitive)
    assert (await cli2.get("/api/me")).status == 401
    r = await cli2.post("/api/login", json={"name": "ALICE", "password": PW})
    assert r.status == 200
    assert (await (await cli2.get("/api/me")).json())["name"] == "alice"
    assert (await cli2.post("/api/login", json={"name": "alice", "password": "nope nope"})).status == 401
    assert (await cli2.post("/api/login", json={"name": "nobody", "password": PW})).status == 401

    # log out ends only that browser's session
    assert (await cli2.post("/api/logout")).status == 200
    assert (await cli2.get("/api/me")).status == 401
    assert (await cli.get("/api/me")).status == 200


async def test_cookie_secure_behind_tailscale_https(cli):
    code, _ = db_of(cli).create_invite(5)
    r = await cli.post("/api/signup", json={"code": code, "name": "alice", "password": PW},
                       headers={"X-Forwarded-Proto": "https"})
    assert "Secure" in r.headers["Set-Cookie"]


async def test_signup_needs_valid_invite_and_password(cli):
    code, _ = db_of(cli).create_invite(5)
    r = await cli.post("/api/signup", json={"code": "AAAA-BBBB-CCCC", "name": "bob", "password": PW})
    assert r.status == 403
    r = await cli.post("/api/signup", json={"code": code, "name": "bob", "password": "short"})
    assert r.status == 400
    r = await cli.post("/api/signup", json={"code": code, "name": "bob", "password": PW})
    assert r.status == 200      # the short-password try did not burn the code
    r = await cli.post("/api/signup", json={"code": code, "name": "bob2", "password": PW})
    assert r.status == 403      # single use


async def test_second_user_is_not_admin(cli, cli2):
    await signup(cli, "alice")
    me = await signup(cli2, "bob")
    assert not me["is_admin"]
    assert (await cli2.get("/api/admin/users")).status == 403
    assert (await cli2.post("/api/admin/invite", json={})).status == 403
    assert (await cli2.post("/api/admin/reset", json={"name": "alice"})).status == 403


async def test_login_rate_limit(cli):
    await signup(cli, "alice")
    for _ in range(auth.LoginLimiter.PER_NAME):
        assert (await cli.post("/api/login", json={"name": "alice", "password": "wrong-pass"})).status == 401
    r = await cli.post("/api/login", json={"name": "alice", "password": PW})
    assert r.status == 429 and "try again" in (await r.json())["error"]
    # other names are not locked by alice's failures
    await signup(cli, "bob")
    assert (await cli.post("/api/login", json={"name": "bob", "password": PW})).status == 200
    # the window passes -> allowed again
    lim = cli.server.app[auth.LIMITER_KEY]
    for k in lim.fails:
        lim.fails[k] = [t - auth.LoginLimiter.WINDOW - 1 for t in lim.fails[k]]
    assert (await cli.post("/api/login", json={"name": "alice", "password": PW})).status == 200


def test_limiter_global_cap():
    lim = auth.LoginLimiter()
    for i in range(auth.LoginLimiter.GLOBAL):
        lim.failed(f"user{i}")
    assert lim.wait_seconds("someone-new") > 0


async def test_session_expiry(cli):
    await signup(cli, "alice")
    assert (await cli.get("/api/me")).status == 200
    db_of(cli).conn.execute("UPDATE sessions SET expires_at=?", (time.time() - 1,))
    assert (await cli.get("/api/me")).status == 401


async def test_session_slides_forward(cli):
    await signup(cli, "alice")
    soon = time.time() + 3 * 86400
    db_of(cli).conn.execute("UPDATE sessions SET expires_at=?", (soon,))
    assert (await cli.get("/api/me")).status == 200
    assert db_of(cli).conn.execute("SELECT expires_at FROM sessions").fetchone()[0] > soon + 20 * 86400


async def test_host_password_reset(cli, cli2, aiohttp_client):
    await signup(cli, "alice")
    await signup(cli2, "bob")
    r = await cli.post("/api/admin/reset", json={"name": "bob"})
    assert r.status == 200
    temp = (await r.json())["temp_password"]
    assert (await cli2.get("/api/me")).status == 401          # bob's browsers are logged out
    cli3 = await aiohttp_client(cli.server)
    assert (await cli3.post("/api/login", json={"name": "bob", "password": PW})).status == 401
    r = await cli3.post("/api/login", json={"name": "bob", "password": temp})
    assert r.status == 200 and (await r.json())["me"]["needs_password"]
    # forced change: no old password needed
    r = await cli3.post("/api/password", json={"password": "brand new pw"})
    assert r.status == 200 and not (await r.json())["me"]["needs_password"]
    assert (await cli3.get("/api/me")).status == 200
    assert (await cli2.post("/api/login", json={"name": "bob", "password": "brand new pw"})).status == 200
    assert (await cli.post("/api/admin/reset", json={"name": "ghost"})).status == 404


async def test_change_password_needs_old_and_logs_out_others(cli, cli2):
    await signup(cli, "alice")
    assert (await cli2.post("/api/login", json={"name": "alice", "password": PW})).status == 200
    assert (await cli.post("/api/password", json={"password": "another pw 1"})).status == 403
    assert (await cli.post("/api/password", json={"old_password": "bad", "password": "another pw 1"})).status == 403
    r = await cli.post("/api/password", json={"old_password": PW, "password": "another pw 1"})
    assert r.status == 200
    assert (await cli.get("/api/me")).status == 200      # this browser stays in
    assert (await cli2.get("/api/me")).status == 401     # the other one is logged out


async def test_old_token_user_sets_password(cli, cli2):
    """alice/bob joined before passwords existed: their token logs the browser in, then they pick a password."""
    code, _ = db_of(cli).create_invite(5)
    tok = (await (await cli.post("/api/join", json={"code": code, "name": "bob"})).json())["token"]
    r = await cli.post("/api/session", headers={"Authorization": f"Bearer {tok}"})
    assert r.status == 200 and (await r.json())["me"]["needs_password"]
    assert (await cli.get("/api/me")).status == 200                 # cookie works now
    assert (await cli.post("/api/password", json={"password": "bob pass 1"})).status == 200
    assert (await cli2.post("/api/login", json={"name": "bob", "password": "bob pass 1"})).status == 200
    # the CLI token still works too
    assert (await cli2.get("/api/me", headers={"Authorization": f"Bearer {tok}"})).status == 200


async def test_one_time_code_login(cli, cli2):
    await signup(cli, "alice")
    db = db_of(cli)
    code = db.create_hangout_code(db.user_by_name("alice")["id"], 60)
    assert (await cli2.post("/api/session/code", json={"code": code})).status == 200
    assert (await cli2.get("/api/me")).status == 200
    assert (await cli2.post("/api/session/code", json={"code": code})).status == 403


async def test_cross_site_post_refused(cli):
    await signup(cli, "alice")
    r = await cli.post("/api/messages", json={"channel": "general", "text": "hi"},
                       headers={"Origin": "https://evil.example"})
    assert r.status == 403
    r = await cli.post("/api/messages", json={"channel": "general", "text": "hi"},
                       headers={"Origin": str(cli.make_url("")).rstrip("/")})
    assert r.status == 200


async def test_kick_ends_sessions(cli, cli2):
    await signup(cli, "alice")
    await signup(cli2, "bob")
    assert (await cli.post("/api/admin/kick", json={"name": "alice"})).status == 400   # not yourself
    assert (await cli.post("/api/admin/kick", json={"name": "bob"})).status == 200
    assert (await cli2.get("/api/me")).status == 401
    assert not db_of(cli).conn.execute("SELECT 1 FROM sessions WHERE user_id NOT IN (SELECT id FROM users)").fetchone()


async def test_admin_invite_and_users(cli, cli2):
    await signup(cli, "alice")
    code = (await (await cli.post("/api/admin/invite", json={"minutes": 60})).json())["code"]
    r = await cli2.post("/api/signup", json={"code": code, "name": "bob", "password": PW})
    assert r.status == 200
    users = (await (await cli.get("/api/admin/users")).json())["users"]
    assert [(u["name"], u["has_password"], u["is_admin"]) for u in users] == [("alice", True, True), ("bob", True, False)]
    assert "last_seen" not in users[0]


async def test_theme_saved_per_user(cli):
    await signup(cli, "alice")
    assert (await cli.post("/api/me/theme", json={"theme": "hotlunch"})).status == 200
    assert (await (await cli.get("/api/me")).json())["theme"] == "hotlunch"
    assert (await cli.post("/api/me/theme", json={"theme": "tonka"})).status == 400


async def test_migrates_old_database(tmp_path):
    """A v0.2 database (no password columns) opens fine and the first user becomes host."""
    import sqlite3
    path = tmp_path / "old.db"
    c = sqlite3.connect(path)
    c.executescript("""CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE,
        token_hash TEXT NOT NULL UNIQUE, created_at REAL NOT NULL, last_seen REAL);
        INSERT INTO users VALUES (1,'alice','h1',1,1),(2,'bob','h2',2,2);""")
    c.commit()
    c.close()
    db = DB(path)
    rows = {r["name"]: r for r in (db.user(1), db.user(2))}
    assert rows["alice"]["is_admin"] == 1 and rows["bob"]["is_admin"] == 0
    assert not rows["alice"]["has_password"]


async def test_wall_sync(cli, cli2):
    await signup(cli, "alice")
    await signup(cli2, "bob")
    ws = await cli2.ws_connect("/ws")
    await ws.send_json({"type": "watch"})
    mark = {"k": "line", "t": "key", "p": "rail", "w": 1, "c": "#1b2430", "s": 3, "pts": [[1, 2], [3, 4]], "evil": "x"}
    r = await cli.post("/api/wall", json={"mark": mark})
    assert r.status == 200
    saved = (await r.json())["mark"]
    assert "evil" not in saved
    for _ in range(5):
        msg = await asyncio.wait_for(ws.receive_json(), 3)
        if msg["type"] == "wall":
            break
    assert msg["op"] == "add" and msg["mark"]["id"] == saved["id"]
    assert len((await (await cli2.get("/api/wall")).json())["marks"]) == 1
    assert (await cli2.delete(f"/api/wall/{saved['id']}")).status == 404   # not bob's mark
    assert (await cli.post("/api/wall", json={"mark": {"k": "line", "p": "nowhere"}})).status == 400
    assert (await cli2.post("/api/wall/clear")).status == 200
    assert (await (await cli.get("/api/wall")).json())["marks"] == []
    await ws.close()


async def test_voice_roster_reaches_app_socket(cli, cli2):
    await signup(cli, "alice")
    await signup(cli2, "bob")
    app_ws = await cli.ws_connect("/ws")
    await app_ws.send_json({"type": "watch"})
    s = (await (await cli2.post("/api/hangout/session")).json())["session"]
    voice = await cli2.ws_connect(f"/hangout/ws?s={s}")
    for _ in range(6):
        msg = await asyncio.wait_for(app_ws.receive_json(), 3)
        if msg["type"] == "voice" and msg["peers"]:
            break
    assert [p["name"] for p in msg["peers"]] == ["bob"]
    await voice.close()
    await app_ws.close()


async def test_clip_inline_playback(cli):
    await signup(cli, "alice")
    r = await cli.post("/api/clips?name=gg.mp4&channel=clips", data=b"0123456789", headers={"X-File-Size": "10"})
    clip = (await r.json())["clip"]
    r = await cli.get(f"/api/clips/{clip['id']}?inline=1", headers={"Range": "bytes=2-5"})
    assert r.status == 206 and await r.read() == b"2345"
    assert r.headers["Content-Type"] == "video/mp4" and r.headers["Content-Disposition"].startswith("inline")
    r = await cli.get(f"/api/clips/{clip['id']}")
    assert r.headers["Content-Type"] == "application/octet-stream"
