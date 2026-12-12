"""Host side of the Disnuts private network (WireGuard): devices, keys and the per-person profile.

The host runs the official WireGuard for Windows tunnel service from a .conf file. Disnuts
adds and removes [Peer] blocks in that file and applies them live with `wg.exe syncconf`
(admin). Everything specific to a host (endpoint, keys, addresses) lives next to that .conf
in devices.json, never in the source code:

  <conf folder>/devices.json
    {"settings": {"conf": ..., "interface": "disnuts", "endpoint": "your.public.ip:51820",
                  "server_url": "https://10.x.y.1:7787"},
     "devices": {"NAME": {"ip": "10.x.y.N", "public_key": ..., "private_key": ..., "added": ...}}}

A profile (what gets baked into someone's disnuts-NAME.exe) holds that person's WireGuard
config, the server address, the pin for the server's HTTPS certificate authority and a login.
"""
from __future__ import annotations

import base64
import hashlib
import ipaddress
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

PROFILE_MAGIC = b"DISNUTS-PROFILE-1"
NAME_RE = re.compile(r"^[A-Za-z0-9_.-]{1,32}$")


# ---- keys ------------------------------------------------------------------------------------
def gen_keypair() -> tuple[str, str]:
    """(private, public) WireGuard keys, base64."""
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
    from cryptography.hazmat.primitives import serialization as s
    k = X25519PrivateKey.generate()
    priv = k.private_bytes(s.Encoding.Raw, s.PrivateFormat.Raw, s.NoEncryption())
    pub = k.public_key().public_bytes(s.Encoding.Raw, s.PublicFormat.Raw)
    return base64.b64encode(priv).decode(), base64.b64encode(pub).decode()


def public_key_of(private_b64: str) -> str:
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
    from cryptography.hazmat.primitives import serialization as s
    k = X25519PrivateKey.from_private_bytes(base64.b64decode(private_b64))
    return base64.b64encode(k.public_key().public_bytes(s.Encoding.Raw, s.PublicFormat.Raw)).decode()


# ---- the host .conf ----------------------------------------------------------------------------
def parse_conf(text: str) -> list[tuple[str, list[tuple[str, str]], list[str]]]:
    """[(section, [(key, value)], raw_lines)] keeping comments, so the file can be rewritten as-is."""
    sections: list = [("", [], [])]
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("[") and s.endswith("]"):
            sections.append((s[1:-1].strip(), [], [line]))
            continue
        sections[-1][2].append(line)
        if s and not s.startswith("#") and "=" in s:
            k, v = s.split("=", 1)
            sections[-1][1].append((k.strip(), v.strip()))
    return sections


def _get(pairs, key):
    for k, v in pairs:
        if k.lower() == key.lower():
            return v
    return None


def conf_info(text: str) -> dict:
    """Server address/network and the peers' public keys and allowed IPs."""
    info = {"address": None, "network": None, "peers": []}
    for name, pairs, _ in parse_conf(text):
        if name.lower() == "interface":
            addr = _get(pairs, "Address")
            if addr:
                itf = ipaddress.ip_interface(addr.split(",")[0].strip())
                info["address"], info["network"] = str(itf.ip), itf.network
            pk = _get(pairs, "PrivateKey")
            info["public_key"] = public_key_of(pk) if pk else None
            info["listen_port"] = _get(pairs, "ListenPort")
        elif name.lower() == "peer":
            info["peers"].append({"public_key": _get(pairs, "PublicKey"),
                                  "allowed_ips": [a.strip() for a in (_get(pairs, "AllowedIPs") or "").split(",") if a.strip()]})
    return info


def strip_conf(text: str) -> str:
    """What `wg syncconf` accepts (the same as `wg-quick strip`): no Address/DNS/MTU/... lines."""
    wg_keys = {"interface": {"privatekey", "listenport", "fwmark"},
               "peer": {"publickey", "presharedkey", "allowedips", "endpoint", "persistentkeepalive"}}
    out = []
    for name, pairs, _ in parse_conf(text):
        allowed = wg_keys.get(name.lower())
        if allowed is None:
            continue
        out.append(f"[{name}]")
        out += [f"{k} = {v}" for k, v in pairs if k.lower() in allowed]
        out.append("")
    return "\n".join(out)


def peer_block(name: str, public_key: str, ip: str) -> str:
    return f"\n[Peer]\n# disnuts-device: {name}\nPublicKey = {public_key}\nAllowedIPs = {ip}/32\n"


def remove_peer(text: str, public_key: str) -> str:
    keep = []
    for name, pairs, raw in parse_conf(text):
        if name.lower() == "peer" and _get(pairs, "PublicKey") == public_key:
            continue
        keep.append("\n".join(raw))
    return "\n".join(k for k in keep if k is not None).rstrip("\n") + "\n"


def next_ip(network: ipaddress.IPv4Network, used: set[str]) -> str:
    for host in network.hosts():
        if str(host) not in used:
            return str(host)
    raise SystemExit(f"No free addresses left in {network}.")


# ---- the registry next to the conf --------------------------------------------------------------
def default_conf_path() -> Path:
    env = os.environ.get("DISNUTS_WG_CONF")
    if env:
        return Path(env)
    if os.name != "nt":
        # Debian/Ubuntu host: next to the server's data (/var/lib/disnuts/wireguard/disnuts.conf for
        # the service); deploy/disnuts-wg.py, run by systemd as root, loads it into the interface.
        from .config import home
        return home() / "wireguard" / "disnuts.conf"
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "Programs" / "Disnuts" / "wireguard" / "disnuts.conf"


class Registry:
    def __init__(self, conf: Path):
        self.conf = Path(conf)
        self.path = self.conf.parent / "devices.json"
        self.data = {"settings": {}, "devices": {}}
        if self.path.exists():
            self.data = json.loads(self.path.read_text(encoding="utf-8"))
        self.data.setdefault("settings", {})
        self.data.setdefault("devices", {})

    @property
    def settings(self) -> dict:
        return self.data["settings"]

    @property
    def devices(self) -> dict:
        return self.data["devices"]

    def save(self):
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)

    def info(self) -> dict:
        if not self.conf.exists():
            raise SystemExit(f"WireGuard config not found: {self.conf} (use --conf)")
        info = conf_info(self.conf.read_text(encoding="utf-8"))
        if not info["network"]:
            raise SystemExit(f"{self.conf} has no Address line in [Interface].")
        return info

    def add(self, name: str) -> dict:
        if not NAME_RE.match(name):
            raise SystemExit("Device names: letters, digits, _ . - (up to 32).")
        key = name.lower()
        if key in self.devices:
            return self.devices[key]
        info = self.info()
        used = {info["address"]} | {d["ip"] for d in self.devices.values()}
        for p in info["peers"]:
            used |= {a.split("/")[0] for a in p["allowed_ips"]}
        ip = next_ip(info["network"], used)
        priv, pub = gen_keypair()
        text = self.conf.read_text(encoding="utf-8")
        backup = self.conf.with_name(self.conf.name + ".bak")
        shutil.copy2(self.conf, backup)
        self.conf.write_text(text.rstrip("\n") + "\n" + peer_block(name, pub, ip), encoding="utf-8")
        dev = {"name": name, "ip": ip, "public_key": pub, "private_key": priv, "added": int(time.time())}
        self.devices[key] = dev
        self.save()
        return dev

    def remove(self, name: str) -> dict | None:
        dev = self.devices.pop(name.lower(), None)
        if not dev:
            return None
        text = self.conf.read_text(encoding="utf-8")
        shutil.copy2(self.conf, self.conf.with_name(self.conf.name + ".bak"))
        self.conf.write_text(remove_peer(text, dev["public_key"]), encoding="utf-8")
        self.save()
        return dev


# ---- applying the conf to the running tunnel ---------------------------------------------------
def wg_exe() -> Path:
    for base in (os.environ.get("ProgramFiles", r"C:\Program Files"), os.environ.get("ProgramW6432", "")):
        p = Path(base) / "WireGuard" / "wg.exe"
        if base and p.exists():
            return p
    found = shutil.which("wg")
    if found:
        return Path(found)
    raise SystemExit("wg.exe not found: install WireGuard for Windows on the host.")


def applied_stamp() -> Path:
    """Linux host: deploy/disnuts-wg.py writes the SHA-256 of the .conf it loaded here."""
    return Path(os.environ.get("DISNUTS_WG_APPLIED") or "/run/disnuts-wg/applied")


def apply_via_helper(conf: Path, wait: float = 20.0, poll: float = 0.25):
    """Linux host: the root helper (systemd path unit) applies the .conf whenever it changes; wait
    until it has loaded exactly this file. The Disnuts user itself never needs root."""
    stamp = applied_stamp()
    if not stamp.parent.exists():
        raise SystemExit("The Disnuts network service isn't installed on this machine "
                         "(run setup.sh or deploy/install-debian.sh as root).")
    deadline = time.monotonic() + wait
    while True:
        want = hashlib.sha256(Path(conf).read_bytes()).hexdigest()
        try:
            got = stamp.read_text(encoding="ascii").strip()
        except OSError:
            got = ""
        if got == want:
            return
        if time.monotonic() > deadline:
            raise SystemExit("The change is saved but the private network hasn't picked it up yet. "
                             "Check: systemctl status disnuts-wg disnuts-wg-apply")
        time.sleep(poll)


def apply_conf(conf: Path, interface: str):
    """Push the .conf's keys and peers to the running tunnel without dropping anyone. Needs admin
    on Windows; on a Linux host the root helper does it (apply_via_helper)."""
    if os.name != "nt":
        apply_via_helper(conf)
        return
    stripped = strip_conf(Path(conf).read_text(encoding="utf-8"))
    fd, tmp = tempfile.mkstemp(suffix=".conf")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(stripped)
        r = subprocess.run([str(wg_exe()), "syncconf", interface, tmp], capture_output=True, text=True)
    finally:
        os.unlink(tmp)
    if r.returncode:
        raise SystemExit(f"wg syncconf failed: {(r.stderr or r.stdout).strip()}")


# ---- per-person profile ---------------------------------------------------------------------------
def spki_sha256_b64(cert_pem: bytes) -> str:
    """Chrome's --ignore-certificate-errors-spki-list format: base64(sha256(SubjectPublicKeyInfo))."""
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization as s
    cert = x509.load_pem_x509_certificate(cert_pem)
    der = cert.public_key().public_bytes(s.Encoding.DER, s.PublicFormat.SubjectPublicKeyInfo)
    return base64.b64encode(hashlib.sha256(der).digest()).decode()


def make_profile(dev: dict, info: dict, settings: dict, ca_pem: bytes, login: dict) -> dict:
    net = info["network"]
    return {
        "v": 1,
        "name": dev["name"],
        "wg": {"private_key": dev["private_key"],
               "address": f"{dev['ip']}/{net.prefixlen}",
               "server_public_key": info["public_key"],
               "endpoint": settings["endpoint"],
               "allowed_ips": [str(net)],
               "keepalive": 25,
               "mtu": 1420},
        "server_url": settings["server_url"],
        "ca_spki": spki_sha256_b64(ca_pem),
        "login": login,
    }


def embed_profile(exe_in: Path, exe_out: Path, profile: dict):
    """Copy the exe and append the profile after it (the exe ignores trailing data)."""
    data = json.dumps(profile, separators=(",", ":")).encode()
    with open(exe_in, "rb") as src, open(exe_out, "wb") as dst:
        shutil.copyfileobj(src, dst)
        dst.write(data + len(data).to_bytes(8, "little") + PROFILE_MAGIC)


def read_embedded_profile(exe: Path) -> dict | None:
    try:
        with open(exe, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            tail = len(PROFILE_MAGIC) + 8
            if size < tail:
                return None
            f.seek(size - tail)
            t = f.read(tail)
            if t[8:] != PROFILE_MAGIC:
                return None
            n = int.from_bytes(t[:8], "little")
            if n <= 0 or n > size - tail:
                return None
            f.seek(size - tail - n)
            return json.loads(f.read(n))
    except (OSError, ValueError):
        return None
