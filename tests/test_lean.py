"""Disnuts stays light next to games: background pause, stream release, lean settings, launcher, history paging."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from disnuts import connect
from disnuts.db import DB

WEB = Path(__file__).resolve().parent.parent / "disnuts" / "web"
APP_JS = (WEB / "app.js").read_text(encoding="utf-8")
APP_CSS = (WEB / "app.css").read_text(encoding="utf-8")
APP_HTML = (WEB / "app.html").read_text(encoding="utf-8")


def lean_block() -> str:
    m = re.search(r"/\* LEAN:BEGIN.*?\*/(.*?)/\* LEAN:END \*/", APP_JS, re.S)
    assert m, "the LEAN block is missing from app.js"
    return m.group(1)


NODE_CHECKS = r"""
const assert = require("assert");
// background = minimised/hidden OR unfocused
assert.strictEqual(Lean.isBackground(false, true), false);
assert.strictEqual(Lean.isBackground(true, true), true);
assert.strictEqual(Lean.isBackground(false, false), true);
// streams: nothing unless selected; preview until opened; paused in the background unless pinned
const W = (o) => Lean.screenWant(Object.assign({ selected: true, open: false, pinned: false, background: false }, o));
assert.strictEqual(W({ selected: false }), "off");
assert.strictEqual(W({}), "preview");
assert.strictEqual(W({ open: true }), "full");
assert.strictEqual(W({ open: true, background: true }), "pause");   // keeps its spot, nothing sent
assert.strictEqual(W({ background: true }), "pause");
assert.strictEqual(W({ open: true, background: true, pinned: true }), "full");
// a crowded call (more people than stream spots): no video at all until you click Watch
assert.strictEqual(W({ crowded: true }), "off");
assert.strictEqual(W({ crowded: true, background: true }), "off");
assert.strictEqual(W({ crowded: true, open: true }), "full");
assert.strictEqual(W({ crowded: true, open: true, background: true }), "pause");
// encoder per watcher: off really stops it; preview is <= 5 fps and small; full is the share's quality
const q = { h: 1080, fps: 30, bitrate: 6000000 };
assert.deepStrictEqual(Lean.encodingFor("off", q), { active: false });
assert.deepStrictEqual(Lean.encodingFor("pause", q), { active: false });
const p = Lean.encodingFor("preview", q);
assert.ok(p.active && p.maxFramerate <= 5 && 1080 / p.scaleResolutionDownBy <= 270 && p.maxBitrate <= 300000);
const f = Lean.encodingFor("full", q);
assert.ok(f.active && f.maxFramerate === 30 && f.scaleResolutionDownBy === 1 && f.maxBitrate === 6000000);
// background timers: at least a second apart
assert.strictEqual(Lean.timerMs(120, true), 1000);
assert.strictEqual(Lean.timerMs(120, false), 120);
assert.strictEqual(Lean.timerMs(5000, true), 5000);
// history cap keeps the newest
const l = Array.from({ length: 10 }, (_, i) => ({ id: i }));
assert.deepStrictEqual(Lean.capHistory(l, 3).map((m) => m.id), [7, 8, 9]);
assert.strictEqual(Lean.capHistory(l, 30), l);
// old settings at the old defaults move to the lean ones; changed values are kept
assert.deepStrictEqual(Lean.migrate({ v: 1, adv: { opusBitrate: 64, dtx: false } }), { v: 2, adv: { opusBitrate: 48, dtx: true } });
assert.deepStrictEqual(Lean.migrate({ adv: { opusBitrate: 96, dtx: false } }).adv.opusBitrate, 96);
assert.deepStrictEqual(Lean.migrate({ v: 2, adv: { opusBitrate: 64, dtx: false } }).adv, { opusBitrate: 64, dtx: false });
// H.264 (packetization-mode 1) first, everything else kept in order
const cs = [{ mimeType: "video/VP8" }, { mimeType: "video/H264", sdpFmtpLine: "packetization-mode=0" },
            { mimeType: "video/rtx" }, { mimeType: "video/H264", sdpFmtpLine: "level-asymmetry-allowed=1;packetization-mode=1" }];
assert.deepStrictEqual(Lean.preferH264(cs).map((c) => c.mimeType + (c.sdpFmtpLine || "")),
  ["video/H264level-asymmetry-allowed=1;packetization-mode=1", "video/H264packetization-mode=0", "video/VP8", "video/rtx"]);
console.log("lean ok");
"""


@pytest.mark.skipif(not shutil.which("node"), reason="needs node to run the app's pure JS rules")
def test_lean_rules_in_node(tmp_path):
    f = tmp_path / "lean.js"
    f.write_text(lean_block() + "\n" + NODE_CHECKS, encoding="utf-8")
    r = subprocess.run(["node", str(f)], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    assert "lean ok" in r.stdout


def test_lean_defaults():
    d = re.search(r"var DEFAULTS = \{(.*?)\n\};", APP_JS, re.S).group(1)
    assert "v: 2" in d
    assert "opusBitrate: 48" in d and "dtx: true" in d and "stereo: false" in d     # mono, efficient, DTX on
    assert 'shareRes: "1080", shareFps: 30' in d                                   # capped at 1080p30
    assert "perf: { autoOpen: false, keepPlaying: false, history: 300 }" in d
    assert '"game":' in APP_JS and 'hint: "motion"' in APP_JS                      # Game share preset
    assert 'name: "Game share"' in APP_JS                                          # offered in the share step
    assert 'id="quality"' not in APP_HTML and 'id="sqPop"' in APP_HTML               # picked when sharing, not in the voice bar
    assert 'data-sec="share"' in APP_HTML and "function secShare" in APP_JS           # default in Settings > Screen share
    assert 'data-sec="perf"' in APP_HTML and "function secPerf" in APP_JS
    # the browser's own (cheap) noise suppression / AGC, no heavy WASM filter
    assert "noiseSuppression: true" in APP_JS and "autoGainControl: true" in APP_JS
    assert "WebAssembly" not in APP_JS and ".wasm" not in APP_JS


def test_background_pause_wiring():
    # focus and visibility drive it, nothing else (no process inspection is possible from a page anyway)
    for ev in ('document.addEventListener("visibilitychange", onBackgroundChange)',
               'window.addEventListener("focus", onBackgroundChange)',
               'window.addEventListener("blur", onBackgroundChange)'):
        assert ev in APP_JS
    # CSS: every animation and transition off in the background
    assert "html.bg *,html.bg *::before,html.bg *::after{animation:none!important;transition:none!important}" in APP_CSS
    # sub-second timers: only the voice gate (20 ms, needed to send your voice) runs outside fgEvery
    raw = re.findall(r"setInterval\(([^;]*?),\s*(\d+)\)", APP_JS)
    fast = [(fn.strip()[:40], int(ms)) for fn, ms in raw if int(ms) < 1000]
    assert fast == [("gateTick", 20)], fast
    assert "fgEvery(120," in APP_JS and "fgEvery(2000," in APP_JS
    # muted / deafened: mic track off, no analysis
    assert "t.enabled = micOn && !deaf" in APP_JS
    assert "live = inVoice && micSrc && micOn && !deaf" in APP_JS
    # the gate stops when you leave voice
    assert "stopMic(); micReq++; stopGate();" in APP_JS


def test_no_self_starting_heavy_visuals():
    """Crash safety: no WebGL at all for now, and no animation loop that starts on its own.
    A future 3D scene must start from an explicit click (see the BACKGROUND MODE comment in app.js)."""
    assert not re.search(r"getContext\(\s*['\"](webgl|webgl2|webgpu)", APP_JS)
    assert "navigator.gpu" not in APP_JS
    assert "RULE (crash safety)" in APP_JS
    # every requestAnimationFrame is on demand: the wall's kick() (skips the background) or the settings meter
    calls = [APP_JS[max(0, m.start() - 60):m.start()] for m in re.finditer(r"requestAnimationFrame\(", APP_JS)]
    assert len(calls) == 3, calls
    assert sum("if (!raf && !bgNow)" in c for c in calls) == 1
    assert sum("meterRaf" in c for c in calls) == 2
    # the 2D wall canvas survives a GPU process restart
    assert 'cv.addEventListener("contextrestored"' in APP_JS


def test_streams_are_released():
    # closing / pausing a stream lets go of it; dead streams and dropped peers free their media
    assert "screenVideo.srcObject = null" in APP_JS
    assert "function dropDeadStream" in APP_JS and "rec.streams.delete(stream.id)" in APP_JS
    assert "rec.streams.clear(); rec.analysers.clear(); rec.audioEls.clear();" in APP_JS
    assert "el.srcObject = null; el.remove();" in APP_JS
    # stopping a share removes the senders (the encoder stops) and forgets per-watcher settings
    assert "rec.pc.removeTrack(tr.sender)" in APP_JS and "rec.screenWant = null;" in APP_JS
    # decoder errors: a still frame, then a quiet retry with backoff
    assert 'screenVideo.addEventListener("error"' in APP_JS and "keepStill()" in APP_JS
    # lazy images
    assert 'loading="lazy"' in APP_JS


def test_launcher_keeps_throttling_and_gpu_and_lowers_priority(tmp_path, monkeypatch):
    args = connect.browser_args("chrome.exe", "https://x/", "SPKI=", tmp_path)
    joined = " ".join(args)
    for bad in ("--disable-background-timer-throttling", "--disable-renderer-backgrounding",
                "--disable-backgrounding-occluded-windows", "--disable-gpu", "--disable-accelerated-video-decode",
                "--disable-accelerated-video-encode", "--disable-features=CalculateNativeWinOcclusion"):
        assert bad not in joined
    monkeypatch.setattr(connect.os, "name", "nt")
    monkeypatch.delenv("DISNUTS_NORMAL_PRIORITY", raising=False)
    assert connect.window_creationflags() == 0x00004000
    monkeypatch.setenv("DISNUTS_NORMAL_PRIORITY", "1")
    assert connect.window_creationflags() == 0


def test_message_paging_before(tmp_path):
    db = DB(tmp_path / "d.db")
    for i in range(30):
        db.add_message("general", "alice", f"m{i}")
    newest = db.messages("general", 10)
    assert [m["text"] for m in newest] == [f"m{i}" for i in range(20, 30)]
    older = db.messages("general", 10, before=newest[0]["id"])
    assert [m["text"] for m in older] == [f"m{i}" for i in range(10, 20)]      # the page just before, oldest first
    first = db.messages("general", 100, before=older[0]["id"])
    assert [m["text"] for m in first] == [f"m{i}" for i in range(10)]
    assert db.messages("general", 10, before=first[0]["id"]) == []
    db.close()


def test_background_pause_keeps_stream_sound():
    # a watcher in the background pauses the picture only: the share's audio sender stays on unless "off"
    assert 'else p.encodings[0].active = rec.screenWant !== "off";' in APP_JS
