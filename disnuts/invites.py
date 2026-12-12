"""Invite links for everyone: a member clicks "Invite a friend", gets a one-click link, done.

How a link works (see slots.py for the network side):
  1. POST /api/invites {name}: two free invite slots are set aside (no admin prompt: the host
     registered them earlier). The link is https://edawg69.github.io/disnuts/join#DN1-..., and
     the DN1 code inside it holds the "link" slot's network key plus a random claim secret.
  2. The friend's Disnuts app starts the tunnel with that key and calls POST /api/invite/claim
     with the secret. The server answers once with the friend's own profile (the "home" slot,
     plus a sign-up ticket), retires the link slot at once and tells the app to swap keys.
     Anyone trying the same link again gets "This invite was already used."
  3. The app opens the sign-up page with the ticket; on sign-up the home slot becomes theirs and
     the inviter gets a notice.

Host settings (server_settings): members_can_invite, invite_approval, max_invites, invite_hours.
Secrets (claim secrets, tickets) are stored only as SHA-256 hashes in the database; the claim
secret is also kept with the slot's key in slots.json (private file) so the inviter can show the
link again. None of it is logged.
"""
from __future__ import annotations

import json
import secrets
import time

from aiohttp import web

from . import db as dbmod
from .slots import SlotError, SlotPool

POOL_KEY = web.AppKey("slot_pool", SlotPool)
STATE_KEY = web.AppKey("invite_state", dict)
OPEN = ("requested", "active", "claimed")
COUNTED = ("requested", "active", "claimed", "used")
REQUEST_DAYS = 7
GONE = "You no longer have access to this Disnuts server."


def err(msg: str, status: int = 400):
    return web.json_response({"error": msg}, status=status)


def _keys():
    from .server import CFG_KEY, DB_KEY, USER_KEY
    return DB_KEY, CFG_KEY, USER_KEY


def pool(app) -> SlotPool:
    return app[POOL_KEY]


def used_msg(inviter: str) -> str:
    return f"This invite was already used. Ask {inviter} for a new link."


def expired_msg(inviter: str) -> str:
    return f"This invite has expired. Ask {inviter} for a new link."


async def notify(app, user_id: int | None, text: str):
    """Save a notice for user_id and show it at once in their open app windows."""
    from .server import SOCKETS_KEY
    DB_KEY, _, _ = _keys()
    if not user_id:
        return
    n = app[DB_KEY].add_notice(user_id, text)
    payload = json.dumps({"type": "notice", "notice": n})
    for c in list(app[SOCKETS_KEY]):
        if c.user_id == user_id and c.watch_all and not c.ws.closed:
            try:
                await c.ws.send_str(payload)
            except Exception:
                pass


def host_id(db) -> int | None:
    r = db.conn.execute("SELECT id FROM users WHERE is_admin=1 ORDER BY id LIMIT 1").fetchone()
    return r[0] if r else None


# ---- building the link ----------------------------------------------------------------------------
def _net(app) -> tuple:
    """(registry info, settings with server_url, CA pem): what every profile needs."""
    from .hostadmin import HostError, _registry
    from .tls import ensure_ca
    DB_KEY, CFG_KEY, _ = _keys()
    reg = _registry()
    info = reg.info()
    s = dict(reg.settings)
    if not s.get("endpoint"):
        raise HostError("The host hasn't set the network's public address yet (disnuts add-device --endpoint).")
    cfg = app[CFG_KEY]
    if not s.get("server_url"):
        s["server_url"] = cfg.public_url or f"https://{info['address']}:{cfg.port}"
    ensure_ca(cfg.tls_dir)
    return info, s, (cfg.tls_dir / "ca.crt").read_bytes()


def slot_profile(app, slot: dict, name: str, login: dict, inviter: str | None = None) -> dict:
    from .wg import make_profile
    info, s, ca = _net(app)
    p = make_profile({"name": name, "ip": slot["ip"], "private_key": slot["private_key"]}, info, s, ca, login)
    if inviter:
        p["from"] = inviter
    return p


def link_of(app, row) -> str:
    from .invitecode import encode, link_for
    slot = pool(app).get(row["link_slot"] or "")
    if not slot or slot["state"] != "invite" or not slot.get("claim"):
        raise LookupError("this invite has no link any more")
    p = slot_profile(app, slot, row["name"], {"claim": slot["claim"]}, row["inviter_name"])
    return link_for(encode(p, row["expires_at"]))


def row_json(r, mine: bool = True) -> dict:
    out = {"id": r["id"], "name": r["name"], "status": r["status"], "inviter": r["inviter_name"],
           "created_at": r["created_at"], "expires_at": r["expires_at"], "used_at": r["used_at"]}
    if r["status"] in ("active", "claimed") and r["expires_at"] < time.time():
        out["status"] = "expired"
    return out


# ---- the steps ----------------------------------------------------------------------------------
def _get(db, iid: int):
    return db.conn.execute("SELECT * FROM invite_links WHERE id=?", (iid,)).fetchone()


async def activate(app, iid: int) -> str:
    """Give invite iid its two slots and a claim secret. Returns the link. Raises SlotError."""
    DB_KEY, _, _ = _keys()
    db = app[DB_KEY]
    row = _get(db, iid)
    claim = secrets.token_urlsafe(24)
    hours = db.server_settings()["invite_hours"]
    _net(app)                                   # no network settings yet: fail before taking slots
    link_slot, home_slot = pool(app).take_free(2, invite=iid)
    pool(app).set_state(link_slot["id"], "invite", role="link", claim=claim)
    pool(app).set_state(home_slot["id"], "invite", role="home")
    db.conn.execute("UPDATE invite_links SET status='active', claim_hash=?, link_slot=?, home_slot=?, expires_at=? "
                    "WHERE id=?", (dbmod.sha(claim), link_slot["id"], home_slot["id"], time.time() + hours * 3600, iid))
    try:
        return link_of(app, _get(db, iid))
    finally:
        if pool(app).counts()["low"]:
            await low_slots_notice(app)


async def low_slots_notice(app):
    """Once per hour at most: tell the host the slots are running low."""
    DB_KEY, _, _ = _keys()
    now, st = time.time(), app[STATE_KEY]
    if now - st.get("low_note", 0) < 3600:
        return
    st["low_note"] = now
    await notify(app, host_id(app[DB_KEY]),
                 "Invite slots are running low. Add more in Settings > People (on the host PC).")


def _retire_invite_slots(app, row, why: str, home_too: bool = True):
    pool(app).retire(row["link_slot"], why)
    if home_too:
        pool(app).retire(row["home_slot"], why)


def remove_user_slot(app, user) -> None:
    if user and user["slot"]:
        pool(app).retire(user["slot"], GONE)


def cancel_open_invites(app, inviter_id: int) -> int:
    DB_KEY, _, _ = _keys()
    db = app[DB_KEY]
    rows = db.conn.execute(f"SELECT * FROM invite_links WHERE inviter_id=? AND status IN {OPEN}", (inviter_id,)).fetchall()
    for r in rows:
        db.conn.execute("UPDATE invite_links SET status='revoked' WHERE id=?", (r["id"],))
        _retire_invite_slots(app, r, expired_msg(r["inviter_name"]))
    return len(rows)


async def sweep(app):
    """Expire old invites (their slots are retired) and lapsed requests."""
    DB_KEY, _, _ = _keys()
    db = app[DB_KEY]
    now = time.time()
    for r in db.conn.execute("SELECT * FROM invite_links WHERE status IN ('active','claimed','requested') AND expires_at<?",
                             (now,)).fetchall():
        db.conn.execute("UPDATE invite_links SET status='expired' WHERE id=?", (r["id"],))
        if r["status"] != "requested":
            _retire_invite_slots(app, r, expired_msg(r["inviter_name"]))


async def on_signup(app, code: str, user_id: int):
    """A sign-up used a ticket from a claimed invite: the home slot is theirs now; tell the inviter."""
    DB_KEY, _, _ = _keys()
    db = app[DB_KEY]
    row = db.conn.execute("SELECT * FROM invite_links WHERE ticket_hash=?", (dbmod.sha(dbmod.normalize_code(code)),)).fetchone()
    if not row or row["status"] != "claimed":
        return
    now = time.time()
    db.conn.execute("UPDATE invite_links SET status='used', used_at=?, used_by=? WHERE id=?", (now, user_id, row["id"]))
    db.conn.execute("UPDATE users SET invited_by=?, slot=? WHERE id=?", (row["inviter_id"], row["home_slot"], user_id))
    try:
        pool(app).set_state(row["home_slot"], "member", user=user_id, invite=None, role=None)
    except SlotError:
        pass
    name = db.user(user_id)["name"]
    await notify(app, row["inviter_id"], f"{name} joined with your invite.")


# ---- endpoints ----------------------------------------------------------------------------------
async def _body(request) -> dict:
    try:
        b = await request.json()
    except Exception:
        b = None
    return b if isinstance(b, dict) else {}


def _mine_or_host(request, row):
    _, _, USER_KEY = _keys()
    u = request[USER_KEY]
    if not row or (row["inviter_id"] != u["id"] and not u["is_admin"]):
        raise web.HTTPNotFound(text='{"error": "no such invite"}', content_type="application/json")
    return u


def _limits(db, u) -> dict:
    st = db.server_settings()
    used = db.conn.execute(f"SELECT COUNT(*) FROM invite_links WHERE inviter_id=? AND status IN {COUNTED}",
                           (u["id"],)).fetchone()[0]
    host = bool(u["is_admin"])
    out = {"is_host": host, "approval": bool(st["invite_approval"]) and not host, "hours": st["invite_hours"],
           "used": used, "limit": None if host else st["max_invites"], "can_invite": True, "reason": ""}
    if not host and not st["members_can_invite"]:
        out.update(can_invite=False, reason="The host has turned off invites from members.")
    elif not host and used >= st["max_invites"]:
        out.update(can_invite=False, reason=f"You've used all {st['max_invites']} of your invites.")
    return out


async def my_invites(request):
    DB_KEY, _, USER_KEY = _keys()
    db, u = request.app[DB_KEY], request[USER_KEY]
    rows = db.conn.execute("SELECT * FROM invite_links WHERE inviter_id=? ORDER BY id DESC LIMIT 50", (u["id"],)).fetchall()
    return web.json_response({"invites": [row_json(r) for r in rows], **_limits(db, u)})


async def create(request):
    """POST /api/invites {name}: a link right away, or a request the host approves first."""
    DB_KEY, _, USER_KEY = _keys()
    db, u = request.app[DB_KEY], request[USER_KEY]
    name = str((await _body(request)).get("name", "")).strip()
    if not dbmod.NAME_RE.match(name):
        return err("Names are 1-24 characters: letters, digits, _ . -")
    lim = _limits(db, u)
    if not lim["can_invite"]:
        return err(lim["reason"], 403)
    if db.conn.execute("SELECT 1 FROM users WHERE name=?", (name,)).fetchone() or db.name_clash(name):
        return err(f"{name} is already on this server.", 409)
    if db.conn.execute(f"SELECT 1 FROM invite_links WHERE name=? COLLATE NOCASE AND status IN {OPEN} AND expires_at>?",
                       (name, time.time())).fetchone():
        return err(f"There's already an open invite for {name}.", 409)
    if not pool(request.app).available():
        return err("This server has no private network set up for invites.", 409)
    now = time.time()
    status = "requested" if lim["approval"] else "pending"
    iid = db.conn.execute("INSERT INTO invite_links(inviter_id, inviter_name, name, status, created_at, expires_at) "
                          "VALUES (?,?,?,?,?,?)", (u["id"], u["name"], name, status, now,
                                                   now + REQUEST_DAYS * 86400)).lastrowid
    if status == "requested":
        await notify(request.app, host_id(db), f"{u['name']} wants to invite {name}. Approve it in Settings > People.")
        return web.json_response({"invite": row_json(_get(db, iid)), "link": None})
    try:
        link = await activate(request.app, iid)
    except SlotError:
        db.conn.execute("DELETE FROM invite_links WHERE id=?", (iid,))
        if u["is_admin"]:
            return err("No free invite slots. Add some in Settings > People (on the host PC).", 409)
        await low_slots_notice(request.app)
        return err("The server is out of invite slots. The host has been told; try again later.", 409)
    except Exception as e:   # no network settings yet, etc.
        db.conn.execute("DELETE FROM invite_links WHERE id=?", (iid,))
        return err(str(e) or "Couldn't make the invite.", 409)
    return web.json_response({"invite": row_json(_get(db, iid)), "link": link}, headers={"Cache-Control": "no-store"})


async def get_link(request):
    DB_KEY, _, USER_KEY = _keys()
    db = request.app[DB_KEY]
    row = _get(db, int(request.match_info["id"]))
    if not row or row["inviter_id"] != request[USER_KEY]["id"]:   # only the inviter sees the link
        return err("no such invite", 404)
    if row["status"] != "active" or row["expires_at"] < time.time():
        return err("This invite can't be shown any more.", 410)
    try:
        link = link_of(request.app, row)
    except (LookupError, Exception) as e:
        return err(str(e), 410)
    return web.json_response({"link": link}, headers={"Cache-Control": "no-store"})


async def cancel(request):
    DB_KEY, _, _ = _keys()
    db = request.app[DB_KEY]
    row = _get(db, int(request.match_info["id"]))
    _mine_or_host(request, row)
    if row["status"] not in OPEN:
        return err("That invite isn't open.", 409)
    db.conn.execute("UPDATE invite_links SET status='revoked' WHERE id=?", (row["id"],))
    _retire_invite_slots(request.app, row, expired_msg(row["inviter_name"]))
    return web.json_response({"ok": True})


async def claim(request):
    """POST /api/invite/claim {claim} (no login: the friend has none yet): the friend's own profile, once."""
    from .auth import LIMITER_KEY
    DB_KEY, _, _ = _keys()
    db, lim = request.app[DB_KEY], request.app[LIMITER_KEY]
    wait = lim.wait_seconds("*claim*")
    if wait:
        return err("Too many tries. Wait a few minutes and open Disnuts again.", 429)
    secret = str((await _body(request)).get("claim", ""))
    row = db.conn.execute("SELECT * FROM invite_links WHERE claim_hash=?", (dbmod.sha(secret),)).fetchone() if secret else None
    if not row:
        lim.failed("*claim*")
        return err("This invite link doesn't work. Ask for a new link.", 404)
    who = row["inviter_name"]
    if row["status"] in ("claimed", "used"):
        return err(used_msg(who), 410)
    if row["status"] != "active" or row["expires_at"] < time.time():
        return err(expired_msg(who), 410)
    p = pool(request.app)
    home = p.get(row["home_slot"] or "")
    if not home or home["state"] != "invite":
        return err(expired_msg(who), 410)
    minutes = max(5.0, (row["expires_at"] - time.time()) / 60)
    ticket, _ = db.create_invite(minutes, groups=6)
    cur = db.conn.execute("UPDATE invite_links SET status='claimed', claimed_at=?, ticket_hash=? WHERE id=? AND status='active'",
                          (time.time(), dbmod.sha(dbmod.normalize_code(ticket)), row["id"]))
    if cur.rowcount != 1:                       # someone else got there first
        return err(used_msg(who), 410)
    p.retire(row["link_slot"], used_msg(who))   # this key is refused from now on
    profile = slot_profile(request.app, home, row["name"], {"invite": ticket}, who)
    return web.json_response({"profile": profile, "name": row["name"], "inviter": who},
                             headers={"Cache-Control": "no-store"})


async def notices(request):
    DB_KEY, _, USER_KEY = _keys()
    return web.json_response({"notices": request.app[DB_KEY].notices(request[USER_KEY]["id"])})


async def notices_seen(request):
    DB_KEY, _, USER_KEY = _keys()
    try:
        upto = int((await _body(request)).get("upto", 0))
    except (TypeError, ValueError):
        return err("bad id")
    request.app[DB_KEY].notices_seen(request[USER_KEY]["id"], upto)
    return web.json_response({"ok": True})


# ---- host ---------------------------------------------------------------------------------------
async def host_invites(request):
    from .hostadmin import _require_host
    DB_KEY, _, _ = _keys()
    _require_host(request, on_host_pc=False)
    rows = request.app[DB_KEY].conn.execute(
        "SELECT * FROM invite_links WHERE status IN ('requested','active','claimed') ORDER BY id DESC LIMIT 200").fetchall()
    return web.json_response({"invites": [row_json(r) for r in rows], "slots": pool(request.app).counts()})


async def approve(request):
    from .hostadmin import _require_host
    DB_KEY, _, _ = _keys()
    _require_host(request, on_host_pc=False)
    db = request.app[DB_KEY]
    row = _get(db, int(request.match_info["id"]))
    if not row or row["status"] != "requested":
        return err("That request isn't waiting any more.", 409)
    try:
        await activate(request.app, row["id"])
    except SlotError:
        return err("No free invite slots. Add some first (on the host PC).", 409)
    except Exception as e:
        return err(str(e) or "Couldn't make the invite.", 409)
    await notify(request.app, row["inviter_id"],
                 f"Your invite for {row['name']} was approved. Get the link under Invite a friend.")
    return web.json_response({"ok": True})


async def deny(request):
    from .hostadmin import _require_host
    DB_KEY, _, _ = _keys()
    _require_host(request, on_host_pc=False)
    db = request.app[DB_KEY]
    row = _get(db, int(request.match_info["id"]))
    if not row or row["status"] != "requested":
        return err("That request isn't waiting any more.", 409)
    db.conn.execute("UPDATE invite_links SET status='denied' WHERE id=?", (row["id"],))
    await notify(request.app, row["inviter_id"], f"The host didn't approve your invite for {row['name']}.")
    return web.json_response({"ok": True})


def setup(app: web.Application):
    from .wg import default_conf_path
    if POOL_KEY not in app:
        app[POOL_KEY] = SlotPool(default_conf_path())
    app[STATE_KEY] = {}
    r = app.router
    r.add_get("/api/invites", my_invites)
    r.add_post("/api/invites", create)
    r.add_get("/api/invites/{id:\\d+}/link", get_link)
    r.add_post("/api/invites/{id:\\d+}/cancel", cancel)
    r.add_post("/api/invite/claim", claim)
    r.add_get("/api/notices", notices)
    r.add_post("/api/notices/seen", notices_seen)
    r.add_get("/api/host/invites", host_invites)
    r.add_post("/api/host/invites/{id:\\d+}/approve", approve)
    r.add_post("/api/host/invites/{id:\\d+}/deny", deny)


PUBLIC = {"/api/invite/claim"}
