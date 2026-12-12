"""Read whatever a friend pastes into the first-run box and turn it into a saved profile.

Two kinds of invite exist, and the paste box takes both:
  * a DN2 invite (or an older DN1 one; from `disnuts invite NAME`, a one-click link, or the app's Invite button): it
    carries the private-network key, the server's address and the pin for its certificate.
  * a plain sign-up code from `disnuts invite` (no name), e.g. ABCD-EFGH-JKMN, plus the server's
    address, for a PC that can already reach the server (same network, or its own VPN). There is
    no network key here, so Disnuts connects straight to that address.

For a plain code, Disnuts fetches the server's own certificate authority once and pins it (the
same pin a DN2 invite carries), so the app window trusts that server and nothing else, and
nobody has to install a certificate by hand.
"""
from __future__ import annotations

import re
import ssl
import urllib.request
from urllib.parse import urlsplit

from .invitecode import InviteError, decode

DEFAULT_PORT = 7787
_CODE = r"[ABCDEFGHJKMNPQRSTUVWXYZ23456789]{4}"
# ABCD-EFGH-JKMN (any case, dashes or spaces) or ABCDEFGHJKLM (capitals only, so a long word isn't taken for one)
CODE_RE = re.compile(rf"(?<![A-Za-z0-9])(?:(?i:{_CODE}[- ]{_CODE}[- ]{_CODE})|{_CODE}{_CODE}{_CODE})(?![A-Za-z0-9])")
URL_RE = re.compile(r"\bhttps?://[^\s/\"'<>]+", re.IGNORECASE)
HOST_RE = re.compile(r"(?<![\w.-])((?:\d{1,3}\.){3}\d{1,3}|\[[0-9a-fA-F:]+\]|[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)(?::(\d{1,5}))?(?![\w.-])")

NOTHING = ("That doesn't look like a Disnuts invite. Copy everything your friend sent you (the link, or the "
           "server address with a short invite like ABCD-EFGH-JKMN) and paste it here.")
CODE_ONLY = ("That's the short invite without the server's address. Paste both together, "
             "for example: https://10.0.0.1:7787 ABCD-EFGH-JKMN")
ADDRESS_ONLY = ("That's only the server's address. Paste the short invite (like ABCD-EFGH-JKMN) with it, "
                "for example: https://10.0.0.1:7787 ABCD-EFGH-JKMN")
TRUST_NOTE = ("Disnuts saved this server's own security certificate and will only trust that one "
              "for it. Nothing was installed on this PC.")


class JoinError(InviteError):
    """A message written for the friend; always shown as is."""


def find_address(text: str, code: str | None = None) -> str | None:
    """https://host:port from a URL or a bare address/name in the text (never the code itself)."""
    m = URL_RE.search(text)
    if m:
        u = urlsplit(m.group(0))
        if u.hostname and "github.io" not in u.hostname:
            host = f"[{u.hostname}]" if ":" in u.hostname else u.hostname
            return f"https://{host}:{u.port or DEFAULT_PORT}"
    rest = text.replace(code, " ") if code else text
    for m in HOST_RE.finditer(rest):
        host, port = m.group(1), m.group(2)
        if re.fullmatch(r"(?:\d{1,3}\.){3}\d{1,3}", host) and any(int(p) > 255 for p in host.split(".")):
            continue
        if host.lower().endswith((".py", ".exe", ".txt")) or "github.io" in host.lower():
            continue
        if port and not 0 < int(port) < 65536:
            continue
        return f"https://{host}:{port or DEFAULT_PORT}"
    return None


def parse(text: str) -> tuple[str, str | None, str | None]:
    """('dn', None, None) | ('plain', address, code). Raises JoinError with a plain message."""
    t = (text or "").strip()
    if not t:
        raise JoinError(NOTHING)
    if re.search(r"DN\d+-[A-Za-z0-9_-]{10,}", re.sub(r"\s+", "", t), re.IGNORECASE):
        return "dn", None, None
    no_addr = HOST_RE.sub(" ", URL_RE.sub(" ", t))       # a port like :7787 is never part of the code
    m = CODE_RE.search(no_addr)
    code = m.group(0) if m else None
    addr = find_address(t, code)
    if code and addr:
        clean = re.sub(r"[^A-Za-z0-9]", "", code).upper()
        return "plain", addr, "-".join(clean[i:i + 4] for i in range(0, 12, 4))
    if code:
        raise JoinError(CODE_ONLY)
    if addr:
        raise JoinError(ADDRESS_ONLY)
    raise JoinError(NOTHING)


def fetch_ca(server_url: str, timeout: float = 10) -> bytes:
    """The server's own CA certificate (fetched once, then pinned)."""
    raw = ssl.create_default_context()
    raw.check_hostname = False
    raw.verify_mode = ssl.CERT_NONE
    with urllib.request.urlopen(server_url.rstrip("/") + "/ca.crt", context=raw, timeout=timeout) as r:
        return r.read(64 * 1024)


def direct_profile(server_url: str, code: str, fetch=fetch_ca) -> dict:
    from .wg import spki_sha256_b64
    host = urlsplit(server_url).netloc
    try:
        pem = fetch(server_url)
    except (OSError, ValueError, ssl.SSLError):
        raise JoinError(f"Disnuts couldn't reach the server at {host}. Check the address, and that this PC "
                        "can reach the server from where it is (for example, on the same home Wi-Fi).") from None
    try:
        pin = spki_sha256_b64(pem)
    except Exception:
        raise JoinError(f"{host} answered, but it doesn't look like a Disnuts server. Check the address.") from None
    return {"v": 1, "kind": "direct", "name": "", "server_url": server_url, "ca_spki": pin,
            "login": {"invite": code}, "note": TRUST_NOTE}


def profile_from_text(text: str, now: float | None = None, fetch=fetch_ca) -> dict:
    """Any invite a host can produce -> a profile ready to save. Raises InviteError (JoinError for
    the plain-code path; DN2/DN1 problems keep their own messages)."""
    kind, addr, code = parse(text)
    if kind == "dn":
        return decode(text, now)
    return direct_profile(addr, code, fetch)


def is_direct(profile: dict | None) -> bool:
    return bool(profile) and not profile.get("wg")
