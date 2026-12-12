"""Profiles: title + status, apart from the account (picture is in test_avatars)."""
from test_server import cfg, cli, db_of, make_user  # noqa: F401  (cfg, cli are fixtures)


async def test_profile_save_and_list(cli):
    alice = await make_user(cli, "alice")
    bob = await make_user(cli, "bob")
    r = await cli.get("/api/profiles", headers=bob)
    assert r.status == 200 and (await r.json())["profiles"] == {}
    r = await cli.put("/api/me/profile", json={"title": "  the   medic ", "status": "back at 9"}, headers=alice)
    assert r.status == 200 and (await r.json())["profile"] == {"title": "the medic", "status": "back at 9", "display_name": ""}
    r = await cli.put("/api/me/profile", json={"status": ""}, headers=alice)   # only status changes
    assert (await r.json())["profile"] == {"title": "the medic", "status": "", "display_name": ""}
    got = (await (await cli.get("/api/profiles", headers=bob)).json())["profiles"]
    assert got == {"alice": {"title": "the medic", "status": ""}}


async def test_profile_limits_and_auth(cli):
    alice = await make_user(cli, "alice")
    assert (await cli.get("/api/profiles")).status == 401
    assert (await cli.put("/api/me/profile", json={"title": "x"})).status == 401
    assert (await cli.put("/api/me/profile", json={"title": "x" * 25}, headers=alice)).status == 400
    assert (await cli.put("/api/me/profile", json={"status": "y" * 61}, headers=alice)).status == 400
    assert (await cli.put("/api/me/profile", json={"title": 5}, headers=alice)).status == 400
    assert (await cli.put("/api/me/profile", json=[1], headers=alice)).status == 400
    r = await cli.put("/api/me/profile", json={"title": "a‮b\x00c"}, headers=alice)   # no control / bidi tricks
    assert (await r.json())["profile"]["title"] == "abc"


async def test_profile_of_removed_member_is_not_inherited(cli):
    alice = await make_user(cli, "alice")
    bob = await make_user(cli, "bob")
    await cli.put("/api/me/profile", json={"title": "bob title"}, headers=bob)
    db = db_of(cli)
    assert db.kick("bob")
    carol = await make_user(cli, "carol")   # may get bob's old id
    got = (await (await cli.get("/api/profiles", headers=alice)).json())["profiles"]
    assert "bob" not in got and "carol" not in got
    r = await cli.put("/api/me/profile", json={"status": "hi"}, headers=carol)
    assert (await r.json())["profile"] == {"title": "", "status": "hi", "display_name": ""}
