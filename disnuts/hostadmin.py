"""Host tools inside the app: invite a friend, list people, remove someone. No command line needed.

Two locks on every action that changes the private network:
  * the account must be the host (users.is_admin: the first account, the one that made the server);
  * the request must come from the host PC itself (loopback or one of this machine's own
    addresses, e.g. its WireGuard address). A friend's account, even a stolen host password
    used from another PC, can never make the host PC change its network or show a UAC prompt.
Inviting does exactly what `disnuts invite NAME` does (add the device if new, apply it to the
running tunnel with one UAC prompt on the host's screen, print the code). Codes are returned
to the host's window once and never logged or stored beyond what `disnuts invite` stores.
"""
from __future__ import annotations

import argparse
import asyncio
import ipaddress

from aiohttp import web

LOCK_KEY = web.AppKey("host_admin_lock", asyncio.Lock)
NOT_HOST_PC = ("Inviting and removing people changes the private network on the host PC, so it only works "
               "in Disnuts on the host PC itself.")


class HostError(Exception):
    pass


# ---- who may ----------------------------------------------------------------------------------
def host_addresses() -> set[str]:
    """Every address that means "this machine": loopback, its own interface addresses, its VPN address."""
    from .tls import local_names
    out = {"127.0.0.1", "::1"} | {n for n in local_names() if _is_ip(n)}
    try:
        out.add(_registry().info()["address"])
    except BaseException:
        pass
    return out


def _is_ip(s: str) -> bool:
    try:
        ipaddress.ip_address(s)
        return True
    except ValueError:
        return False


def from_host_pc(remote: str | None, addresses: set[str] | None = None) -> bool:
    """remote = the TCP peer address (never a header: X-Forwarded-For etc. are ignored on purpose)."""
    ip = (remote or "").split("%")[0]
    if ip.startswith("::ffff:"):
        ip = ip[7:]
    if not _is_ip(ip):
        return False
    if ipaddress.ip_address(ip).is_loopback:
        return True
    return ip in (addresses if addresses is not None else host_addresses())


def _user(request):
    from .server import USER_KEY
    return request[USER_KEY]


def _require_host(request, on_host_pc: bool = True):
    u = _user(request)
    if not u["is_admin"]:
        raise web.HTTPForbidden(text='{"error": "host only"}', content_type="application/json")
    if on_host_pc and not from_host_pc(request.remote):
        raise web.HTTPForbidden(text='{"error": "' + NOT_HOST_PC + '"}', content_type="application/json")
    return u


# ---- the actual work (same code paths as the CLI; patched in tests) ---------------------------
def _ns(name: str = "") -> argparse.Namespace:
    return argparse.Namespace(name=name, conf=None, invite_days=2, endpoint=None, server_url=None,
                              interface=None, no_apply=False, no_clipboard=True)


def _registry():
    from .cli import _registry as reg_of
    reg = reg_of(_ns())
    if not reg.conf.exists():
        raise HostError("There's no private network on this PC yet, so Disnuts can't invite people from here.")
    return reg


def _call(fn, *a):
    """Run a CLI helper; its SystemExit messages become plain errors for the host's window."""
    try:
        return fn(*a)
    except SystemExit as e:
        raise HostError(str(e.code) if e.code not in (None, 0, 1) else "That didn't work.")


def apply_pending(pool, reg=None) -> bool:
    """The host's "admin moment": drop retired slots' peers from the .conf, then apply the .conf to the
    running tunnel (one UAC prompt unless already admin). Everything queued goes in one go."""
    from .cli import _apply_or_elevate
    reg = reg or _registry()
    if pool is not None:
        pool.drop_retired_from_conf(reg)
    ok = bool(_call(_apply_or_elevate, reg))
    if ok and pool is not None:
        pool.mark_applied()
    return ok


def do_add_slots(pool, n: int) -> dict:
    """Register n invite slots and apply (with any queued removals): one UAC prompt."""
    from .slots import SlotError
    reg = _registry()
    try:
        pool.add(reg, n)
    except SlotError as e:
        raise HostError(str(e))
    applied = apply_pending(pool, reg)
    return {"added": n, "applied": applied, "slots": pool.counts()}


def do_cleanup(pool) -> dict:
    return {"applied": apply_pending(pool), "slots": pool.counts()}


def do_invite(name: str, pool=None) -> dict:
    """Old-style named device (`disnuts invite NAME`): used for "New code" on people who have one."""
    from .cli import _friend_profile
    from .invitecode import encode, link_for
    reg = _registry()
    new = name.lower() not in reg.devices
    applied = True
    if new:
        _call(reg.add, name)
        applied = apply_pending(pool, reg)
    dev, profile, _lines, expires = _call(_friend_profile, _ns(name))
    code = encode(profile, expires)
    return {"name": dev["name"], "ip": dev["ip"], "new": new, "applied": bool(applied),
            "code": code, "link": link_for(code), "expires_at": expires}


def do_remove_device(name: str, pool=None) -> dict:
    """Take an old-style device out of the .conf. No admin prompt: its address is refused by the server
    at once and the tunnel itself drops the peer at the next admin moment (see apply_pending)."""
    reg = _registry()
    dev = _call(reg.remove, name)
    if not dev:
        return {"removed": False, "applied": True}
    if pool is not None:
        pool.block_ip(dev["ip"], "You no longer have access to this Disnuts server.")
    return {"removed": True, "applied": False, "queued": True}


def list_devices() -> list[dict]:
    try:
        reg = _registry()
    except (HostError, SystemExit):
        return []
    return [{"name": d["name"], "ip": d["ip"], "added": d.get("added")} for d in reg.devices.values()]


# ---- endpoints ----------------------------------------------------------------------------------
async def _thread(fn, *a):
    return await asyncio.get_running_loop().run_in_executor(None, fn, *a)


async def _body(request) -> dict:
    try:
        b = await request.json()
    except Exception:
        b = None
    if not isinstance(b, dict):
        raise web.HTTPBadRequest(text='{"error": "expected JSON"}', content_type="application/json")
    return b


async def people(request):
    """GET /api/host/people: accounts + network devices, merged by name (host only; read-only)."""
    from .server import DB_KEY
    _require_host(request, on_host_pc=False)
    from .invites import POOL_KEY
    db, pool = request.app[DB_KEY], request.app[POOL_KEY]
    rows = db.list_users()
    by_id = {u["id"]: u["name"] for u in rows}
    users = {u["name"].lower(): u for u in rows}
    devs = {d["name"].lower(): d for d in await _thread(list_devices)}
    invited = {}
    for u in rows:
        if u["invited_by"]:
            invited[u["invited_by"]] = invited.get(u["invited_by"], 0) + 1
    out = []
    for k in sorted(set(users) | set(devs)):
        u, d = users.get(k), devs.get(k)
        slot = pool.get(u["slot"]) if u and u["slot"] else None
        out.append({"name": (u or d)["name"], "display_name": (u["display_name"] or "") if u else "",
                    "account": bool(u), "is_admin": bool(u and u["is_admin"]),
                    "has_password": bool(u and u["has_password"]), "device": bool(d or slot),
                    "ip": d["ip"] if d else (slot["ip"] if slot else None),
                    "invited_by": by_id.get(u["invited_by"]) if u and u["invited_by"] else None,
                    "invited": invited.get(u["id"], 0) if u else 0})
    return web.json_response({"people": out, "from_host_pc": from_host_pc(request.remote), "network": bool(devs) or pool.available(),
                              "slots": pool.counts() if pool.available() else None, "settings": db.server_settings()})


async def invite(request):
    """POST /api/host/invite {name}: like `disnuts invite NAME`; the code comes back once."""
    from .db import NAME_RE
    _require_host(request)
    name = str((await _body(request)).get("name", "")).strip()
    if not NAME_RE.match(name):
        return web.json_response({"error": "names are 1-24 characters: letters, digits, _ . -"}, status=400)
    async with request.app[LOCK_KEY]:
        try:
            from .invites import POOL_KEY
            res = await _thread(do_invite, name, request.app[POOL_KEY])
        except HostError as e:
            return web.json_response({"error": str(e)}, status=409)
    return web.json_response(res, headers={"Cache-Control": "no-store"})


async def _remove_one(request, name: str, account: bool) -> dict:
    from .invites import POOL_KEY, cancel_open_invites, remove_user_slot
    from .server import DB_KEY, close_user_sockets
    db, pool = request.app[DB_KEY], request.app[POOL_KEY]
    kicked = False
    row = db.user_by_name(name)
    if row:
        remove_user_slot(request.app, row)              # their network key is refused from now on
        cancel_open_invites(request.app, row["id"])     # links they handed out stop working
        if account:
            from .avatars import delete_photo
            delete_photo(request.app, row["id"])
            kicked = db.kick(name)
            await close_user_sockets(request.app, row["id"], "you were removed from this server")
    async with request.app[LOCK_KEY]:
        try:
            res = await _thread(do_remove_device, name, pool)
        except HostError as e:
            res = {"removed": False, "applied": True, "error": str(e)}
    if row and row["slot"]:
        res["removed"] = True
    return {"name": name, "account_removed": kicked, **res}


async def remove_person(request):
    """POST /api/host/remove {name, account, also_invited}: refuse them at once (account deleted,
    logins and network key refused); their network peer is dropped at the next admin moment.
    also_invited=true removes the people they invited the same way."""
    from .server import DB_KEY
    me = _require_host(request)
    body = await _body(request)
    name = str(body.get("name", "")).strip()
    if not name:
        return web.json_response({"error": "who?"}, status=400)
    if name.lower() == me["name"].lower():
        return web.json_response({"error": "you can't remove yourself"}, status=400)
    db = request.app[DB_KEY]
    row = db.user_by_name(name)
    also = []
    if row and body.get("also_invited"):
        also = [r["name"] for r in db.conn.execute("SELECT name FROM users WHERE invited_by=? AND is_admin=0", (row["id"],))]
    res = await _remove_one(request, name, bool(body.get("account", True)))
    if not res["account_removed"] and not res.get("removed"):
        return web.json_response({"error": res.get("error") or "nobody by that name"}, status=404)
    res["also_removed"] = [(await _remove_one(request, n, True))["name"] for n in also]
    return web.json_response(res)


async def add_slots(request):
    """POST /api/host/slots {count}: register invite slots (host account, on the host PC; one UAC prompt)."""
    from .invites import POOL_KEY
    _require_host(request)
    try:
        n = int((await _body(request)).get("count", 5))
    except (TypeError, ValueError):
        n = 0
    async with request.app[LOCK_KEY]:
        try:
            res = await _thread(do_add_slots, request.app[POOL_KEY], n)
        except HostError as e:
            return web.json_response({"error": str(e)}, status=409)
    return web.json_response(res)


async def cleanup(request):
    """POST /api/host/cleanup: apply queued network removals now (one UAC prompt)."""
    from .invites import POOL_KEY
    _require_host(request)
    async with request.app[LOCK_KEY]:
        try:
            res = await _thread(do_cleanup, request.app[POOL_KEY])
        except HostError as e:
            return web.json_response({"error": str(e)}, status=409)
    return web.json_response(res)


def setup(app: web.Application):
    app[LOCK_KEY] = asyncio.Lock()
    app.router.add_get("/api/host/people", people)
    app.router.add_post("/api/host/invite", invite)
    app.router.add_post("/api/host/remove", remove_person)
    app.router.add_post("/api/host/slots", add_slots)
    app.router.add_post("/api/host/cleanup", cleanup)
