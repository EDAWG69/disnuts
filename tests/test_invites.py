"""Invite slots and one-click invite links: slot accounting, single use, expiry, approval, limits,
removal refused at once, private storage of keys."""
import json
import os
import subprocess
import time
from pathlib import Path

import pytest

from disnuts import cli, hostadmin, invitecode, invites, server, slots, wg
from disnuts.config import ServerConfig
from disnuts.server import DB_KEY, create_app

PW = "correct horse 9"


@pytest.fixture
def conf():
    p = Path(os.environ["DISNUTS_WG_CONF"])
    p.parent.mkdir(parents=True, exist_ok=True)
    priv, _ = wg.gen_keypair()
    p.write_text(f"[Interface]\nPrivateKey = {priv}\nAddress = 10.99.0.1/24\nListenPort = 51820\n", encoding="utf-8")
    reg = wg.Registry(p)
    reg.settings["endpoint"] = "203.0.113.7:51820"
    reg.save()
    return p


@pytest.fixture
def applied(monkeypatch):
    """No UAC in tests: record each apply of the .conf."""
    calls = []
    monkeypatch.setattr(cli, "_apply_or_elevate", lambda reg: calls.append(reg.conf.read_text()) or True)
    return calls


@pytest.fixture
async def cli_(aiohttp_client, tmp_path, conf, applied):
    return await aiohttp_client(create_app(ServerConfig(data_dir=tmp_path / "data", low_priority=False), sweep_seconds=0.1))


async def new_client(aiohttp_client, cli_):
    return await aiohttp_client(cli_.server)


async def signup(c, name, code=None):
    code = code or c.server.app[DB_KEY].create_invite(5)[0]
    r = await c.post("/api/signup", json={"code": code, "name": name, "password": PW})
    assert r.status == 200, await r.text()
    return await r.json()


def code_of(link):
    assert link.startswith("https://edawg69.github.io/disnuts/join#DN2-")
    return link.split("#", 1)[1]


async def add_slots(c, n=5):
    r = await c.post("/api/host/slots", json={"count": n})
    assert r.status == 200, await r.text()
    return await r.json()


# ---- the pool on its own ----------------------------------------------------------------------------
def test_pool_add_apply_retire_cleanup(conf):
    reg = wg.Registry(conf)
    pool = slots.SlotPool(conf)
    new = pool.add(reg, 3)
    text = conf.read_text()
    assert len(new) == 3 and text.count("[Peer]") == 3 and text.count(slots.SLOT_TAG) == 3
    ips = sorted(pool.get(s)["ip"] for s in new)
    assert ips == ["10.99.0.2", "10.99.0.3", "10.99.0.4"]
    with pytest.raises(slots.SlotError):          # not live until applied
        pool.take_free(1)
    pool.mark_applied()
    assert pool.counts()["free"] == 3
    with pytest.raises(slots.SlotError):          # all or nothing
        pool.take_free(4)
    assert pool.counts()["free"] == 3
    a, b = pool.take_free(2, invite=1)
    pool.retire(a["id"], "gone")
    assert pool.retired_ips() == {a["ip"]: "gone"}
    assert "claim" not in pool.get(a["id"])
    assert pool.counts() == {"free": 1, "invite": 1, "member": 0, "retired": 1, "unapplied": 0, "low": True,
                             "pending_cleanup": 1}
    with pytest.raises(slots.SlotError):          # a retired slot never comes back
        pool.set_state(a["id"], "free")
    pool.drop_retired_from_conf(reg)
    assert a["public_key"] not in conf.read_text() and b["public_key"] in conf.read_text()
    pool.mark_applied()
    assert pool.get(a["id"]) is None and pool.retired_ips() == {}
    more = pool.add(reg, 1)                       # the freed address can be used again
    assert pool.get(more[0])["ip"] == a["ip"]
    with pytest.raises(slots.SlotError):
        pool.add(reg, 0)
    with pytest.raises(slots.SlotError):
        pool.add(reg, slots.MAX_ADD + 1)


def test_pool_file_is_private(conf):
    pool = slots.SlotPool(conf)
    pool.add(wg.Registry(conf), 1)
    data = json.loads(pool.path.read_text())
    assert all(s["private_key"] for s in data["slots"].values())
    if os.name == "nt":
        out = subprocess.run(["icacls", str(pool.path)], capture_output=True, text=True).stdout
        assert "(I)" not in out                                   # inheritance removed
        user = os.environ["USERNAME"].lower()
        aces = [ln.strip() for ln in out.splitlines()[0:] if ":(" in ln]
        assert aces and all(user in a.lower() or "system" in a.lower() or "administrators" in a.lower() for a in aces)
        assert not any("users:" in a.lower() or "everyone" in a.lower() for a in aces)
    else:
        assert (pool.path.stat().st_mode & 0o777) == 0o600


def test_pool_sees_other_process_changes(conf):
    a, b = slots.SlotPool(conf), slots.SlotPool(conf)
    a.add(wg.Registry(conf), 2)
    a.mark_applied()
    b._checked = 0          # skip the once-a-second throttle
    assert b.counts()["free"] == 2


# ---- through the server -----------------------------------------------------------------------------
async def test_host_adds_slots_one_apply(cli_, applied):
    await signup(cli_, "host")
    j = await add_slots(cli_, 5)
    assert j["applied"] and j["slots"]["free"] == 5 and len(applied) == 1
    assert applied[0].count(slots.SLOT_TAG) == 5


async def test_add_slots_host_only_and_host_pc_only(cli_, aiohttp_client, applied, monkeypatch):
    await signup(cli_, "host")
    friend = await new_client(aiohttp_client, cli_)
    await signup(friend, "friend")
    assert (await friend.post("/api/host/slots", json={"count": 5})).status == 403
    monkeypatch.setattr(hostadmin, "from_host_pc", lambda remote, addresses=None: False)
    assert (await cli_.post("/api/host/slots", json={"count": 5})).status == 403
    assert (await cli_.post("/api/host/cleanup")).status == 403
    assert applied == []


async def test_declined_uac_keeps_new_slots_unusable(cli_, monkeypatch):
    await signup(cli_, "host")
    monkeypatch.setattr(cli, "_apply_or_elevate", lambda reg: False)
    j = await add_slots(cli_, 3)
    assert not j["applied"] and j["slots"]["free"] == 0 and j["slots"]["unapplied"] == 3
    r = await cli_.post("/api/invites", json={"name": "pal"})
    assert r.status == 409 and "slots" in (await r.json())["error"]


async def test_member_invite_single_use_flow(cli_, aiohttp_client, caplog, capsys):
    app = cli_.server.app
    pool = app[invites.POOL_KEY]
    await signup(cli_, "host")
    await add_slots(cli_, 6)
    bob = await new_client(aiohttp_client, cli_)
    await signup(bob, "bob")

    r = await bob.post("/api/invites", json={"name": "carol"})
    j = await r.json()
    assert r.status == 200 and r.headers["Cache-Control"] == "no-store"
    p = invitecode.decode(code_of(j["link"]))
    assert p["name"] == "carol" and p["from"] == "bob" and set(p["login"]) == {"claim"}
    assert p["expires"] > time.time() + 47 * 3600
    link_ip = p["wg"]["address"].split("/")[0]
    assert pool.counts()["free"] == 4 and pool.counts()["invite"] == 2
    # the inviter can show the link again; nobody else can
    assert (await (await bob.get(f"/api/invites/{j['invite']['id']}/link")).json())["link"] == j["link"]
    assert (await cli_.get(f"/api/invites/{j['invite']['id']}/link")).status == 404

    # friend's app claims it over the tunnel (no login yet)
    friend = await new_client(aiohttp_client, cli_)
    r = await friend.post("/api/invite/claim", json={"claim": p["login"]["claim"]})
    c = await r.json()
    assert r.status == 200 and c["name"] == "carol" and c["inviter"] == "bob"
    home = c["profile"]
    assert home["wg"]["address"].split("/")[0] != link_ip and set(home["login"]) == {"invite"}
    assert home["wg"]["private_key"] != p["wg"]["private_key"]
    invitecode.validate(home)
    # the link's key is refused immediately; reuse says so
    assert link_ip in pool.retired_ips()
    r2 = await (await new_client(aiohttp_client, cli_)).post("/api/invite/claim", json={"claim": p["login"]["claim"]})
    assert r2.status == 410 and (await r2.json())["error"] == "This invite was already used. Ask bob for a new link."
    real_peer = server.peer_ip
    server.peer_ip = lambda request: link_ip
    try:
        r3 = await friend.get("/api/health")
        assert r3.status == 403 and "already used" in (await r3.json())["error"]
        assert (await friend.get("/")).status == 403
    finally:
        server.peer_ip = real_peer

    # sign-up with the ticket from the new profile
    me = await signup(friend, "carol", home["login"]["invite"])
    assert me["me"]["name"] == "carol"
    db = app[DB_KEY]
    carol = db.conn.execute("SELECT * FROM users WHERE name='carol'").fetchone()
    bob_id = db.user_by_name("bob")["id"]
    assert carol["invited_by"] == bob_id and pool.get(carol["slot"])["state"] == "member"
    assert pool.get(carol["slot"])["ip"] == home["wg"]["address"].split("/")[0]
    notes = (await (await bob.get("/api/notices")).json())["notices"]
    assert any("carol joined with your invite" in n["text"] for n in notes)
    await bob.post("/api/notices/seen", json={"upto": notes[-1]["id"]})
    assert (await (await bob.get("/api/notices")).json())["notices"] == []
    mine = (await (await bob.get("/api/invites")).json())["invites"]
    assert mine[0]["status"] == "used"
    assert (await bob.get(f"/api/invites/{j['invite']['id']}/link")).status == 410
    ppl = {x["name"]: x for x in (await (await cli_.get("/api/host/people")).json())["people"]}
    assert ppl["carol"]["invited_by"] == "bob" and ppl["bob"]["invited"] == 1 and ppl["carol"]["device"]

    # nothing secret ever reached the logs or the console
    out = capsys.readouterr()
    logs = caplog.text + out.out + out.err
    for secret in (p["wg"]["private_key"], home["wg"]["private_key"], p["login"]["claim"], home["login"]["invite"]):
        assert secret not in logs


async def test_expired_invite(cli_, aiohttp_client):
    app = cli_.server.app
    await signup(cli_, "host")
    await add_slots(cli_, 4)
    j = await (await cli_.post("/api/invites", json={"name": "dan"})).json()
    p = invitecode.decode(code_of(j["link"]))
    db = app[DB_KEY]
    db.conn.execute("UPDATE invite_links SET expires_at=?", (time.time() - 1,))
    friend = await new_client(aiohttp_client, cli_)
    r = await friend.post("/api/invite/claim", json={"claim": p["login"]["claim"]})
    assert r.status == 410 and (await r.json())["error"] == "This invite has expired. Ask host for a new link."
    await invites.sweep(app)
    pool = app[invites.POOL_KEY]
    assert pool.counts()["retired"] == 2 and pool.counts()["invite"] == 0
    assert db.conn.execute("SELECT status FROM invite_links").fetchone()[0] == "expired"
    # the code itself says so too (the app checks before connecting)
    expired = dict(p, expires=time.time() - 5)
    with pytest.raises(invitecode.InviteError, match="This invite has expired. Ask host for a new link."):
        invitecode.decode(invitecode.encode(expired, time.time() - 5))


async def test_unknown_claim_is_rate_limited(cli_, aiohttp_client):
    friend = await new_client(aiohttp_client, cli_)
    codes = []
    for _ in range(45):
        codes.append((await friend.post("/api/invite/claim", json={"claim": "nope"})).status)
    assert codes[0] == 404 and codes[-1] == 429


async def test_approval_flow(cli_, aiohttp_client):
    await signup(cli_, "host")
    await add_slots(cli_, 4)
    assert (await cli_.put("/api/server-settings", json={"invite_approval": True})).status == 200
    bob = await new_client(aiohttp_client, cli_)
    await signup(bob, "bob")
    j = await (await bob.post("/api/invites", json={"name": "erin"})).json()
    assert j["link"] is None and j["invite"]["status"] == "requested"
    host_notes = (await (await cli_.get("/api/notices")).json())["notices"]
    assert any("bob wants to invite erin" in n["text"] for n in host_notes)
    reqs = (await (await cli_.get("/api/host/invites")).json())["invites"]
    assert reqs[0]["status"] == "requested"
    assert (await bob.post(f"/api/host/invites/{reqs[0]['id']}/approve")).status == 403      # not the host
    assert (await cli_.post(f"/api/host/invites/{reqs[0]['id']}/approve")).status == 200
    link = (await (await bob.get(f"/api/invites/{reqs[0]['id']}/link")).json())["link"]
    assert invitecode.decode(code_of(link))["name"] == "erin"
    assert any("approved" in n["text"] for n in (await (await bob.get("/api/notices")).json())["notices"])
    # host invites skip approval
    hj = await (await cli_.post("/api/invites", json={"name": "fay"})).json()
    assert hj["link"]
    # deny
    j2 = await (await bob.post("/api/invites", json={"name": "gus"})).json()
    assert (await cli_.post(f"/api/host/invites/{j2['invite']['id']}/deny")).status == 200
    assert (await cli_.post(f"/api/host/invites/{j2['invite']['id']}/approve")).status == 409


async def test_limits_and_switches(cli_, aiohttp_client):
    await signup(cli_, "host")
    await add_slots(cli_, 10)
    bob = await new_client(aiohttp_client, cli_)
    await signup(bob, "bob")
    assert (await cli_.put("/api/server-settings", json={"max_invites": 1})).status == 200
    assert (await bob.post("/api/invites", json={"name": "h1"})).status == 200
    r = await bob.post("/api/invites", json={"name": "h2"})
    assert r.status == 403 and "all 1" in (await r.json())["error"]
    assert (await cli_.post("/api/invites", json={"name": "h3"})).status == 200          # the host has no limit
    await cli_.put("/api/server-settings", json={"max_invites": 5, "members_can_invite": False})
    r = await bob.post("/api/invites", json={"name": "h4"})
    assert r.status == 403 and "turned off" in (await r.json())["error"]
    assert (await bob.put("/api/server-settings", json={"members_can_invite": True})).status == 403
    for bad in ({"max_invites": -1}, {"invite_hours": 0}, {"invite_hours": 10000}, {"invite_hours": "48"}):
        assert (await cli_.put("/api/server-settings", json=bad)).status == 400
    assert (await cli_.post("/api/invites", json={"name": "bob"})).status == 409             # already a member
    assert (await cli_.post("/api/invites", json={"name": "h1"})).status == 409              # open invite exists
    assert (await cli_.post("/api/invites", json={"name": "no way!"})).status == 400


async def test_cancel_invite_retires_slots(cli_, aiohttp_client):
    await signup(cli_, "host")
    await add_slots(cli_, 4)
    j = await (await cli_.post("/api/invites", json={"name": "ivy"})).json()
    assert (await cli_.post(f"/api/invites/{j['invite']['id']}/cancel")).status == 200
    pool = cli_.server.app[invites.POOL_KEY]
    assert pool.counts()["retired"] == 2
    claim = invitecode.decode(code_of(j["link"]))["login"]["claim"]
    r = await (await new_client(aiohttp_client, cli_)).post("/api/invite/claim", json={"claim": claim})
    assert r.status == 410


async def test_out_of_slots_and_low_notice(cli_, aiohttp_client):
    await signup(cli_, "host")
    bob = await new_client(aiohttp_client, cli_)
    await signup(bob, "bob")
    r = await bob.post("/api/invites", json={"name": "jo"})
    assert r.status == 409 and "out of invite slots" in (await r.json())["error"]
    notes = (await (await cli_.get("/api/notices")).json())["notices"]
    assert any("running low" in n["text"] for n in notes)
    r = await cli_.post("/api/invites", json={"name": "jo"})
    assert r.status == 409 and "Add some" in (await r.json())["error"]
    assert cli_.server.app[DB_KEY].conn.execute("SELECT COUNT(*) FROM invite_links").fetchone()[0] == 0


async def test_remove_refused_at_once_and_invitees(cli_, aiohttp_client, applied):
    app = cli_.server.app
    pool = app[invites.POOL_KEY]
    await signup(cli_, "host")
    await add_slots(cli_, 8)
    n_applied = len(applied)

    async def join(inviter, name):
        j = await (await inviter.post("/api/invites", json={"name": name})).json()
        p = invitecode.decode(code_of(j["link"]))
        c = await new_client(aiohttp_client, cli_)
        home = (await (await c.post("/api/invite/claim", json={"claim": p["login"]["claim"]})).json())["profile"]
        await signup(c, name, home["login"]["invite"])
        return c, home["wg"]["address"].split("/")[0]

    kim, kim_ip = await join(cli_, "kim")
    lou, lou_ip = await join(kim, "lou")
    open_link = (await (await kim.post("/api/invites", json={"name": "max"})).json())["link"]
    ws = await lou.ws_connect("/ws")
    r = await cli_.post("/api/host/remove", json={"name": "kim", "also_invited": True})
    j = await r.json()
    assert r.status == 200 and j["account_removed"] and j["also_removed"] == ["lou"]
    assert (await kim.get("/api/me")).status == 401 and (await lou.get("/api/me")).status == 401
    assert (await ws.receive_json(timeout=2))["type"] == "error"
    assert {kim_ip, lou_ip} <= set(pool.retired_ips())
    assert len(applied) == n_applied                          # no admin prompt for a removal
    claim = invitecode.decode(code_of(open_link))["login"]["claim"]   # kim's open invite died with her
    assert (await (await new_client(aiohttp_client, cli_)).post("/api/invite/claim", json={"claim": claim})).status == 410
    real_peer = server.peer_ip
    server.peer_ip = lambda request: kim_ip
    try:
        assert (await cli_.get("/api/me")).status == 403      # even a valid login, from her address
    finally:
        server.peer_ip = real_peer
    # the next admin moment drops all those peers from the tunnel in one go
    assert (await cli_.post("/api/host/cleanup")).status == 200
    assert len(applied) == n_applied + 1
    assert pool.retired_ips() == {} and pool.counts()["retired"] == 0


async def test_kick_also_retires_slot(cli_, aiohttp_client):
    await signup(cli_, "host")
    await add_slots(cli_, 4)
    j = await (await cli_.post("/api/invites", json={"name": "ned"})).json()
    c = await new_client(aiohttp_client, cli_)
    home = (await (await c.post("/api/invite/claim",
                                json={"claim": invitecode.decode(code_of(j["link"]))["login"]["claim"]})).json())["profile"]
    await signup(c, "ned", home["login"]["invite"])
    assert (await cli_.post("/api/admin/kick", json={"name": "ned"})).status == 200
    assert home["wg"]["address"].split("/")[0] in cli_.server.app[invites.POOL_KEY].retired_ips()
