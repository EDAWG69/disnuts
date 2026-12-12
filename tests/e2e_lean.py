"""Browser check of the lean-while-gaming behaviour (not part of pytest; needs Playwright + Chromium).

    python tests/e2e_lean.py [--server-python PATH]

Two browsers in voice; B shares a fake 1080p "screen". Checks, in the real app:
  * A gets a small 5 fps preview first, full quality only after "Watch stream"
  * A in the background (unfocused): html.bg set, video let go, B's encoder for A switched off
  * PIN keeps the stream playing in the background
  * "Close" releases the video; stopping the share removes B's senders
  * idle in the foreground the page runs no per-frame loop (requestAnimationFrame counted)
  * muting switches the mic track off
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
from e2e_app import free_port, wait_js  # noqa: E402
from e2e_common import cleanup, launch, make_home  # noqa: E402

PW = "test password 1"

SENDER_STATE = """() => { var out = []; window.__lean_pcs.forEach(function (pc) { pc.getSenders().forEach(function (s) {
  if (s.track && s.track.kind === 'video') { var e = s.getParameters().encodings[0] || {}; out.push({ active: e.active !== false, fps: e.maxFramerate, scale: e.scaleResolutionDownBy || 1 }); } }); });
  return out; }"""
TRACK_PCS = """() => { window.__lean_pcs = []; var P = window.RTCPeerConnection;
  window.RTCPeerConnection = function (c) { var pc = new P(c); window.__lean_pcs.push(pc); return pc; };
  window.RTCPeerConnection.prototype = P.prototype; }"""


def step(m):
    print(f"[lean] {m}", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--server-python", default=sys.executable)
    a = ap.parse_args()
    home = make_home("disnuts-lean-")
    port = free_port()
    env = {**os.environ, "DISNUTS_HOME": str(home), "PYTHONIOENCODING": "utf-8",
           "DISNUTS_WG_CONF": str(home / "no-network-here.conf"), "DISNUTS_LOCAL_DIR": str(home / "local")}
    cmd = [a.server_python, str(ROOT / "run_disnuts.py")]
    srv = subprocess.Popen(cmd + ["serve", "--port", str(port), "--http"], env=env,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    base = f"http://localhost:{port}"
    for _ in range(150):
        try:
            urllib.request.urlopen(base + "/api/health", timeout=1); break
        except Exception:
            time.sleep(0.1)

    def invite():
        out = subprocess.run(cmd + ["invite"], env=env, capture_output=True, text=True, encoding="utf-8").stdout
        return re.search(r"Invite code: (\S+)", out).group(1)

    try:
        with sync_playwright() as p:
            br = launch(p, ["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream",
                                         "--autoplay-policy=no-user-gesture-required"])
            pages = []
            for name in ("alice", "bob"):
                ctx = br.new_context(permissions=["microphone", "camera"], viewport={"width": 1400, "height": 860})
                pg = ctx.new_page()
                errs = []
                pg.on("pageerror", lambda e, errs=errs: errs.append(str(e)))
                pg.add_init_script(script=f"({TRACK_PCS})()")
                pg.goto(base + "/")
                pg.click("#gateTabs [data-tab=signup]")
                f = pg.locator("#signupForm")
                f.locator("[name=code]").fill(invite()); f.locator("[name=name]").fill(name)
                f.locator("[name=password]").fill(PW); f.locator("[name=password2]").fill(PW)
                f.locator(".go").click()
                pg.locator("#app").wait_for(state="visible", timeout=15000)
                pages.append((pg, errs))
            (pa, ea), (pb, eb) = pages

            step("idle: no per-frame loop")
            n = pa.evaluate("""() => new Promise(r => { var n = 0, R = window.requestAnimationFrame;
                window.requestAnimationFrame = function (f) { n++; return R(f); };
                setTimeout(() => { window.requestAnimationFrame = R; r(n); }, 3000); })""")
            assert n <= 6, f"{n} animation frames requested in 3 s while idle"

            step("voice, then B shares a fake 1080p screen")
            pa.locator("[data-voice]").first.click(); pb.locator("[data-voice]").first.click()
            wait_js(pa, "window.__disnuts.connected === 1", 20000); wait_js(pb, "window.__disnuts.connected === 1", 20000)
            pb.evaluate("""() => { navigator.mediaDevices.getDisplayMedia = () => navigator.mediaDevices.getUserMedia(
                { video: { width: { exact: 1920 }, height: { exact: 1080 }, frameRate: 30 }, audio: false }); }""")
            pb.click("#shareBtn"); pb.click("#sqGo")   # the share step: Share with the remembered pick (1080p 30)
            wait_js(pa, "!!document.querySelector('#screenTile [data-open]')", 15000)
            wait_js(pb, "(" + SENDER_STATE + ")().some(s => s.active && s.fps === 5 && s.scale >= 4)", 15000)
            step("  A has a 5 fps, quarter-size preview")

            pa.click("#screenTile [data-open]")
            wait_js(pb, "(" + SENDER_STATE + ")().some(s => s.active && s.fps === 30 && s.scale === 1)", 15000)
            wait_js(pa, "document.querySelector('#screenTile video') && document.querySelector('#screenTile video').videoWidth > 0", 20000)
            step("  full quality after Watch stream")

            step("A goes to the background (the game has focus)")
            pa.evaluate("() => { document.hasFocus = () => false; window.dispatchEvent(new Event('blur')); }")
            wait_js(pa, "document.documentElement.classList.contains('bg')", 5000)
            wait_js(pa, "!document.querySelector('#screenTile video')", 5000)
            wait_js(pb, "(" + SENDER_STATE + ")().every(s => !s.active)", 10000)
            step("  video let go, B's encoder for A is off")

            step("back in front, then PIN keeps it playing in the background")
            pa.evaluate("() => { delete document.hasFocus; window.dispatchEvent(new Event('focus')); }")
            wait_js(pa, "!document.documentElement.classList.contains('bg') && !!document.querySelector('#screenTile video')", 5000)
            wait_js(pb, "(" + SENDER_STATE + ")().some(s => s.active && s.fps === 30)", 10000)
            pa.click("#screenTile [data-pin]")
            pa.evaluate("() => { document.hasFocus = () => false; window.dispatchEvent(new Event('blur')); }")
            wait_js(pa, "document.documentElement.classList.contains('bg')", 5000)
            time.sleep(1.5)
            assert pa.evaluate("() => !!document.querySelector('#screenTile video') && !!document.querySelector('#screenTile video').srcObject")
            assert pb.evaluate("(" + SENDER_STATE + ")().some(s => s.active && s.fps === 30)")
            pa.evaluate("() => { delete document.hasFocus; window.dispatchEvent(new Event('focus')); }")
            step("  pinned stream kept playing")

            step("Close releases the video; stopping the share removes B's senders")
            pa.click("#screenTile [data-closestream]")
            wait_js(pa, "!document.querySelector('#screenTile')", 5000)
            wait_js(pb, "(" + SENDER_STATE + ")().every(s => !s.active)", 10000)
            pb.click("#shareBtn")
            wait_js(pb, "(" + SENDER_STATE + ")().length === 0", 10000)

            step("mute switches the mic track off")
            pa.click("#muteBtn")
            wait_js(pa, "window.__disnuts.gateOpen === false", 3000)
            pa.click("#muteBtn")

            assert not ea and not eb, (ea, eb)
            step("all good")
            br.close()
    finally:
        cleanup(home, srv)


if __name__ == "__main__":
    main()
