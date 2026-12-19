"""Bake the in-game overlay's talking avatars into disnuts/overlay_assets/*.dno.

The app has no image decoder (no Pillow in the build), so every picture the overlay can show is
made here once, ready to blit: straight-on face crops, five cells (0 closed, 1 half, 2 open,
3 blink, 4 oo), each at -1 / 0 / +1 degree head tilt (pivot at the chin), plus the 1 px "bob"
copies, at both tile sizes (30x36 for 1080p, 40x48 for 1440p).

Run it with any Python that has Pillow (the app's .venv doesn't), from the repo root:

    python tools/bake_overlay_assets.py FRAMES_DIR

FRAMES_DIR holds <name>.png (960x240 strips, 5 cells of 192x240), crops.json, mouths.json and
eyes.json (the overlay frame set made for the Bench mockup). The rendering is the mockup's
buildRot(): the face window around crops.json's box, the picture rotated about the chin with the
unrotated picture underneath (no empty corners), zoomed 3% only if the window would leave the
source, drawn at 4x and halved twice. Output format: see disnuts/overlay_pack.py.
"""
from __future__ import annotations

import json
import math
import struct
import sys
import zlib
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "disnuts" / "overlay_assets"
SIZES = [(30, 36), (40, 48)]
CELL_W, CELL_H = 192, 240
ZOOM = 2.0                     # mockup default "Face zoom"
TILT_DEG = 1.0                 # mockup default max tilt
CROP_DEF = [48, 30, 96, 115]
SS = 4
MAGIC = b"DNOV"
VERSION = 1


def face_box(crop):
    bw = CELL_W / ZOOM
    bh = bw * 1.2
    bx = max(0.0, min(CELL_W - bw, crop[0] + crop[2] / 2 - bw / 2))
    by = max(0.0, min(CELL_H - bh, crop[1] + crop[3] / 2 - bh / 2))
    return bx, by, bw, bh


def render(cell: Image.Image, box, size, sign: int, off: int) -> Image.Image:
    """One tile picture: the mockup's buildRot() for one cell, tilt sign and offset (px down)."""
    W, H = size
    bx, by, bw, bh = box
    th = sign * TILT_DEG * math.pi / 180
    px, py = bx + bw / 2, by + bh
    u = bw / W
    z = 1.0
    for _ in range(3):
        wW, wH = bw / z, bh / z
        ox, oy = px - wW / 2, py - wH - off * u
        ok = True
        for qx, qy in ((ox, oy), (ox + wW, oy), (ox, oy + wH), (ox + wW, oy + wH)):
            dx, dy = qx - px, qy - py
            sx = px + dx * math.cos(-th) - dy * math.sin(-th)
            sy = py + dx * math.sin(-th) + dy * math.cos(-th)
            if not (0 <= sx <= CELL_W and 0 <= sy <= CELL_H):
                ok = False
        if ok:
            break
        z *= 1.03
    k = W * SS / wW
    big = (W * SS, H * SS)
    src = cell.convert("RGBA")
    flat = src.transform(big, Image.AFFINE, (1 / k, 0, ox, 0, 1 / k, oy), resample=Image.BICUBIC,
                         fillcolor=(0, 0, 0, 0))
    c, s = math.cos(th), math.sin(th)
    rot = src.transform(big, Image.AFFINE,
                        (c / k, s / k, px + c * (ox - px) + s * (oy - py),
                         -s / k, c / k, py - s * (ox - px) + c * (oy - py)),
                        resample=Image.BICUBIC, fillcolor=(0, 0, 0, 0))
    a = Image.alpha_composite(flat, rot)
    for f in (2, 1):
        a = a.resize((W * f, H * f), Image.LANCZOS)
    bg = Image.new("RGBA", a.size, (0, 0, 0, 255))   # tiles are opaque
    return Image.alpha_composite(bg, a)


def bgra(img: Image.Image) -> bytes:
    r, g, b, a = img.split()
    return Image.merge("RGBA", (b, g, r, a)).tobytes()   # opaque, so premultiplied = straight


def variants(mouth: bool, blink: bool):
    """(cell, tilt, dy) the overlay can show. Mouths: every cell at every tilt, and the open cell
    one px lower (jaw bob). No mouth: rest (and blink) at every tilt, also one px lower (syllable bob)."""
    out = []
    cells = [0, 1, 2, 3, 4] if mouth else ([0, 3] if blink else [0])
    for c in cells:
        for t in (-1, 0, 1):
            out.append((c, t, 0))
    for c in ([2] if mouth else cells):
        for t in (-1, 0, 1):
            out.append((c, t, 1))
    return out


def bake_one(png: Path, crops, mouths, eyes) -> bytes:
    name = png.stem
    strip = Image.open(png).convert("RGB")
    n = max(1, round(strip.width / CELL_W))
    if n != 5 or strip.height != CELL_H:
        raise SystemExit(f"{png.name}: expected a 960x240 strip of five cells, got {strip.size}")
    m = mouths.get(name, {})
    mouth = not ("mouth" in m and m["mouth"] is None)
    blink = "skip" not in eyes.get(name, {"skip": "no entry"})
    box = face_box(crops.get(name, CROP_DEF))
    vs = variants(mouth, blink)
    cells = [strip.crop((i * CELL_W, 0, (i + 1) * CELL_W, CELL_H)) for i in range(5)]
    payload = bytearray()
    for size in SIZES:
        for c, t, dy in vs:
            payload += bgra(render(cells[c], box, size, t, dy))
    head = json.dumps({"name": name, "mouth": mouth, "blink": blink, "sizes": SIZES,
                       "variants": vs}, separators=(",", ":")).encode()
    return MAGIC + struct.pack("<BI", VERSION, len(head)) + head + zlib.compress(bytes(payload), 9)


def main(argv):
    if len(argv) < 2:
        sys.exit("usage: python tools/bake_overlay_assets.py FRAMES_DIR")
    frames = Path(argv[1])
    crops = json.loads((frames / "crops.json").read_text(encoding="utf-8"))
    mouths = json.loads((frames / "mouths.json").read_text(encoding="utf-8")).get("avatars", {})
    eyes = json.loads((frames / "eyes.json").read_text(encoding="utf-8")).get("avatars", {})
    OUT.mkdir(parents=True, exist_ok=True)
    pngs = sorted(p for p in frames.glob("*.png") if "@" not in p.name)
    total = 0
    for png in pngs:
        data = bake_one(png, crops, mouths, eyes)
        (OUT / (png.stem + ".dno")).write_bytes(data)
        total += len(data)
    names = sorted(p.stem for p in pngs)
    for stale in OUT.glob("*.dno"):
        if stale.stem not in names:
            stale.unlink()
    print(f"{len(pngs)} avatars, {total / 1024:.0f} KB in {OUT}")


if __name__ == "__main__":
    main(sys.argv)
