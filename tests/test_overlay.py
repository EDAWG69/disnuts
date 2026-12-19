"""The in-game overlay: talking state machine, picture packs, tiles, layout and the page feed."""
import base64
import random
import re
from pathlib import Path

import pytest

from disnuts import overlay as O
from disnuts import overlay_logic as L
from disnuts import overlay_pack as P

APP_JS = Path(__file__).resolve().parents[1] / "disnuts" / "web" / "app.js"


def run(talker, levels, t0=0.0):
    """Feed one level per 40 ms tick; returns [(t, cell, tilt, dy, talk)]."""
    out = []
    t = t0
    for lv in levels:
        talker.step(t, lv)
        c, tl, dy = talker.shown()
        out.append((t, c, tl, dy, talker.talk))
        t += L.TICK_MS
    return out


# ---- level -> cell ---------------------------------------------------------------------------------
def test_db_scale():
    assert L.db_to_level(-60) == 0 and L.db_to_level(-10) == 1
    assert L.db_to_level(-80) == 0 and L.db_to_level(0) == 1
    assert L.db_to_level(-45) == pytest.approx(0.30)


def test_silence_stays_closed_and_unlit():
    tk = L.Talker("mouth", rng=random.Random(1))
    rows = run(tk, [0.0] * 50 + [0.29] * 50)
    assert all(r[1] == 0 and r[2] == 0 and r[3] == 0 and not r[4] for r in rows)
    assert not tk.busy()


def test_loudness_picks_the_cell():
    tk = L.Talker("mouth", blink=False, rng=random.Random(2))
    tk.step(0, 0.35)
    assert tk.talk and tk.cell == 0          # above the gate, below half: lit, mouth shut
    tk.step(200, 0.5)
    assert tk.cell in (1, 4)
    tk.step(400, 0.9)
    assert tk.cell in (2, 4)


def test_min_hold_between_mouth_changes():
    tk = L.Talker("mouth", blink=False, rng=random.Random(3))
    tk.step(0, 0.9)
    assert tk.q == 2
    tk.step(40, 0.0)                          # under the 80-120 ms hold: stays open
    assert tk.q == 2
    tk.step(200, 0.0)
    assert tk.q == 0 and tk.cell == 0


def test_hysteresis_keeps_open_mouth_near_threshold():
    tk = L.Talker("mouth", blink=False, rng=random.Random(4))
    tk.step(0, 0.9)
    tk.step(200, L.OPEN - L.HYST + 0.01)      # just under the open threshold: still open
    assert tk.q == 2
    tk.step(400, L.OPEN - L.HYST - 0.01)
    assert tk.q == 1


def test_lit_hold_then_fade():
    tk = L.Talker("mouth", rng=random.Random(5))
    tk.step(0, 0.8)
    assert tk.talk
    assert tk.fade.value(80) == pytest.approx(1.0)
    tk.step(300, 0.0)
    assert tk.talk                            # 350 ms hold after the last loud frame
    tk.step(360, 0.0)
    assert not tk.talk
    assert 0.6 < tk.fade.value(500) < 1.0     # fading over 450 ms
    assert tk.fade.value(360 + L.FADE_MS) == pytest.approx(L.IDLE_OPACITY)


def test_oo_only_after_mouth_has_been_open_a_while():
    for seed in range(30):
        tk = L.Talker("mouth", blink=False, rng=random.Random(seed))
        rows = run(tk, [0.9, 0.5] * 3)        # within the first 250 ms
        assert all(r[1] != 4 for r in rows if r[0] < L.OO_AFTER_MS)
    seen = set()
    for seed in range(30):
        tk = L.Talker("mouth", blink=False, rng=random.Random(seed))
        seen |= {r[1] for r in run(tk, [0.9] * 60)}
    assert 4 in seen and 2 in seen


def test_jaw_bob_on_open_cell_only():
    tk = L.Talker("mouth", blink=False, rng=random.Random(6))
    for t, c, tl, dy, talk in run(tk, [0.9] * 10 + [0.5] * 10 + [0.0] * 20):
        assert dy == (1 if c == 2 and talk else 0)


def test_blink_only_while_talking():
    tk = L.Talker("mouth", blink=True, rng=random.Random(7))
    rows = run(tk, [0.0] * 300)
    assert all(r[1] != 3 for r in rows)
    tk = L.Talker("mouth", blink=True, rng=random.Random(7))
    rows = run(tk, [0.5] * 300)               # 12 s of talk: 2-4 blinks of ~100 ms
    blinks = [r for r in rows if r[1] == 3]
    assert 2 <= len(blinks) <= 12
    nob = L.Talker("mouth", blink=False, rng=random.Random(7))
    assert all(r[1] != 3 for r in run(nob, [0.5] * 300))


def test_mouthless_portrait_blinks_tilts_and_bobs():
    tk = L.Talker("still", blink=True, rng=random.Random(8))
    rows = run(tk, [0.9, 0.9, 0.2, 0.2] * 75)
    assert {r[1] for r in rows} <= {0, 3}
    assert any(r[1] == 3 for r in rows)
    assert any(r[2] != 0 for r in rows)
    assert any(r[3] == 1 for r in rows) and any(r[3] == 0 and r[4] for r in rows)


def test_initials_only_bob():
    tk = L.Talker("initials", blink=False, rng=random.Random(9))
    rows = run(tk, [0.9, 0.9, 0.1, 0.1] * 40)
    assert all(r[1] == 0 and r[2] == 0 for r in rows)
    assert any(r[3] == 1 for r in rows)


def test_tilt_new_pose_each_onset_never_twice_and_back_to_rest():
    tk = L.Talker("mouth", blink=False, rng=random.Random(10))
    poses = []
    t = 0
    for _ in range(40):                       # syllables: loud, then a dip
        for lv in (0.8, 0.8, 0.8, 0.2, 0.2):
            tk.step(t, lv)
            t += L.TICK_MS
        poses.append(tk.pose)
    changes = [p for i, p in enumerate(poses) if i == 0 or p != poses[i - 1]]
    assert len(changes) > 20
    assert all(a != b for a, b in zip(changes, changes[1:]))
    for _ in range(12):
        tk.step(t, 0.0)
        t += L.TICK_MS
    assert tk.pose == 0 and tk.shown() == (0, 0, 0) and not tk.busy()


def test_muted_never_lit():
    tk = L.Talker("mouth", rng=random.Random(11))
    tk.muted = True
    rows = run(tk, [0.95] * 50)
    assert all(not r[4] and r[1] == 0 for r in rows)


def test_self_muted_or_deafened_never_lit():
    for mark in ("m", "d"):
        tk = L.Talker("mouth", rng=random.Random(13))
        tk.mark = mark
        rows = run(tk, [0.95] * 50)
        assert all(not r[4] and r[1] == 0 for r in rows) and not tk.busy()
        assert tk.fade.value(10_000) == L.IDLE_OPACITY


def test_talkers_only_linger():
    tk = L.Talker("mouth", rng=random.Random(12))
    assert not tk.visible(0, "talk") or tk.talk_end > -1e8
    assert tk.visible(0, "all")
    tk.step(10_000, 0.8)
    assert tk.visible(10_000, "talk")
    tk.step(10_400, 0.0)
    assert not tk.talk
    assert tk.visible(12_300, "talk")
    assert not tk.visible(12_500, "talk")


# ---- tile sizes and stacking -----------------------------------------------------------------------
@pytest.mark.parametrize("w,h,dpi,pic,mag", [
    (1920, 1080, 96, (30, 36), 1), (2560, 1440, 96, (40, 48), 1), (3840, 2160, 96, (30, 36), 2),
    (1920, 1080, 144, (40, 48), 1), (1366, 768, 96, (30, 36), 1), (5120, 2880, 96, (30, 36), 3)])
def test_tile_metrics(w, h, dpi, pic, mag):
    m = L.tile_metrics(w, h, dpi)
    assert m["pic"] == pic and m["mag"] == mag
    if (w, h, dpi) == (1920, 1080, 96):
        assert (m["gap"], m["inset"], m["self_gap"]) == (5, 24, 4)


def test_layout_corners_and_self_last():
    m = L.tile_metrics(1920, 1080)
    mon = (0, 0, 1920, 1080)
    (x, y, w, h), spots = L.layout(3, True, "tl", m, mon)
    assert (x, y) == (24, 24)
    assert [s[1] for s in spots] == [0, 41, 82, 122]       # 36 + 5 gap, self 4 px apart
    assert (w, h) == (32, 122 + 36 + 2)
    (x, y, w, h), spots = L.layout(3, True, "br", m, mon)
    assert x + 30 == 1920 - 24 and y + h - 2 == 1080 - 24
    assert spots[-1][1] == 0                              # you stay at the far end from the corner
    (x, y, w, h), spots = L.layout(0, False, "tr", m, mon)
    assert spots == []
    (x, y, w, h), _ = L.layout(1, False, "tr", m, (1920, 0, 3840, 1080))
    assert x == 3840 - 24 - 30


# ---- picture packs ----------------------------------------------------------------------------------
def test_every_bundled_portrait_has_a_pack():
    kit = Path(P.__file__).with_name("web") / "kit" / "avatars"
    names = {p.stem for p in kit.glob("*.jpg")}
    assert len(P.available()) == 62
    missing = names - set(P.available())
    assert not missing, missing


def test_pack_loads_with_all_variants():
    p = P.load_preset("mixamo-aj")
    assert p and p.mouth and p.tilt
    assert p.sizes() == [(30, 36), (40, 48)]
    for size in p.sizes():
        for cell in range(5):
            for tilt in (-1, 0, 1):
                b = p.get(size, cell, tilt, 0)
                assert b and len(b) == size[0] * size[1] * 4
        assert p.get(size, 2, 1, 1) != p.get(size, 2, 1, 0)
        assert p.get(size, 0, -1, 0) != p.get(size, 0, 1, 0)
    assert p.get((99, 99), 0, 0, 0) is None


def test_mouthless_pack_falls_back_to_cell0():
    names = [n for n in P.available() if not P.load_preset(n).mouth]
    assert names
    p = P.load_preset(names[0])
    assert p.get((30, 36), 2, 0, 0) == p.get((30, 36), 0, 0, 0)


def test_pack_rejects_bad_names_and_data():
    assert P.load_preset("../secrets") is None
    assert P.load_preset("nope-not-here") is None
    with pytest.raises(P.PackError):
        P.parse(b"junk")
    good = (P.ASSET_DIR / "mixamo-aj.dno").read_bytes()
    with pytest.raises(P.PackError):
        P.parse(good[:-50])


def _page(w, h, n, a=255):
    px = bytes((200, 100, 50, a)) * (w * h * n)
    return base64.b64encode(px).decode()


def test_page_pictures():
    d = {"kind": "photo", "sizes": [{"w": 30, "h": 36, "tilts": [-1, 0, 1], "dys": [0, 1], "rgba": _page(30, 36, 6)}]}
    p = P.Pictures.from_page("pic:u1", d)
    assert p.tilt and not p.mouth
    b = p.get((30, 36), 0, 1, 1)
    assert b[:4] == bytes((50, 100, 200, 255))              # RGBA -> BGRA
    half = P.Pictures.from_page("pic:u2", {"kind": "initials", "sizes": [{"w": 30, "h": 36, "rgba": _page(30, 36, 1, 128)}]})
    assert not half.tilt
    assert half.get((30, 36), 0, 0, 0)[:4] == bytes((25, 50, 100, 128))   # premultiplied
    for bad in [{"kind": "photo", "sizes": []},
                {"kind": "photo", "sizes": [{"w": 30, "h": 36, "rgba": _page(30, 36, 2)}]},
                {"kind": "photo", "sizes": [{"w": 300, "h": 36, "rgba": _page(300, 36, 1)}]},
                {"kind": "photo", "sizes": [{"w": 30, "h": 36, "tilts": [5], "rgba": _page(30, 36, 1)}]},
                {"kind": "photo", "sizes": [{"w": 30, "h": 36, "rgba": "!!!"}]}, "x"]:
        with pytest.raises(P.PackError):
            P.Pictures.from_page("pic:x", bad)


# ---- tiles ------------------------------------------------------------------------------------------
def px(buf, w, x, y):
    i = (y * w + x) * 4
    return tuple(buf[i:i + 4])


def test_tile_chrome_and_shadow():
    w, h = 30, 36
    pic = bytes((100, 100, 100, 255)) * (w * h)
    data, gw, gh = O.compose_tile(pic, w, h)
    assert (gw, gh) == (32, 38)
    assert px(data, gw, 0, 0) == (0, 0, 0, 255)             # 1 px black edge
    assert px(data, gw, w - 1, 10) == (0, 0, 0, 255)
    assert px(data, gw, w + 1, 10) == (0, 0, 0, O.SHADOW_A)  # 2 px drop shadow
    assert px(data, gw, 0, h + 1) == (0, 0, 0, 0)          # shadow is offset, not a halo
    lit = px(data, gw, 5, 1)                                # warm top-left bevel
    assert lit[2] > lit[0]
    dark = px(data, gw, 5, h - 2)
    assert dark[0] < 100
    hz, plain = px(data, gw, 10, h - 4), px(data, gw, 10, h - 5)   # haze every 3rd row from the bottom
    assert hz[0] < plain[0]


def test_muted_tile_is_grey_with_red_underline():
    w, h = 30, 36
    pic = bytes((20, 60, 200, 255)) * (w * h)
    data, gw, _ = O.compose_tile(pic, w, h, muted=True)
    b, g, r, a = px(data, gw, 10, 10)
    assert b == g == r
    assert px(data, gw, 10, h - 1) == (*O.UNDERLINE, 255)


def test_marks_are_hand_drawn_per_size():
    assert set(O.MARKS) == {(30, 36), (40, 48)}
    for size, n in (((30, 36), 9), ((40, 48), 12)):
        marks = O.MARKS[size]
        assert set(marks) == {"m", "d"} and marks["m"] != marks["d"]
        for rows in marks.values():
            assert len(rows) == n and all(len(r) == n and set(r) <= {"#", "-"} for r in rows)
            assert sum(r.count("#") for r in rows) > n * 2


@pytest.mark.parametrize("w,h,box", [(30, 36, 11), (40, 48, 14)])
@pytest.mark.parametrize("mark", ["m", "d"])
@pytest.mark.parametrize("muted", [False, True])
def test_mark_bottom_right_inside_the_tile(w, h, box, mark, muted):
    pic = bytes((200, 200, 200, 255)) * (w * h)            # bright picture: the backing carries it
    plain, gw, gh = O.compose_tile(pic, w, h, muted=muted)
    data, gw2, gh2 = O.compose_tile(pic, w, h, muted=muted, mark=mark)
    assert (gw, gh) == (gw2, gh2) == (w + 2, h + 2)
    rows = O.MARKS[(w, h)][mark]
    x0, y0 = w - box, h - box
    for y in range(gh):
        for x in range(gw):
            inside = x0 <= x < w and y0 <= y < h
            if not inside:
                assert px(data, gw, x, y) == px(plain, gw, x, y)     # nothing else changes, shadow included
            elif x in (x0, w - 1) or y in (y0, h - 1):
                assert px(data, gw, x, y) == (0, 0, 0, 255)          # 1 px outline on the tile's own edge
            else:
                want = O.MARK_RED if rows[y - y0 - 1][x - x0 - 1] == "#" else O.MARK_BACK
                assert px(data, gw, x, y) == (*want, 255)
    if muted:                                               # muted for me still shows left of the mark
        assert px(data, gw, 5, h - 1) == (*O.UNDERLINE, 255)


def test_mark_doubled_with_the_tile_at_4k():
    pic = bytes((100, 100, 100, 255)) * (30 * 36)
    data, gw, gh = O.compose_tile(pic, 30, 36, mag=2, mark="d")
    one, gw1, _ = O.compose_tile(pic, 30, 36, mark="d")
    for x, y in ((25, 30), (22, 33), (28, 26)):
        assert px(data, gw, 2 * x, 2 * y) == px(data, gw, 2 * x + 1, 2 * y + 1) == px(one, gw1, x, y)


def test_tile_magnified_for_4k():
    pic = bytes((100, 100, 100, 255)) * (30 * 36)
    data, gw, gh = O.compose_tile(pic, 30, 36, mag=2)
    assert (gw, gh) == (64, 76) and len(data) == 64 * 76 * 4
    assert px(data, gw, 1, 1) == (0, 0, 0, 255)


# ---- the page feed -----------------------------------------------------------------------------------
def test_model_feed_roster_and_pictures():
    m = O.Model(rng=random.Random(1))
    st = {"on": True, "corner": "br", "show": "all", "inVoice": True,
          "people": [{"k": "a", "pk": "preset:mixamo-aj", "lvl": 0.0}, {"k": "b", "pk": "pic:b:1", "lvl": 0.0, "muted": True}],
          "me": {"k": "me", "pk": "preset:remy", "lvl": 0.0}}
    assert m.feed(st)
    assert m.active() and m.corner == "br" and m.order == ["a", "b"] and m.me == "me"
    assert m.people["a"].talker.kind == "mouth" and m.people["b"].talker.muted
    assert m.wanted == {"pic:b:1"}
    assert not m.feed(st)                                   # same roster: no relayout
    pics = P.Pictures.from_page("pic:b:1", {"kind": "initials", "sizes": [{"w": 30, "h": 36, "rgba": _page(30, 36, 1)}]})
    m.add_pictures("pic:b:1", pics)
    assert m.people["b"].talker.kind == "initials"
    st["people"][0]["lvl"] = 0.9
    m.feed(st)
    assert m.step(0) and m.busy(0)
    st["people"] = st["people"][:1]
    assert m.feed(st) and "b" not in m.people
    assert not m.feed({**st, "corner": "zz"}) or m.corner == "tl"
    m.feed({"inVoice": False, "people": []})
    assert not m.active()


def test_model_feed_marks():
    m = O.Model(rng=random.Random(3))
    st = {"inVoice": True, "people": [{"k": "a", "pk": "", "lvl": 0.9, "mark": "m"}, {"k": "b", "pk": "", "lvl": 0.0}],
          "me": {"k": "me", "pk": "", "lvl": 0.9, "mark": "d"}}
    assert m.feed(st)
    assert m.people["a"].talker.mark == "m" and m.people["b"].talker.mark == "" and m.people["me"].talker.mark == "d"
    m.step(0)
    assert not m.people["a"].talker.talk and not m.people["me"].talker.talk    # loud, but muted: stays dim
    assert not m.feed(st)                                   # nothing new: no redraw
    st["people"][1]["mark"] = "d"
    assert m.feed(st)                                       # someone deafened: redraw
    st["people"][0]["mark"] = "loud"
    st["people"][0]["muted"] = True
    m.feed(st)
    assert m.people["a"].talker.mark == "" and m.people["a"].talker.muted   # junk mark ignored
    met = L.tile_metrics(1920, 1080)
    a = m.people["a"]
    plain = a.tile(met)
    a.talker.mark = "m"
    assert a.tile(met) != plain and a.tile(met) is a.tile(met)   # one composed tile per look, kept


def test_model_ignores_junk():
    m = O.Model()
    m.feed({"people": ["x", {"k": ""}, {"k": "a" * 500, "lvl": "loud"}], "me": "nope", "inVoice": True})
    assert list(m.people) == ["a" * 64] and m.people["a" * 64].lvl == 0.0


def test_talkers_only_shows_only_recent_talkers():
    m = O.Model(rng=random.Random(2))
    st = {"show": "talk", "inVoice": True, "people": [{"k": "a", "pk": "", "lvl": 0.0}, {"k": "b", "pk": "", "lvl": 0.9}]}
    m.feed(st)
    m.step(100_000)
    others, me = m.shown(100_000)
    assert [p.k for p in others] == ["b"]


# ---- the app's side ---------------------------------------------------------------------------------
def test_settings_defaults_and_rows():
    js = APP_JS.read_text(encoding="utf-8")
    assert re.search(r'overlay:\s*\{\s*on:\s*true,\s*corner:\s*"tl",\s*show:\s*"all"\s*\}', js)
    for path in ("overlay.on", "overlay.corner", "overlay.show"):
        assert f'"{path}"' in js
    assert "exclusive fullscreen" in js.lower()
    assert "getSynchronizationSources" in js


def test_page_sends_own_mute_and_deafen():
    js = APP_JS.read_text(encoding="utf-8")
    assert 'deaf: deaf, muted: !micOn || deaf' in js                       # to everyone, through the server
    assert 'mark: rec.info.deaf ? "d" : rec.info.mic ? "" : "m"' in js       # to the overlay, per person
    assert 'mark: deaf ? "d" : micOn && micState === "ok" ? "" : "m"' in js  # and for your own tile


@pytest.mark.skipif(O.os.name != "nt", reason="Windows only")
def test_window_runs_and_stays_idle():
    ov = O.Overlay()
    assert ov.start()
    try:
        ov.feed({"inVoice": False, "people": []})
        import time
        time.sleep(0.2)
        assert ov.redraws == 0 and not ov._timer
    finally:
        ov.stop()
