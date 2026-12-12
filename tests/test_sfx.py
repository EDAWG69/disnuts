"""The recorded sound pack: one small file per event, credited, and the rules that pick file / classic / nothing."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parent.parent / "disnuts" / "web"
SFX = WEB / "kit" / "sfx"
APP_JS = (WEB / "app.js").read_text(encoding="utf-8")
NOTICES = (WEB.parent.parent / "THIRD-PARTY-NOTICES.md").read_text(encoding="utf-8")


def events() -> list[str]:
    m = re.search(r"var SFX_EVENTS = \[(.*?)\];", APP_JS, re.S)
    assert m, "SFX_EVENTS is missing from app.js"
    return re.findall(r'\["(\w+)", "', m.group(1))


def sfx_block() -> str:
    m = re.search(r"/\* SFX:BEGIN.*?\*/(.*?)/\* SFX:END \*/", APP_JS, re.S)
    assert m, "the SFX block is missing from app.js"
    return m.group(1)


def test_every_event_has_a_small_webm_file():
    evs = events()
    assert len(evs) == 17
    for ev in evs:
        f = SFX / f"{ev}.webm"
        assert f.is_file(), f"no recording for {ev}"
        b = f.read_bytes()
        assert b[:4] == b"\x1a\x45\xdf\xa3", f"{ev}: not a WebM (EBML) file"
        assert b"OpusHead" in b, f"{ev}: not Opus"
        assert 500 < len(b) < 16_000, f"{ev}: {len(b)} bytes"
    total = sum(p.stat().st_size for p in SFX.glob("*.webm"))
    assert total < 120_000
    assert sorted(p.stem for p in SFX.glob("*.webm")) == sorted(evs), "stray or missing files in kit/sfx"


def test_every_file_and_source_is_credited():
    credits = (SFX / "CREDITS.md").read_text(encoding="utf-8")
    for ev in events():
        assert f"| {ev}.webm |" in credits, ev
    assert "CC0" in credits and "kenney" in credits.lower()
    for fs_id in re.findall(r"Freesound (\d+)\)", credits):
        assert fs_id in NOTICES, f"Freesound {fs_id} missing from THIRD-PARTY-NOTICES.md"
    assert "kit/sfx/CREDITS.md" in NOTICES


def test_classic_packs_still_in_settings():
    assert '["recorded", "Recorded' in APP_JS
    assert '["clean", "Classic sounds' in APP_JS and '["hotlunch", "Classic sounds' in APP_JS
    assert 'sounds: { pack: "recorded"' in APP_JS
    for pack in ("clean", "hotlunch"):   # the synth code stays: classic packs and the stand-in for a missing file
        body = re.search(pack + r": \{(.*?)\n  \}", APP_JS, re.S).group(1)
        for ev in events():
            assert re.search(r"\b" + ev + r": function", body), f"{pack} lost {ev}"


NODE_CHECKS = r"""
const assert = require("assert");
const R = (o) => SfxRules.route(Object.assign({ pack: "recorded", known: true, on: true, force: false, failed: false }, o));
assert.strictEqual(R({}), "file");                                  // default pack plays the recording
assert.strictEqual(R({ failed: true }), "synth");                   // missing / undecodable file: classic stand-in
assert.strictEqual(R({ on: false }), "");                           // event toggle off: silent
assert.strictEqual(R({ on: false, force: true }), "file");          // Settings preview plays anyway
assert.strictEqual(R({ pack: "off", force: true }), "");            // pack Off: nothing, even a preview
assert.strictEqual(R({ known: false }), "");
assert.strictEqual(R({ pack: "clean" }), "synth");                  // Classic sounds
assert.strictEqual(R({ pack: "hotlunch" }), "synth");
assert.strictEqual(R({ pack: "nonsense" }), "");
assert.strictEqual(SfxRules.synthPack("hotlunch"), "hotlunch");
assert.strictEqual(SfxRules.synthPack("recorded"), "clean");
// Effects volume x master, clamped
assert.strictEqual(SfxRules.gain(0.5, 1), 0.5);
assert.strictEqual(SfxRules.gain(0, 1), 0);
assert.strictEqual(SfxRules.gain(1, 2), 1);
assert.strictEqual(SfxRules.gain(undefined, 1), 0);
assert.ok(/^\/kit\/sfx\/join\.webm\?v=\d+$/.test(SfxRules.url("join")));
// migration: the old default moves to the recorded pack once; later picks stay
let s = SfxRules.migrate({ sounds: { pack: "clean", volume: 0.5 } });
assert.strictEqual(s.sounds.pack, "recorded"); assert.strictEqual(s.sounds.rec, 1);
s = SfxRules.migrate({ sounds: { pack: "hotlunch" } }); assert.strictEqual(s.sounds.pack, "hotlunch");
s = SfxRules.migrate({ sounds: { pack: "off" } }); assert.strictEqual(s.sounds.pack, "off");
s = SfxRules.migrate({ sounds: { pack: "clean", rec: 1 } }); assert.strictEqual(s.sounds.pack, "clean");
assert.strictEqual(SfxRules.migrate(null), null);
assert.deepStrictEqual(SfxRules.migrate({ v: 2 }), { v: 2 });
console.log("sfx ok");
"""


@pytest.mark.skipif(not shutil.which("node"), reason="needs node to run the app's pure JS rules")
def test_sfx_rules_in_node(tmp_path):
    f = tmp_path / "sfx.js"
    f.write_text(sfx_block() + "\n" + NODE_CHECKS, encoding="utf-8")
    r = subprocess.run(["node", str(f)], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    assert "sfx ok" in r.stdout


def test_nothing_loads_at_startup():
    # the pack is fetched only from inside sfx() (first sound), never at load
    calls = [m.start() for m in re.finditer(r"sfxLoadPack\(", APP_JS)]
    assert len(calls) == 2, "sfxLoadPack should be defined once and called once (from sfx())"
    body = re.search(r"function sfx\(ev, force\) \{(.*?)\n\}", APP_JS, re.S).group(1)
    assert "sfxLoadPack(ctx)" in body
