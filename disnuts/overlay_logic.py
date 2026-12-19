"""The in-game overlay's rules, with no window in them (tests/test_overlay.py runs them as is).

Ported from the approved design mockup (02-talking-overlay.html, tick() and friends). Levels are
0..1 on the mockup's scale: dBFS -60..-10 mapped to 0..1 (the page does that mapping).
Each Talker turns its level stream into what its tile shows:

  cell  0 closed, 1 half, 2 open, 3 blink, 4 oo     (picked by loudness, never by a timer)
  tilt  -1 / 0 / +1 degree, a new pose on each syllable onset, never the same twice in a row
  dy    0 or 1: the picture drops 1 px inside the tile (jaw bob on the open cell; syllable bob
        for photos, initials and mouthless portraits)
  lit   talking (with a 350 ms hold): opacity goes 0.60 -> 1.0 in 80 ms, back in 450 ms

The tile frame never moves; only the picture inside it does.
"""
from __future__ import annotations

import random

GATE, HALF, OPEN = 0.30, 0.42, 0.68     # -45, -39, -26 dBFS
HYST = 0.04
HOLD_MS, JITTER_MS = 100, 20            # min time between mouth changes, +/- random
LIT_HOLD_MS = 350
ONSET_DIP = 0.08
BLINK_MIN_S, BLINK_MAX_S, BLINK_MS = 2.5, 6.0, 100
OO_AFTER_MS, OO_P, OO_GAP_MS = 250, 0.33, 150
IDLE_OPACITY, RISE_MS, FADE_MS = 0.60, 80, 450
TALKERS_ONLY_LINGER_MS = 2000
TICK_MS = 40

CORNERS = ("tl", "tr", "bl", "br")
SHOW_MODES = ("all", "talk")


def db_to_level(db: float) -> float:
    return max(0.0, min(1.0, (db + 60.0) / 50.0))


class Fade:
    """Opacity with the mockup's CSS transitions (ease-out), restartable from wherever it is."""

    def __init__(self, value: float = IDLE_OPACITY):
        self.a = self.b = value
        self.t0 = 0.0
        self.dur = 0.0

    def value(self, t: float) -> float:
        if self.dur <= 0 or t >= self.t0 + self.dur:
            return self.b
        x = max(0.0, (t - self.t0) / self.dur)
        e = 1 - (1 - x) * (1 - x)        # ease-out
        return self.a + (self.b - self.a) * e

    def to(self, target: float, t: float, dur: float):
        if target == self.b:
            return
        self.a = self.value(t)
        self.b = target
        self.t0 = t
        self.dur = dur

    def moving(self, t: float) -> bool:
        return self.dur > 0 and t < self.t0 + self.dur


class Talker:
    """One person's tile state. kind: "mouth" (portrait with mouth cells), "still" (photo or
    mouthless portrait: tilt + bob) or "initials" (bob only). blink: the pictures have a blink cell."""

    def __init__(self, kind: str = "mouth", blink: bool = True, rng: random.Random | None = None):
        self.kind = kind
        self.blink_ok = blink
        self.rng = rng or random.Random()
        self.lvl = 0.0
        self.q = 0                 # loudness step 0/1/2 after hysteresis
        self.q_t = -1e9
        self.q_hold = HOLD_MS
        self.last_loud = -1e9
        self.talk = False
        self.talk_end = -1e9       # when the last talk hold ended (talkers-only linger)
        self.cell = 0
        self.open_t = -1.0
        self.zero_t = -1e9
        self.pose = 0              # 0 rest, 1 = -1 deg, 2 = +1 deg
        self.pose_t = -1e9
        self.armed = True
        self.blink = False
        self.blink_at = 0.0
        self.blink_end = 0.0
        self.muted = False         # muted for me (the listener)
        self.mark = ""             # "m" muted or "d" deafened by themselves: never lit either
        self.fade = Fade(IDLE_OPACITY)

    # ---- what the tile shows -------------------------------------------------------------------
    @property
    def mouth(self) -> bool:
        return self.kind == "mouth"

    def shown(self) -> tuple[int, int, int]:
        """(cell, tilt, dy) for the picture lookup."""
        cell = 3 if self.blink else (self.cell if self.mouth else 0)
        tilt = (0, -1, 1)[self.pose] if self.kind != "initials" else 0
        bob = self.talk and (self.cell == 2 and not self.blink if self.mouth else self.q > 0)
        return cell, tilt, 1 if bob else 0

    def busy(self) -> bool:
        """Needs the clock: talking, a mouth/pose/blink not at rest yet."""
        return self.talk or self.q > 0 or self.cell > 0 or self.blink or self.pose > 0

    def _rhold(self) -> float:
        return HOLD_MS + (self.rng.random() * 2 - 1) * JITTER_MS

    def _rblink(self) -> float:
        return (BLINK_MIN_S + self.rng.random() * (BLINK_MAX_S - BLINK_MIN_S)) * 1000

    def _new_pose(self) -> int:
        i = int(self.rng.random() * 2)           # one of the two poses that aren't the current one
        return i + 1 if i >= self.pose else i

    # ---- one clock step (the mockup's tick for one person) ------------------------------------
    def step(self, t: float, lvl: float) -> bool:
        """Advance to time t (ms) with the latest level. True when the picture or lit state changed."""
        if self.muted or self.mark:
            lvl = 0.0
        self.lvl = lvl
        if lvl >= GATE:
            self.last_loud = t
        talk = t - self.last_loud < LIT_HOLD_MS
        up = 0 if lvl < GATE else 2 if lvl >= OPEN else 1 if lvl >= HALF else 0
        want = up
        if self.q > up and lvl >= GATE:          # fall only HYST below the threshold
            if self.q == 2 and lvl >= OPEN - HYST:
                want = 2
            elif lvl >= HALF - HYST:
                want = max(up, 1)
        changed = False
        mouth = self.mouth
        oo = mouth
        if want != self.q and t - self.q_t >= self.q_hold:
            if want == 0:
                self.zero_t = t
            elif self.open_t < 0 or (self.q == 0 and t - self.zero_t > OO_GAP_MS):
                self.open_t = t
            self.q = want
            self.q_t = t
            self.q_hold = self._rhold()
            changed = True
            if not mouth:
                self.cell = 0
            elif oo and want > 0 and t - self.open_t >= OO_AFTER_MS and self.rng.random() < OO_P:
                self.cell = 4
            else:
                self.cell = want
        elif oo and self.q > 0 and t - self.q_t >= max(self.q_hold, OO_AFTER_MS) and t - self.open_t >= OO_AFTER_MS:
            c = 4 if self.rng.random() < OO_P else self.q   # long vowel: re-pick once per hold
            self.q_t = t
            self.q_hold = self._rhold()
            if c != self.cell:
                self.cell = c
                changed = True
        if not mouth and self.cell:
            self.cell = 0
            changed = True
        # blink: only while lit, cell 3 for 100 ms every 2.5-6 s
        if talk and not self.talk and self.blink_at < t:
            self.blink_at = t + self._rblink()
        if talk and self.blink_ok:
            if not self.blink and t >= self.blink_at:
                self.blink = True
                self.blink_end = t + BLINK_MS
                changed = True
            elif self.blink and t >= self.blink_end:
                self.blink = False
                self.blink_at = t + self._rblink()
                changed = True
        elif self.blink:
            self.blink = False
            changed = True
        # head tilt: onset = the level climbs to half open after dipping ONSET_DIP below it
        if self.kind != "initials":
            if lvl < HALF - ONSET_DIP:
                self.armed = True
            elif self.armed and talk and lvl >= HALF and t - self.pose_t >= HOLD_MS:
                self.armed = False
                self.pose = self._new_pose()
                self.pose_t = t
                changed = True
            if not talk and self.pose:
                self.pose = 0
                changed = True
        if talk != self.talk:
            changed = True
            self.fade.to(1.0 if talk else IDLE_OPACITY, t, RISE_MS if talk else FADE_MS)
            if not talk:
                self.talk_end = t
        self.talk = talk
        return changed

    def visible(self, t: float, show: str) -> bool:
        if show != "talk":
            return True
        return self.talk or t - self.talk_end < TALKERS_ONLY_LINGER_MS


# ---- where the tiles go ----------------------------------------------------------------------------
def tile_metrics(mon_w: int, mon_h: int, dpi: int = 96) -> dict:
    """Tile size and spacing for a monitor (physical pixels). The game runs at the monitor's size,
    so the stack is sized from it: 30x36 at 1080p, 40x48 at 1440p, the 30x36 set doubled at 4K.
    The monitor's DPI setting counts too: a 1080p screen at 125% or more gets the 1440p set."""
    s = max(1.0, mon_h / 1080.0, dpi / 96.0)
    if s < 1.17:
        base, mag = (30, 36), 1
    elif s < 1.75:
        base, mag = (40, 48), 1
    else:
        base, mag = (30, 36), max(2, int(round(s)))
    k = s
    return {"pic": base, "mag": mag, "w": base[0] * mag, "h": base[1] * mag,
            "gap": round(5 * k), "inset": round(24 * k), "self_gap": round(4 * k), "shadow": 2 * mag}


def layout(n_others: int, has_me: bool, corner: str, m: dict, mon: tuple[int, int, int, int]):
    """Tile boxes for the stack: others in order, then you, 4 px apart, at the end away from the
    corner. Returns (window rect (x, y, w, h), [(x, y) of each tile relative to the window]).
    mon = (left, top, right, bottom) in physical pixels."""
    corner = corner if corner in CORNERS else "tl"
    n = n_others + (1 if has_me else 0)
    if n == 0:
        return (mon[0], mon[1], 0, 0), []
    w, h, sh = m["w"], m["h"], m["shadow"]
    gaps = [m["gap"]] * max(0, n_others - 1) + ([m["self_gap"]] if has_me and n_others else [])
    stack_h = n * h + sum(gaps)
    right = corner in ("tr", "br")
    bottom = corner in ("bl", "br")
    x = mon[2] - m["inset"] - w if right else mon[0] + m["inset"]
    top = mon[3] - m["inset"] - stack_h if bottom else mon[1] + m["inset"]
    ys = []
    y = 0
    for i in range(n):
        ys.append(y)
        y += h + (gaps[i] if i < len(gaps) else 0)
    if bottom:          # the stack grows away from the corner; you stay at its far end (the top)
        ys = [stack_h - h - v for v in ys]
    return (x, top, w + sh, stack_h + sh), [(0, v) for v in ys]
