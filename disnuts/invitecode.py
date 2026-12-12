"""Text invite codes: the same profile a disnuts-NAME.exe carries, as one line of text.

  host:   disnuts invite NAME        -> prints DN2-xxxxxxxx... (send it privately, e.g. by text)
  friend: double-click the generic disnuts.exe, paste the code once

Format DN2 (what hosts make since 1.0.2): "DN2-" + base64url(packed bytes + CRC-32), no padding.
The bytes hold the same secrets and pins as DN1, just packed: the three 32-byte keys (network key,
host key, certificate pin: the full SHA-256, never shortened), the address as 4+1 bytes, the
endpoint as 4+2 bytes, a token or claim as raw bytes; anything derivable is left out (the allowed
network comes from the address, the server URL from the network's first address and port 7787,
keepalive 25 and MTU 1420). See _pack / _unpack for the layout. The CRC catches a code that was
cut short or mistyped. Format DN1 (1.0.0-1.0.1): "DN1-" + base64url(zlib(compact JSON)); still
read, so codes already sent keep working. A code holds the friend's WireGuard key and login: it is never written
to a log, only to the friend's own profile file (%LOCALAPPDATA%\\Disnuts\\profile.json,
readable only by that Windows user, SYSTEM and Administrators).
"""
from __future__ import annotations

import base64
import binascii
import ipaddress
import json
import os
import re
import struct
import subprocess
import time
import zlib
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

PREFIX = "DN1-"
PREFIX2 = "DN2-"
JOIN_URL = "https://edawg69.github.io/disnuts/join#"   # docs/join.html; the code stays in the #fragment
_CODE_RE = re.compile(r"\bDN(\d+)-[A-Za-z0-9_-]+", re.IGNORECASE)


class InviteError(ValueError):
    """A code that can't be used; the message is meant for the friend."""


def _b64key(value, what: str) -> str:
    try:
        raw = base64.b64decode(value, validate=True)
    except (binascii.Error, TypeError, ValueError):
        raw = b""
    if len(raw) != 32:
        raise InviteError(f"This invite code is damaged ({what}). Ask the host for a new one.")
    return value


# ---- encode / decode -------------------------------------------------------------------------
def encode(profile: dict, expires: float | None = None) -> str:
    """profile (from wg.make_profile) -> 'DN2-...'. expires: when the login inside stops working."""
    body = _pack(profile, expires)
    return PREFIX2 + base64.urlsafe_b64encode(body + struct.pack(">I", zlib.crc32(body))).decode().rstrip("=")


def encode_v1(profile: dict, expires: float | None = None) -> str:
    """The older, longer 'DN1-...' form (kept for tests and for reading old codes)."""
    w = profile["wg"]
    c = {"n": profile["name"], "k": w["private_key"], "a": w["address"], "p": w["server_public_key"],
         "e": w["endpoint"], "r": w["allowed_ips"], "s": profile["server_url"], "c": profile["ca_spki"]}
    if w.get("keepalive", 25) != 25:
        c["ka"] = w["keepalive"]
    if w.get("mtu", 1420) != 1420:
        c["m"] = w["mtu"]
    login = profile.get("login") or {}
    if login.get("token"):
        c["t"] = login["token"]
    if login.get("invite"):
        c["i"] = login["invite"]
    if login.get("claim"):
        c["l"] = login["claim"]
    if profile.get("from"):
        c["f"] = profile["from"]
    if expires:
        c["x"] = int(expires)
    raw = zlib.compress(json.dumps(c, separators=(",", ":")).encode(), 9)
    return PREFIX + base64.urlsafe_b64encode(raw).decode().rstrip("=")


def link_for(code: str) -> str:
    """The one-click invite link: a static page that only reads the code from its #fragment."""
    return JOIN_URL + code


def extract(text: str) -> str:
    """Pull the code out of whatever was pasted: whitespace and line breaks (texts get wrapped),
    quotes, a 'here's your code:' before it."""
    t = re.sub(r"\s+", "", text or "")
    m = _CODE_RE.search(t)
    if not m:
        raise InviteError("That isn't an invite code. Copy the whole code the host sent you (it starts with DN2- or DN1-).")
    if m.group(1) not in ("1", "2"):
        raise InviteError("This invite code is for a newer Disnuts. Download the latest disnuts.exe and try again.")
    return m.group(0)


def decode(text: str, now: float | None = None) -> dict:
    """'DN2-...' or 'DN1-...' (pasted text) -> a validated profile, the same shape wg.make_profile builds."""
    code = extract(text)
    body = code[len(PREFIX):]
    if code[2] == "2":
        p, expires = _unpack(_unb64(body))
        return validate(p, expires, now)
    try:
        raw = zlib.decompress(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        c = json.loads(raw)
    except (binascii.Error, ValueError, zlib.error):
        raise InviteError("This invite code is incomplete or mistyped. Copy the whole code again "
                          "(it's one long line starting with DN1-) and paste it.") from None
    if not isinstance(c, dict):
        raise InviteError("This invite code is damaged. Ask the host for a new one.")
    return validate(_expand(c), c.get("x"), now)


def _expand(c: dict) -> dict:
    login = {}
    if c.get("t"):
        login["token"] = c["t"]
    if c.get("i"):
        login["invite"] = c["i"]
    if c.get("l"):
        login["claim"] = c["l"]
    p = {"v": 1, "name": c.get("n"),
         "wg": {"private_key": c.get("k"), "address": c.get("a"), "server_public_key": c.get("p"),
                "endpoint": c.get("e"), "allowed_ips": c.get("r"), "keepalive": c.get("ka", 25),
                "mtu": c.get("m", 1420)},
         "server_url": c.get("s"), "ca_spki": c.get("c"), "login": login}
    if c.get("x"):
        p["expires"] = c["x"]
    if c.get("f"):
        p["from"] = c["f"]
    return p


# ---- DN2: packed bytes ------------------------------------------------------------------------
# body = flags(1) | network key(32) | host key(32) | certificate pin(32) | address: IPv4(4) + prefix(1)
#        | endpoint: kind(1) [4 = IPv4(4), 0 = host text(len 1 + bytes)] + port(2)
#        | logins: count(1), each kind(1) + len(1) + bytes | name: len(1) + bytes
#        | then, by flag: from (len + bytes), expires (u32 seconds), server URL (len + bytes),
#          keepalive + MTU (u16 + u16), allowed networks (count(1), each IPv4(4) + prefix(1))
# code = "DN2-" + base64url(body + CRC-32(body) big-endian), no padding
F_FROM, F_EXPIRES, F_URL, F_TUNING, F_ALLOWED = 1, 2, 4, 8, 16
_F_KNOWN = 31
_LOGIN_KINDS = {"token": 1, "invite": 2, "claim": 3}
_RAW, _PACKED = 0x10, 0x20        # login stored as raw bytes of base64url / as a 5-bit packed invite code
_CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
SERVER_PORT = 7787


def _damaged(what: str = "") -> InviteError:
    if what:
        return InviteError(f"This invite code is damaged ({what}). Ask the host for a new one.")
    return InviteError("This invite code is incomplete or mistyped. Copy the whole code again "
                       "(it's one long line starting with DN2-) and paste it.")


def _unb64(body: str) -> bytes:
    try:
        raw = base64.urlsafe_b64decode(body + "=" * (-len(body) % 4))
    except (binascii.Error, ValueError):
        raise _damaged() from None
    if len(raw) < 5 or zlib.crc32(raw[:-4]) != struct.unpack(">I", raw[-4:])[0]:
        raise _damaged()
    return raw[:-4]


def _lp(b: bytes) -> bytes:
    if len(b) > 255:
        raise ValueError("field too long for an invite code")
    return bytes([len(b)]) + b


def _raw_b64url(text: str) -> bytes | None:
    """The secret's own bytes when text is exactly their unpadded base64url (as token_urlsafe makes)."""
    try:
        raw = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    except (binascii.Error, ValueError):
        return None
    return raw if base64.urlsafe_b64encode(raw).decode().rstrip("=") == text else None


def _pack_code(text: str) -> bytes | None:
    """ABCD-EFGH-JKMN (12 characters of the sign-up alphabet, dashes every 4) -> 8 bytes."""
    if not re.fullmatch(r"[A-Z2-9]{4}-[A-Z2-9]{4}-[A-Z2-9]{4}", text) or any(c not in _CODE_ALPHABET for c in text if c != "-"):
        return None
    n = 0
    for c in text.replace("-", ""):
        n = n * 32 + _CODE_ALPHABET.index(c)
    return n.to_bytes(8, "big")


def _unpack_code(b: bytes) -> str:
    n = int.from_bytes(b, "big")
    out = []
    for _ in range(12):
        n, r = divmod(n, 32)
        if r >= len(_CODE_ALPHABET):
            raise _damaged("login")
        out.append(_CODE_ALPHABET[r])
    if n:
        raise _damaged("login")
    raw = "".join(reversed(out))
    return "-".join(raw[i:i + 4] for i in range(0, 12, 4))


def _default_url(address: str) -> str:
    net = ipaddress.ip_interface(address).network
    return f"https://{next(net.hosts(), net.network_address)}:{SERVER_PORT}"


def _pack(profile: dict, expires) -> bytes:
    w = profile["wg"]
    iface = ipaddress.ip_interface(w["address"])
    if iface.version != 4:
        raise ValueError("DN2 codes carry an IPv4 network address")
    flags = 0
    out = bytearray()
    for k in (w["private_key"], w["server_public_key"], profile["ca_spki"]):
        raw = base64.b64decode(k, validate=True)
        if len(raw) != 32:
            raise ValueError("keys must be 32 bytes")
        out += raw
    out += iface.ip.packed + bytes([iface.network.prefixlen])
    host, _, port = str(w["endpoint"]).rpartition(":")
    try:
        ip = ipaddress.IPv4Address(host)
        out += b"\x04" + ip.packed
    except ValueError:
        out += b"\x00" + _lp(host.encode("ascii"))
    out += struct.pack(">H", int(port))
    login = [(k, v) for k, v in (profile.get("login") or {}).items() if k in _LOGIN_KINDS and v]
    out += bytes([len(login)])
    for k, v in login:
        kind = _LOGIN_KINDS[k]
        raw = _pack_code(v) if k == "invite" else None
        if raw is not None:
            kind |= _PACKED
        else:
            raw = _raw_b64url(v)
            if raw is not None:
                kind |= _RAW
            else:
                raw = v.encode("ascii")
        out += bytes([kind]) + _lp(raw)
    out += _lp(profile["name"].encode("ascii"))
    tail = bytearray()
    if profile.get("from"):
        flags |= F_FROM
        tail += _lp(profile["from"].encode("ascii"))
    if expires:
        flags |= F_EXPIRES
        tail += struct.pack(">I", int(expires))
    if profile["server_url"] != _default_url(w["address"]):
        flags |= F_URL
        tail += _lp(profile["server_url"].encode("ascii"))
    if w.get("keepalive", 25) != 25 or w.get("mtu", 1420) != 1420:
        flags |= F_TUNING
        tail += struct.pack(">HH", int(w.get("keepalive", 25)), int(w.get("mtu", 1420)))
    if list(w["allowed_ips"]) != [str(iface.network)]:
        flags |= F_ALLOWED
        nets = [ipaddress.IPv4Network(n, strict=False) for n in w["allowed_ips"]]
        tail += bytes([len(nets)]) + b"".join(n.network_address.packed + bytes([n.prefixlen]) for n in nets)
    return bytes([flags]) + bytes(out) + bytes(tail)


class _Reader:
    def __init__(self, b: bytes):
        self.b, self.i = b, 0

    def take(self, n: int) -> bytes:
        if self.i + n > len(self.b):
            raise _damaged()
        v = self.b[self.i:self.i + n]
        self.i += n
        return v

    def u8(self) -> int:
        return self.take(1)[0]

    def lp(self) -> bytes:
        return self.take(self.u8())

    def text(self, what: str) -> str:
        try:
            return self.lp().decode("ascii")
        except UnicodeDecodeError:
            raise _damaged(what) from None


def _unpack(b: bytes) -> tuple[dict, int | None]:
    r = _Reader(b)
    flags = r.u8()
    if flags & ~_F_KNOWN:
        raise InviteError("This invite code is for a newer Disnuts. Download the latest disnuts.exe and try again.")
    key, host_key, pin = (base64.b64encode(r.take(32)).decode() for _ in range(3))
    ip, prefix = ipaddress.IPv4Address(r.take(4)), r.u8()
    if prefix > 32:
        raise _damaged("network settings")
    address = f"{ip}/{prefix}"
    kind = r.u8()
    if kind == 4:
        host = str(ipaddress.IPv4Address(r.take(4)))
    elif kind == 0:
        host = r.text("network settings")
    else:
        raise _damaged("network settings")
    endpoint = f"{host}:{struct.unpack('>H', r.take(2))[0]}"
    login = {}
    names = {v: k for k, v in _LOGIN_KINDS.items()}
    for _ in range(r.u8()):
        k = r.u8()
        raw = r.lp()
        if (k & 0x0F) not in names or k & ~0x3F:
            raise _damaged("login")
        if k & _PACKED:
            v = _unpack_code(raw)
        elif k & _RAW:
            v = base64.urlsafe_b64encode(raw).decode().rstrip("=")
        else:
            try:
                v = raw.decode("ascii")
            except UnicodeDecodeError:
                raise _damaged("login") from None
        login[names[k & 0x0F]] = v
    p = {"v": 1, "name": r.text("name"),
         "wg": {"private_key": key, "address": address, "server_public_key": host_key, "endpoint": endpoint,
                "allowed_ips": [str(ipaddress.ip_interface(address).network)], "keepalive": 25, "mtu": 1420},
         "server_url": _default_url(address), "ca_spki": pin, "login": login}
    expires = None
    if flags & F_FROM:
        p["from"] = r.text("name")
    if flags & F_EXPIRES:
        expires = struct.unpack(">I", r.take(4))[0]
        p["expires"] = expires
    if flags & F_URL:
        p["server_url"] = r.text("server address")
    if flags & F_TUNING:
        p["wg"]["keepalive"], p["wg"]["mtu"] = struct.unpack(">HH", r.take(4))
    if flags & F_ALLOWED:
        nets = []
        for _ in range(r.u8()):
            a, n = ipaddress.IPv4Address(r.take(4)), r.u8()
            if n > 32:
                raise _damaged("network settings")
            nets.append(str(ipaddress.IPv4Network(f"{a}/{n}", strict=False)))
        p["wg"]["allowed_ips"] = nets
    if r.i != len(b):
        raise _damaged()
    return p, expires


def validate(p: dict, expires=None, now: float | None = None) -> dict:
    from .wg import NAME_RE
    bad = "This invite code is damaged ({}). Ask the host for a new one."
    if not isinstance(p.get("name"), str) or not NAME_RE.match(p["name"]):
        raise InviteError(bad.format("name"))
    w = p.get("wg") or {}
    _b64key(w.get("private_key"), "network key")
    _b64key(w.get("server_public_key"), "host key")
    _b64key(p.get("ca_spki"), "certificate pin")
    try:
        ipaddress.ip_interface(w["address"])
        if not w["allowed_ips"] or not isinstance(w["allowed_ips"], list):
            raise ValueError
        for n in w["allowed_ips"]:
            ipaddress.ip_network(n, strict=False)
        host, _, port = str(w["endpoint"]).rpartition(":")
        if not host or not (0 < int(port) < 65536):
            raise ValueError
        int(w["keepalive"]), int(w["mtu"])
    except (KeyError, TypeError, ValueError):
        raise InviteError(bad.format("network settings")) from None
    u = urlsplit(p.get("server_url") or "")
    if u.scheme != "https" or not u.hostname:
        raise InviteError(bad.format("server address"))
    login = p.get("login") or {}
    if not any(isinstance(login.get(k), str) and login[k] for k in ("token", "invite", "claim")):
        raise InviteError(bad.format("login"))
    who = p.get("from")
    if who is not None and (not isinstance(who, str) or not NAME_RE.match(who)):
        raise InviteError(bad.format("name"))
    if expires:
        try:
            exp = float(expires)
        except (TypeError, ValueError):
            raise InviteError(bad.format("expiry")) from None
        if exp < (now if now is not None else time.time()):
            if who:
                raise InviteError(f"This invite has expired. Ask {who} for a new link.")
            raise InviteError(f"This invite code expired on {datetime.fromtimestamp(exp):%b %d at %H:%M}. "
                              "Ask the host for a new one.")
    return p


# ---- the saved profile (generic exe) ----------------------------------------------------------
def saved_profile_path() -> Path:
    from .connect import local_dir
    return local_dir() / "profile.json"


def make_private(path: Path):
    """Only this user (plus SYSTEM and Administrators, who can read everything anyway) may open it."""
    if os.name != "nt":
        os.chmod(path, 0o600)
        return
    user = os.environ.get("USERNAME", "")
    domain = os.environ.get("USERDOMAIN", "")
    who = f"{domain}\\{user}" if domain else user
    if not user:
        return
    subprocess.run(["icacls", str(path), "/inheritance:r", "/grant:r", f"{who}:F",
                    "*S-1-5-18:F", "*S-1-5-32-544:F"],
                   capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def save_profile(profile: dict, path: Path | None = None) -> Path:
    path = Path(path) if path else saved_profile_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    if tmp.exists():
        tmp.unlink()
    # create empty, lock it down, then write the secret into it
    tmp.write_bytes(b"")
    make_private(tmp)
    tmp.write_text(json.dumps(profile, indent=1), encoding="utf-8")
    os.replace(tmp, path)
    return path


def load_saved_profile(path: Path | None = None) -> dict | None:
    path = Path(path) if path else saved_profile_path()
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


# ---- clipboard (Windows) ---------------------------------------------------------------------
def copy_to_clipboard(text: str) -> bool:
    if os.name != "nt":
        return False
    try:
        r = subprocess.run(["clip.exe"], input=text.encode("ascii"), capture_output=True,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=10)
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def read_clipboard() -> str:
    if os.name != "nt":
        return ""
    import ctypes
    from ctypes import wintypes
    u32, k32 = ctypes.windll.user32, ctypes.windll.kernel32
    u32.GetClipboardData.restype = wintypes.HANDLE
    k32.GlobalLock.argtypes = [wintypes.HANDLE]
    k32.GlobalLock.restype = ctypes.c_void_p
    k32.GlobalUnlock.argtypes = [wintypes.HANDLE]
    if not u32.OpenClipboard(None):
        return ""
    try:
        h = u32.GetClipboardData(13)   # CF_UNICODETEXT
        if not h:
            return ""
        ptr = k32.GlobalLock(h)
        if not ptr:
            return ""
        try:
            return ctypes.wstring_at(ptr)
        finally:
            k32.GlobalUnlock(h)
    finally:
        u32.CloseClipboard()


# ---- first run of the generic exe --------------------------------------------------------------
def first_run(ask=input, say=print, clipboard=read_clipboard, path: Path | None = None) -> dict | None:
    """Ask for the invite code until a good one is pasted; save it. None = the person skipped it."""
    say("")
    say("=== Welcome to Disnuts ===")
    say("")
    say("Paste the invite the host sent you (right-click or Ctrl+V), then press Enter.")
    say("That's the link or long DN2- code, or the server address plus a short code like ABCD-EFGH-JKMN.")
    say("If it's already copied, just press Enter.")
    say("(Type 'menu' instead for the text menu, if you're hosting or joining another way.)")
    while True:
        say("")
        try:
            text = ask("Invite code: ").strip()
        except EOFError:
            return None
        if text.lower() in ("menu", "m", "q", "quit", "exit"):
            return None
        if not text:
            try:
                text = clipboard() or ""
            except Exception:
                text = ""
            if not text.strip():
                say("Nothing pasted, and nothing is copied. Copy the code from your text, then try again.")
                continue
        try:
            from .joinparse import profile_from_text
            profile = profile_from_text(text)
        except InviteError as e:
            say(str(e))
            continue
        where = save_profile(profile, path)
        say(f"Invite OK{': you are ' + profile['name'] if profile.get('name') else ''}. Saved for next time in {where.parent}.")
        if profile.get("note"):
            say(profile["note"])
        return profile
