#!/usr/bin/python3 -I
"""Disnuts private network on a Debian/Ubuntu host: the small root-only part.

The Disnuts server runs as the unprivileged `disnuts` user and keeps its WireGuard settings in
/var/lib/disnuts/wireguard/disnuts.conf (keys, people, invite slots; the same file format the
Windows host uses). Changing a live WireGuard interface needs root, so this script, run by
systemd as root, is the only thing that touches the network:

  disnuts-wg.py up      create the "disnuts" interface, give it the address from
                        /etc/disnuts/wg.env and load the peers (disnuts-wg.service, at boot)
  disnuts-wg.py sync    load the peers again after Disnuts changed the file, without dropping
                        anyone (disnuts-wg-apply.path runs this whenever the file changes)
  disnuts-wg.py down    remove the interface

It is deliberately narrow:
  * Only WireGuard keys reach `wg` (PrivateKey, ListenPort, PublicKey, AllowedIPs,
    PersistentKeepalive). Address, DNS, PostUp and every other line are ignored, so nothing in
    the Disnuts-owned file can run a command, change DNS or touch port 53 (Pi-hole keeps it).
  * The interface address and network come from /etc/disnuts/wg.env (root-owned, written by
    setup.sh), never from the Disnuts-owned file. Peers may only claim addresses inside that
    network, so no peer can route anything else through this machine.
  * The file is opened without following links and must be a regular file owned by the
    disnuts user.
It writes the SHA-256 of the file it applied to /run/disnuts-wg/applied so Disnuts can tell
when a change is live. Python standard library only.
"""
from __future__ import annotations

import hashlib
import ipaddress
import os
import pwd
import stat
import subprocess
import sys
import tempfile

ENV_FILE = "/etc/disnuts/wg.env"
RUN_DIR = "/run/disnuts-wg"
WG_KEYS = {"interface": {"privatekey", "listenport"},
           "peer": {"publickey", "allowedips", "persistentkeepalive"}}


def die(msg: str):
    print(f"disnuts-wg: {msg}", file=sys.stderr)
    raise SystemExit(1)


def read_env() -> dict:
    env = {}
    try:
        with open(ENV_FILE, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    env[k.strip()] = v.strip().strip('"')
    except OSError as e:
        die(f"can't read {ENV_FILE} ({e}); run setup.sh again")
    for k in ("WG_IF", "WG_ADDRESS", "WG_CONF", "WG_OWNER"):
        if not env.get(k):
            die(f"{ENV_FILE} has no {k}; run setup.sh again")
    return env


def read_conf(path: str, owner: str) -> bytes:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0))
    except OSError as e:
        die(f"can't open {path} ({e})")
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode):
            die(f"{path} is not a regular file")
        if st.st_uid != pwd.getpwnam(owner).pw_uid:
            die(f"{path} is not owned by {owner}")
        if st.st_size > 1 << 20:
            die(f"{path} is too big")
        return f.read()


def strip(text: str, network: ipaddress.IPv4Network) -> str:
    """Only WireGuard keys; peers' AllowedIPs limited to addresses inside the Disnuts network."""
    out, section = [], None
    for raw in text.splitlines():
        s = raw.strip()
        if not s or s.startswith("#"):
            continue
        if s.startswith("[") and s.endswith("]"):
            section = s[1:-1].strip().lower()
            if section in WG_KEYS:
                out.append(f"[{section.capitalize()}]")
            continue
        if section not in WG_KEYS or "=" not in s:
            continue
        k, v = (x.strip() for x in s.split("=", 1))
        if k.lower() not in WG_KEYS[section]:
            continue
        if k.lower() == "allowedips":
            keep = []
            for a in v.split(","):
                try:
                    n = ipaddress.ip_network(a.strip(), strict=False)
                except ValueError:
                    continue
                if n.version == 4 and n.subnet_of(network):
                    keep.append(str(n))
            if not keep:
                continue
            v = ", ".join(keep)
        out.append(f"{k} = {v}")
    return "\n".join(out) + "\n"


def run(*cmd: str, check: bool = True) -> subprocess.CompletedProcess:
    r = subprocess.run(list(cmd), capture_output=True, text=True)
    if check and r.returncode:
        die(f"{' '.join(cmd)} failed: {(r.stderr or r.stdout).strip()}")
    return r


def link_exists(name: str) -> bool:
    return run("ip", "link", "show", "dev", name, check=False).returncode == 0


def sync(env: dict):
    itf = ipaddress.ip_interface(env["WG_ADDRESS"])
    data = read_conf(env["WG_CONF"], env["WG_OWNER"])
    stripped = strip(data.decode("utf-8", "replace"), itf.network)
    os.makedirs(RUN_DIR, mode=0o755, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=RUN_DIR, suffix=".conf")
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(stripped)
        run("wg", "syncconf", env["WG_IF"], tmp)
    finally:
        os.unlink(tmp)
    stamp = os.path.join(RUN_DIR, "applied")
    with open(stamp + ".tmp", "w", encoding="ascii") as f:
        f.write(hashlib.sha256(data).hexdigest() + "\n")
    os.chmod(stamp + ".tmp", 0o644)
    os.replace(stamp + ".tmp", stamp)


def up(env: dict):
    name = env["WG_IF"]
    if not link_exists(name):
        r = run("ip", "link", "add", "dev", name, "type", "wireguard", check=False)
        if r.returncode:
            run("modprobe", "wireguard", check=False)
            run("ip", "link", "add", "dev", name, "type", "wireguard")
    run("ip", "address", "replace", env["WG_ADDRESS"], "dev", name)
    run("ip", "link", "set", "mtu", env.get("WG_MTU", "1420"), "up", "dev", name)
    sync(env)
    print(f"disnuts-wg: {name} is up at {env['WG_ADDRESS']}")


def down(env: dict):
    if link_exists(env["WG_IF"]):
        run("ip", "link", "del", "dev", env["WG_IF"])
    try:
        os.unlink(os.path.join(RUN_DIR, "applied"))
    except OSError:
        pass


def main(argv):
    if len(argv) != 2 or argv[1] not in ("up", "sync", "down"):
        die("usage: disnuts-wg.py up|sync|down")
    if os.geteuid() != 0:
        die("run as root (systemd does this)")
    env = read_env()
    {"up": up, "sync": sync, "down": down}[argv[1]](env)


if __name__ == "__main__":
    main(sys.argv)
