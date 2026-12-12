"""Invite slots: WireGuard peers the host registers ahead of time, so anyone can invite a friend
without the host's PC asking for admin.

The host clicks "Add 5 invite slots" once (one UAC prompt): Disnuts makes 5 fresh WireGuard
key pairs, adds them as [Peer] blocks to the host .conf and applies the .conf to the running
tunnel. From then on handing a slot to a friend is pure bookkeeping on the server.

Every invite uses two slots:
  * the "link" slot, whose private key travels inside the invite link (DN1 code), and
  * the "home" slot, reserved for the friend. On the friend's first start their app claims the
    invite over the tunnel; the server hands back the home slot's profile, the app swaps to it,
    and the link slot is retired at once. So a link works exactly once: a second person with the
    same link only has a retired key.

Retired slots are refused by the Disnuts server immediately (their tunnel address is blocked
in the server's request filter) and their [Peer] blocks are removed from the .conf the next
time the host's PC applies a network change (adding slots, "Clean up now", an old-style
invite or removal): that needs admin, so it is batched instead of prompting on every removal.

State lives in <conf folder>/slots.json, next to devices.json. It holds private keys, so it is
written readable only by the host's Windows user (plus SYSTEM and Administrators), and nothing
from it is ever logged. States:
  free     registered and live, nobody has it
  invite   inside an invite link (link slot) or reserved for an invited friend (home slot)
  member   a person's own device key
  retired  refused now; its peer is removed at the next admin moment
"""
from __future__ import annotations

import json
import os
import secrets
import threading
import time
from pathlib import Path

from . import wg as wgmod

MAX_ADD = 50                 # at most this many slots per click
LOW_SLOTS = 4                # the host app offers a refill at or below this many free slots (2 invites)
SLOT_TAG = "# disnuts-slot: "


class SlotError(Exception):
    """A message for the person who clicked."""


class SlotPool:
    def __init__(self, conf: Path):
        self.conf = Path(conf)
        self.path = self.conf.parent / "slots.json"
        self._lock = threading.RLock()
        self._mtime = None
        self._checked = 0.0
        self.data = {"slots": {}}
        self.reload(force=True)

    # ---- file --------------------------------------------------------------------------------
    def reload(self, force: bool = False):
        """Pick up changes another process made (e.g. `disnuts add-slots`), checking at most once a second."""
        now = time.monotonic()
        if not force and now - self._checked < 1.0:
            return
        with self._lock:
            self._checked = now
            try:
                m = self.path.stat().st_mtime_ns
            except OSError:
                m = None
            if not force and m == self._mtime:
                return
            self._mtime = m
            data = {"slots": {}}
            if m is not None:
                try:
                    data = json.loads(self.path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    data = {"slots": {}}
            data.setdefault("slots", {})
            self.data = data

    def save(self):
        from .invitecode import make_private
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            if tmp.exists():
                tmp.unlink()
            tmp.write_bytes(b"")
            make_private(tmp)
            tmp.write_text(json.dumps(self.data, indent=1), encoding="utf-8")
            os.replace(tmp, self.path)
            try:
                self._mtime = self.path.stat().st_mtime_ns
            except OSError:
                self._mtime = None

    @property
    def slots(self) -> dict:
        return self.data["slots"]

    def available(self) -> bool:
        return self.conf.exists()

    # ---- reading --------------------------------------------------------------------------------
    def get(self, sid: str) -> dict | None:
        self.reload()
        return self.slots.get(sid)

    def counts(self) -> dict:
        self.reload()
        out = {"free": 0, "invite": 0, "member": 0, "retired": 0, "unapplied": 0}
        for s in self.slots.values():
            if s["state"] == "retired":
                out["retired"] += 1
            elif not s.get("applied"):
                out["unapplied"] += 1
            else:
                out[s["state"]] = out.get(s["state"], 0) + 1
        out["low"] = out["free"] <= LOW_SLOTS
        out["pending_cleanup"] = out["retired"] + len(self.data.get("blocked") or {})
        return out

    def retired_ips(self) -> dict[str, str]:
        """{tunnel address: why} for every retired slot (the server refuses these at once)."""
        self.reload()
        out = dict(self.data.get("blocked") or {})
        out.update({s["ip"]: s.get("why", "retired") for s in self.slots.values() if s["state"] == "retired"})
        return out

    def block_ip(self, ip: str, why: str = "removed"):
        """An old-style device (from `disnuts invite NAME`) was removed: refuse its address until the
        .conf change is applied (then its peer is gone and the address may be reused)."""
        with self._lock:
            self.reload()
            self.data.setdefault("blocked", {})[ip] = why
            self.save()

    def by_ip(self, ip: str) -> dict | None:
        self.reload()
        for s in self.slots.values():
            if s["ip"] == ip:
                return s
        return None

    # ---- changing (bookkeeping only, no admin) ----------------------------------------------------
    def take_free(self, n: int, **tag) -> list[dict]:
        """Mark n live free slots as state "invite" (with tag fields); all or nothing."""
        with self._lock:
            self.reload()
            free = [s for s in self.slots.values() if s["state"] == "free" and s.get("applied")]
            if len(free) < n:
                raise SlotError("no free invite slots")
            free.sort(key=lambda s: (s.get("created", 0), s["id"]))
            got = free[:n]
            for s in got:
                s.update(state="invite", taken=time.time(), **tag)
            self.save()
            return [dict(s) for s in got]

    def set_state(self, sid: str, state: str, **fields) -> dict | None:
        with self._lock:
            self.reload()
            s = self.slots.get(sid)
            if not s:
                return None
            if s["state"] == "retired" and state != "retired":
                raise SlotError("that slot was retired")
            s["state"] = state
            for k, v in fields.items():
                if v is None:
                    s.pop(k, None)
                else:
                    s[k] = v
            if state == "retired":
                s["retired_at"] = time.time()
                s.pop("claim", None)          # the secret is useless now; don't keep it
            self.save()
            return dict(s)

    def retire(self, sid: str | None, why: str = "retired"):
        if sid and self.get(sid):
            self.set_state(sid, "retired", why=why)

    # ---- the host's admin moment (these edit the .conf; the caller then applies it) ---------------
    def _used_ips(self, reg) -> set[str]:
        info = reg.info()
        used = {info["address"]} | {d["ip"] for d in reg.devices.values()} | {s["ip"] for s in self.slots.values()}
        for p in info["peers"]:
            used |= {a.split("/")[0] for a in p["allowed_ips"]}
        return used

    def add(self, reg, n: int) -> list[str]:
        """Write n new peers into the .conf (not yet live: call mark_applied() after applying)."""
        if not 1 <= n <= MAX_ADD:
            raise SlotError(f"add 1 to {MAX_ADD} slots at a time")
        with self._lock:
            self.reload()
            info = reg.info()
            used = self._used_ips(reg)
            text = reg.conf.read_text(encoding="utf-8").rstrip("\n") + "\n"
            new = []
            for _ in range(n):
                ip = wgmod.next_ip(info["network"], used)
                used.add(ip)
                priv, pub = wgmod.gen_keypair()
                sid = secrets.token_hex(4)
                while sid in self.slots:
                    sid = secrets.token_hex(4)
                text += f"\n[Peer]\n{SLOT_TAG}{sid}\nPublicKey = {pub}\nAllowedIPs = {ip}/32\n"
                self.slots[sid] = {"id": sid, "ip": ip, "public_key": pub, "private_key": priv,
                                   "state": "free", "created": time.time(), "applied": False}
                new.append(sid)
            _write_conf(reg.conf, text)
            self.save()
            return new

    def drop_retired_from_conf(self, reg) -> list[str]:
        """Remove every retired slot's [Peer] from the .conf (call mark_applied() after applying)."""
        with self._lock:
            self.reload()
            gone = [s for s in self.slots.values() if s["state"] == "retired"]
            if not gone:
                return []
            text = reg.conf.read_text(encoding="utf-8")
            for s in gone:
                text = wgmod.remove_peer(text, s["public_key"])
                s["removed_from_conf"] = True
            _write_conf(reg.conf, text)
            self.save()
            return [s["id"] for s in gone]

    def mark_applied(self):
        """The .conf is live now: new slots can be handed out, removed retired slots are forgotten."""
        with self._lock:
            self.reload()
            self.data.pop("blocked", None)
            for sid in list(self.slots):
                s = self.slots[sid]
                if s["state"] == "retired" and s.get("removed_from_conf"):
                    del self.slots[sid]
                elif s["state"] != "retired":
                    s["applied"] = True
            self.save()


def _write_conf(conf: Path, text: str):
    import shutil
    shutil.copy2(conf, conf.with_name(conf.name + ".bak"))
    tmp = conf.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, conf)

