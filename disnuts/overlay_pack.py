"""The overlay's ready-made avatar pictures (disnuts/overlay_assets/<preset id>.dno).

Made by tools/bake_overlay_assets.py, because the app has no image decoder: every picture the
overlay can show for a bundled portrait is already cut, tilted and scaled, as raw premultiplied
BGRA rows (top-down) that go straight into a DIB.

File: b"DNOV", u8 version (1), u32 little-endian header length, the JSON header
{name, mouth, blink, sizes: [[w, h], ...], variants: [[cell, tilt, dy], ...]}, then one zlib
stream holding, size by size, every variant's w*h*4 bytes in header order.

Pictures for uploaded photos, initials and portraits without a pack come from the page in the
same shape (see Pictures.from_page).
"""
from __future__ import annotations

import base64
import json
import re
import struct
import zlib
from pathlib import Path

ASSET_DIR = Path(__file__).with_name("overlay_assets")
MAGIC = b"DNOV"
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,40}$")
MAX_PAGE_PIC = 256 * 1024          # one person's pictures from the page, decoded
Variant = tuple[int, int, int]     # (cell, tilt -1/0/1, dy 0/1)


class PackError(ValueError):
    pass


class Pictures:
    """One person's tile pictures: {(w, h): {(cell, tilt, dy): BGRA bytes}} plus what they can do."""

    def __init__(self, key: str, mouth: bool, blink: bool, tilt: bool, by_size: dict):
        self.key = key
        self.mouth = mouth
        self.blink = blink
        self.tilt = tilt
        self.by_size = by_size

    def sizes(self) -> list[tuple[int, int]]:
        return sorted(self.by_size)

    def get(self, size, cell: int, tilt: int, dy: int) -> bytes | None:
        """The closest ready picture: this one, else without bob, else untilted, else cell 0."""
        vs = self.by_size.get(tuple(size))
        if not vs:
            return None
        for v in ((cell, tilt, dy), (cell, tilt, 0), (cell, 0, dy), (cell, 0, 0),
                  (0, tilt, dy), (0, tilt, 0), (0, 0, dy), (0, 0, 0)):
            if v in vs:
                return vs[v]
        return next(iter(vs.values()))

    # ---- pictures the page drew (uploaded photos, initials) --------------------------------------
    @classmethod
    def from_page(cls, key: str, d: dict) -> "Pictures":
        """d = {kind: "photo"|"initials", sizes: [{w, h, tilts: [..], dys: [..], rgba: base64}]}.
        Each size's rgba is a strip of len(tilts)*len(dys) tiles side by side, tilt-major, straight
        RGBA from a canvas. Returned as premultiplied BGRA."""
        if not isinstance(d, dict):
            raise PackError("bad pictures")
        kind = d.get("kind")
        by_size = {}
        total = 0
        for s in d.get("sizes") or []:
            try:
                w, h = int(s["w"]), int(s["h"])
                tilts = [int(t) for t in s.get("tilts") or [0]]
                dys = [int(y) for y in s.get("dys") or [0]]
                raw = base64.b64decode(s["rgba"], validate=True)
            except (KeyError, TypeError, ValueError) as e:
                raise PackError(f"bad picture: {e}") from None
            if not (8 <= w <= 128 and 8 <= h <= 160) or any(t not in (-1, 0, 1) for t in tilts) \
                    or any(y not in (0, 1) for y in dys):
                raise PackError("bad picture size")
            n = len(tilts) * len(dys)
            total += len(raw)
            if len(raw) != w * h * 4 * n or total > MAX_PAGE_PIC:
                raise PackError("picture data doesn't match its size")
            bgra = rgba_to_premul_bgra(raw)
            row = w * n * 4
            vs = {}
            i = 0
            for t in tilts:
                for y in dys:
                    out = bytearray(w * h * 4)
                    for r in range(h):
                        a = r * row + i * w * 4
                        out[r * w * 4:(r + 1) * w * 4] = bgra[a:a + w * 4]
                    vs[(0, t, y)] = bytes(out)
                    i += 1
            by_size[(w, h)] = vs
        if not by_size:
            raise PackError("no pictures")
        return cls(key, mouth=False, blink=False, tilt=kind != "initials", by_size=by_size)


def rgba_to_premul_bgra(raw: bytes) -> bytes:
    """Canvas RGBA (straight) to the premultiplied BGRA a layered window wants."""
    b = bytearray(raw)
    b[0::4], b[2::4] = raw[2::4], raw[0::4]
    alphas = b[3::4]
    if alphas.count(255) != len(alphas):          # only pictures with see-through pixels pay for this
        for i in range(0, len(b), 4):
            a = b[i + 3]
            if a != 255:
                b[i] = b[i] * a // 255
                b[i + 1] = b[i + 1] * a // 255
                b[i + 2] = b[i + 2] * a // 255
    return bytes(b)


def parse(data: bytes, key: str = "") -> Pictures:
    if len(data) < 9 or data[:4] != MAGIC:
        raise PackError("not an overlay pack")
    ver, hlen = struct.unpack_from("<BI", data, 4)
    if ver != 1:
        raise PackError(f"pack version {ver}")
    try:
        head = json.loads(data[9:9 + hlen])
        sizes = [tuple(int(x) for x in s) for s in head["sizes"]]
        vs = [tuple(int(x) for x in v) for v in head["variants"]]
        body = zlib.decompress(data[9 + hlen:])
    except (ValueError, KeyError, TypeError, zlib.error) as e:
        raise PackError(f"bad pack: {e}") from None
    need = sum(w * h * 4 for w, h in sizes) * len(vs)
    if len(body) != need:
        raise PackError(f"pack is {len(body)} bytes, expected {need}")
    by_size = {}
    o = 0
    for w, h in sizes:
        n = w * h * 4
        m = {}
        for v in vs:
            m[v] = body[o:o + n]
            o += n
        by_size[(w, h)] = m
    return Pictures(key or head.get("name", ""), bool(head.get("mouth")), bool(head.get("blink")), True, by_size)


def available() -> list[str]:
    try:
        return sorted(p.stem for p in ASSET_DIR.glob("*.dno") if NAME_RE.match(p.stem))
    except OSError:
        return []


def load_preset(pid: str) -> Pictures | None:
    """A bundled portrait's pictures, or None if there's no pack for it."""
    if not NAME_RE.match(pid or ""):
        return None
    p = ASSET_DIR / (pid + ".dno")
    try:
        return parse(p.read_bytes(), "preset:" + pid)
    except (OSError, PackError):
        return None


def greyscale(bgra: bytes) -> bytes:
    """Muted for me: grey and a little darker (the round-1 look, grayscale(1) brightness(.7))."""
    b = bytearray(bgra)
    for i in range(0, len(b), 4):
        y = (b[i] * 29 + b[i + 1] * 150 + b[i + 2] * 77) >> 8
        y = y * 7 // 10
        b[i] = b[i + 1] = b[i + 2] = y
    return bytes(b)
