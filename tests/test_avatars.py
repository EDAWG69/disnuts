"""Avatars: initials, portraits, uploaded photos (size cap, real image check, members only)."""
import pytest

from disnuts import avatars
from disnuts.config import ServerConfig
from disnuts.server import DB_KEY, create_app

PW = "correct horse 9"
PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 100
JPEG = b"\xff\xd8\xff\xe0" + b"\0" * 100


@pytest.fixture
async def cli(aiohttp_client, tmp_path):
    return await aiohttp_client(create_app(ServerConfig(data_dir=tmp_path / "data", low_priority=False)))


async def signup(c, name, **extra):
    code, _ = c.server.app[DB_KEY].create_invite(5)
    return await c.post("/api/signup", json={"code": code, "name": name, "password": PW, **extra})


@pytest.fixture
def presets(tmp_path, monkeypatch):
    d = tmp_path / "kit"
    d.mkdir()
    (d / "pug.jpg").write_bytes(JPEG)
    (d / "cow.jpg").write_bytes(JPEG)
    (d / "Bad Name.jpg").write_bytes(JPEG)
    monkeypatch.setattr(avatars, "PRESET_DIR", d)
    return d


async def test_signup_with_avatar_and_members(cli, presets):
    r = await signup(cli, "amy", avatar={"kind": "preset", "id": "pug"})
    assert r.status == 200 and (await r.json())["me"]["avatar"] == {"kind": "preset", "id": "pug"}
    assert (await signup(cli, "ben", avatar={"kind": "preset", "id": "../app"})).status == 400
    assert (await signup(cli, "ben", avatar={"kind": "initials", "c": 99})).status == 400
    assert (await signup(cli, "ben", avatar={"kind": "photo"})).status == 400
    m = (await (await cli.get("/api/members")).json())["members"]
    assert m[0]["avatar"] == {"kind": "preset", "id": "pug"} and "id" in m[0]
    assert (await (await cli.get("/avatars/presets.json")).json())["presets"] == ["cow", "pug"]
    r = await cli.get("/avatars/preset/pug")
    assert r.status == 200 and r.headers["Content-Type"] == "image/jpeg"
    assert (await cli.get("/avatars/preset/nope")).status == 404


async def test_presets_missing_is_fine(cli, monkeypatch, tmp_path):
    monkeypatch.setattr(avatars, "PRESET_DIR", tmp_path / "none")
    assert (await (await cli.get("/avatars/presets.json")).json())["presets"] == []


async def test_photo_upload_rules(cli, aiohttp_client, tmp_path):
    await signup(cli, "amy")
    me = (await (await cli.get("/api/me")).json())
    r = await cli.put("/api/me/avatar/photo", data=PNG)
    j = await r.json()
    assert r.status == 200 and j["avatar"]["kind"] == "photo" and j["avatar"]["t"] == "png"
    f = tmp_path / "data" / "avatars" / f"{me['id']}.img"
    assert f.read_bytes() == PNG
    r = await cli.get(f"/api/avatars/{me['id']}")
    assert r.status == 200 and r.headers["Content-Type"] == "image/png"
    assert r.headers["X-Content-Type-Options"] == "nosniff" and "sandbox" in r.headers["Content-Security-Policy"]
    assert (await cli.put("/api/me/avatar/photo", data=b"<svg onload=alert(1)>")).status == 415
    assert (await cli.put("/api/me/avatar/photo", data=b"GIF89a" + b"\0" * 10)).status == 415
    assert (await cli.put("/api/me/avatar/photo", data=JPEG + b"\0" * avatars.MAX_PHOTO)).status == 413
    assert f.read_bytes() == PNG                                  # a refused upload changes nothing
    stranger = await aiohttp_client(cli.server)
    assert (await stranger.get(f"/api/avatars/{me['id']}")).status == 401     # members only
    # back to initials: the photo file is deleted
    r = await cli.put("/api/me/avatar", json={"avatar": {"kind": "initials", "c": 3}})
    assert r.status == 200 and not f.exists()
    assert (await cli.get(f"/api/avatars/{me['id']}")).status == 404


async def test_kick_deletes_photo(cli, aiohttp_client, tmp_path):
    await signup(cli, "host")
    bob = await aiohttp_client(cli.server)
    await signup(bob, "bob")
    await bob.put("/api/me/avatar/photo", data=JPEG)
    bid = (await (await bob.get("/api/me")).json())["id"]
    assert (await cli.post("/api/admin/kick", json={"name": "bob"})).status == 200
    assert not (tmp_path / "data" / "avatars" / f"{bid}.img").exists()
