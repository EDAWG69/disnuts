"""Host tools in the app: host role required, and network changes only from the host PC itself."""
import types

import pytest

from disnuts import hostadmin
from disnuts.config import ServerConfig
from disnuts.server import DB_KEY, create_app

PW = "correct horse 9"


@pytest.fixture
async def cli(aiohttp_client, tmp_path):
    return await aiohttp_client(create_app(ServerConfig(data_dir=tmp_path / "data", low_priority=False), sweep_seconds=0.2))


@pytest.fixture
async def cli2(aiohttp_client, cli):
    return await aiohttp_client(cli.server)


@pytest.fixture
def fake_net(monkeypatch):
    """No real WireGuard / UAC in tests: record what the endpoints ask for."""
    calls = []
    devices = {}

    def do_invite(name, pool=None):
        calls.append(("invite", name))
        new = name.lower() not in devices
        devices.setdefault(name.lower(), {"name": name, "ip": f"10.0.0.{len(devices) + 2}"})
        return {"name": name, "ip": devices[name.lower()]["ip"], "new": new, "applied": True, "code": "DN1-test", "expires_at": None}

    def do_remove_device(name, pool=None):
        calls.append(("remove", name))
        return {"removed": devices.pop(name.lower(), None) is not None, "applied": True}

    monkeypatch.setattr(hostadmin, "do_invite", do_invite)
    monkeypatch.setattr(hostadmin, "do_remove_device", do_remove_device)
    monkeypatch.setattr(hostadmin, "list_devices", lambda: list(devices.values()))
    return calls


async def signup(cli, name):
    code, _ = cli.server.app[DB_KEY].create_invite(5)
    r = await cli.post("/api/signup", json={"code": code, "name": name, "password": PW})
    assert r.status == 200, await r.text()


async def test_only_the_host_account(cli, cli2, fake_net):
    await signup(cli, "host")
    await signup(cli2, "friend")      # second account: not the host
    for path, body in (("/api/host/invite", {"name": "x"}), ("/api/host/remove", {"name": "host"})):
        assert (await cli2.post(path, json=body)).status == 403
    assert (await cli2.get("/api/host/people")).status == 403
    assert fake_net == []


async def test_invite_new_code_and_people(cli, fake_net):
    await signup(cli, "host")
    r = await cli.post("/api/host/invite", json={"name": "buddy"})
    j = await r.json()
    assert r.status == 200 and j["code"] == "DN1-test" and j["new"]
    assert r.headers["Cache-Control"] == "no-store"
    j2 = await (await cli.post("/api/host/invite", json={"name": "Buddy"})).json()   # "New code" for the same person
    assert not j2["new"]
    ppl = await (await cli.get("/api/host/people")).json()
    by = {p["name"].lower(): p for p in ppl["people"]}
    assert by["buddy"]["device"] and not by["buddy"]["account"] and by["host"]["account"] and by["host"]["is_admin"]
    assert ppl["from_host_pc"] is True
    assert (await cli.post("/api/host/invite", json={"name": "bad name!"})).status == 400


async def test_network_actions_refused_off_the_host_pc(cli, fake_net, monkeypatch):
    await signup(cli, "host")
    monkeypatch.setattr(hostadmin, "from_host_pc", lambda remote, addresses=None: False)
    r = await cli.post("/api/host/invite", json={"name": "buddy"})
    assert r.status == 403 and "host PC" in (await r.json())["error"]
    assert (await cli.post("/api/host/remove", json={"name": "buddy"})).status == 403
    assert fake_net == []
    assert (await cli.get("/api/host/people")).status == 200      # reading the list is fine


def test_from_host_pc_rules():
    mine = {"10.8.0.1", "192.168.1.20"}
    assert hostadmin.from_host_pc("127.0.0.1", mine)
    assert hostadmin.from_host_pc("::1", mine)
    assert hostadmin.from_host_pc("::ffff:127.0.0.1", mine)
    assert hostadmin.from_host_pc("10.8.0.1", mine)              # the host's own VPN address
    assert not hostadmin.from_host_pc("10.8.0.2", mine)          # a friend over the VPN
    assert not hostadmin.from_host_pc("192.168.1.30", mine)      # another PC on the LAN
    assert not hostadmin.from_host_pc(None, mine) and not hostadmin.from_host_pc("garbage", mine)


async def test_forwarded_headers_dont_count(cli, fake_net, monkeypatch):
    await signup(cli, "host")
    seen = []
    monkeypatch.setattr(hostadmin, "from_host_pc", lambda remote, addresses=None: seen.append(remote) or False)
    await cli.post("/api/host/invite", json={"name": "x"}, headers={"X-Forwarded-For": "127.0.0.1"})
    assert seen == ["127.0.0.1"]    # the real TCP peer is what's checked (here the test client itself)


async def test_remove_refuses_logins_at_once(cli, cli2, fake_net):
    await signup(cli, "host")
    await signup(cli2, "buddy")
    await cli.post("/api/host/invite", json={"name": "buddy"})
    ws = await cli2.ws_connect("/ws")
    r = await cli.post("/api/host/remove", json={"name": "buddy", "account": True})
    j = await r.json()
    assert r.status == 200 and j["account_removed"] and j["removed"]
    assert (await cli2.get("/api/me")).status == 401
    assert (await ws.receive_json(timeout=2))["type"] == "error"
    assert ("remove", "buddy") in fake_net
    assert (await cli.post("/api/host/remove", json={"name": "host"})).status == 400   # not yourself
    assert (await cli.post("/api/host/remove", json={"name": "nobody"})).status == 404


async def test_remove_device_keeps_account_when_asked(cli, cli2, fake_net):
    await signup(cli, "host")
    await signup(cli2, "buddy")
    await cli.post("/api/host/invite", json={"name": "buddy"})
    r = await cli.post("/api/host/remove", json={"name": "buddy", "account": False})
    assert r.status == 200 and not (await r.json())["account_removed"]
    assert (await cli2.get("/api/me")).status == 200


def test_real_invite_and_remove_paths(tmp_path, monkeypatch):
    """do_invite / do_remove_device on a real registry + conf: same result as `disnuts invite NAME`.
    Only the UAC/apply step is replaced."""
    from disnuts import cli, config, invitecode, wg
    monkeypatch.setenv("DISNUTS_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("DISNUTS_LOCAL_DIR", str(tmp_path / "local"))
    monkeypatch.setattr(config, "_home_override", None)
    conf = tmp_path / "host.conf"
    priv, pub = wg.gen_keypair()
    conf.write_text(f"[Interface]\nPrivateKey = {priv}\nAddress = 10.99.0.1/24\nListenPort = 51820\n", encoding="utf-8")
    monkeypatch.setenv("DISNUTS_WG_CONF", str(conf))
    reg = wg.Registry(conf); reg.settings["endpoint"] = "203.0.113.7:51820"; reg.save()
    applied = []
    monkeypatch.setattr(cli, "_apply_or_elevate", lambda r: applied.append(r.conf) or True)

    res = hostadmin.do_invite("alice")
    assert res["new"] and res["applied"] and applied == [conf]
    p = invitecode.decode(res["code"])
    assert p["name"] == "alice" and p["wg"]["address"] == "10.99.0.2/24" and p["wg"]["server_public_key"] == pub
    assert "invite" in p["login"]
    again = hostadmin.do_invite("alice")                     # New code: no network change, no UAC
    assert not again["new"] and len(applied) == 1
    assert [d["name"] for d in hostadmin.list_devices()] == ["alice"]
    assert "10.99.0.1" in hostadmin.host_addresses()        # the host's own VPN address counts as the host PC
    from disnuts.slots import SlotPool
    pool = SlotPool(conf)
    out = hostadmin.do_remove_device("alice", pool)
    assert out["removed"] and out["queued"] and len(applied) == 1     # no admin prompt: queued
    assert pool.retired_ips() == {"10.99.0.2": "You no longer have access to this Disnuts server."}
    assert hostadmin.apply_pending(pool) and len(applied) == 2 and pool.retired_ips() == {}
    assert wg.Registry(conf).devices.get("alice") is None
    assert hostadmin.do_remove_device("alice")["removed"] is False


def test_no_network_on_this_pc(tmp_path, monkeypatch):
    monkeypatch.setenv("DISNUTS_WG_CONF", str(tmp_path / "missing.conf"))
    with pytest.raises(hostadmin.HostError):
        hostadmin.do_invite("alice")
    assert hostadmin.list_devices() == []
