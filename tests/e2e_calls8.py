"""Browser check of bigger calls (not part of pytest; needs Playwright + Chromium).

    python tests/e2e_calls8.py [--server-python PATH] [--shots DIR]

Eight people in one voice channel (fake mics), one shares a fake 1080p "screen". Checks, in the real app:
  * all 8 connect to each other (7 connections each); the channel list says 8/8
  * a 9th person can't join: "Voice is full (8/8)..." and stays out of voice
  * before anyone clicks Watch, nobody gets video for the share (no receiving video track, 0 video bytes)
  * 4 people click Watch stream and get the picture; the sharer reports 4 watching and sends 4 video copies
  * the 5th sees "Stream full (4 watching)" and gets no video track
  * the 3 who never clicked still get no video at all
  * one of the 4 closes the stream: the 5th gets the freed spot by itself
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
from e2e_app import free_port, wait_js  # noqa: E402
from e2e_common import cleanup, launch, make_home, shots_dir  # noqa: E402

PW = "test password 1"
NAMES = ["sharer", "w1", "w2", "w3", "w4", "w5", "n6", "n7"]

TRACK_PCS = """() => { window.__pcs = []; var P = window.RTCPeerConnection;
  window.RTCPeerConnection = function (c) { var pc = new P(c); window.__pcs.push(pc); return pc; };
  window.RTCPeerConnection.prototype = P.prototype; }"""
# what this page receives as video: receiving video transceivers and video bytes/frames over all its connections
VIDEO_IN = """async () => { var tracks = 0, bytes = 0, frames = 0;
  for (const pc of window.__pcs) { if (pc.connectionState === 'closed') continue;
    pc.getTransceivers().forEach(t => { if (t.receiver.track.kind === 'video' && /recv/.test(t.currentDirection || '')) tracks++; });
    (await pc.getStats()).forEach(r => { if (r.type === 'inbound-rtp' && r.kind === 'video') { bytes += r.bytesReceived || 0; frames += r.framesDecoded || 0; } }); }
  return { tracks, bytes, frames }; }"""
# what the sharer sends as video: senders with a track, active, on a sending transceiver
VIDEO_OUT = """() => { var n = 0; window.__pcs.forEach(pc => { if (pc.connectionState === 'closed') return; pc.getTransceivers().forEach(t => {
  var s = t.sender; if (s.track && s.track.kind === 'video' && /send/.test(t.direction)) { var e = s.getParameters().encodings[0] || {}; if (e.active !== false) n++; } }); });
  return n; }"""
PLAYING = "document.querySelector('#screenTile video') && document.querySelector('#screenTile video').videoWidth > 0"


def step(m):
    print(f"[calls8] {m}", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--server-python", default=sys.executable)
    ap.add_argument("--shots", default=None)
    a = ap.parse_args()
    home = make_home("disnuts-calls8-")
    shots = shots_dir(a.shots, home)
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
            pages, errs = {}, []

            def signup(name):
                ctx = br.new_context(permissions=["microphone", "camera"], viewport={"width": 1280, "height": 800})
                pg = ctx.new_page()
                pg.on("pageerror", lambda e, n=name: errs.append(f"{n}: {e}"))
                pg.add_init_script(script=f"({TRACK_PCS})()")
                pg.goto(base + "/")
                pg.click("#gateTabs [data-tab=signup]")
                f = pg.locator("#signupForm")
                f.locator("[name=code]").fill(invite()); f.locator("[name=name]").fill(name)
                f.locator("[name=password]").fill(PW); f.locator("[name=password2]").fill(PW)
                f.locator(".go").click()
                pg.locator("#app").wait_for(state="visible", timeout=20000)
                return pg

            for n in NAMES + ["late"]:
                pages[n] = signup(n)
            step("8 signed up (+1 late)")

            step("8 join voice")
            for n in NAMES:
                pages[n].locator("[data-voice]").first.click()
                wait_js(pages[n], "window.__disnuts.voiceState === 'connected'", 20000)
            for n in NAMES:
                wait_js(pages[n], "window.__disnuts.connected === 7", 40000)
            step("  everyone has 7 connections")
            late = pages["late"]
            wait_js(late, "/8\\/8/.test(document.querySelector('[data-voice] .ct').textContent)", 10000)
            assert late.evaluate("() => document.querySelector('[data-voice] .ct').classList.contains('full')")
            late.locator("[data-voice]").first.click()
            wait_js(late, "document.getElementById('toast').textContent.indexOf('Voice is full (8/8)') === 0", 5000)
            assert late.evaluate("() => !window.__disnuts.inVoice")
            late.screenshot(path=str(shots / "calls8-voice-full.png"))
            step("  9th: " + late.evaluate("() => document.getElementById('toast').textContent"))

            step("sharer shares a fake 1080p30 screen")
            sh = pages["sharer"]
            sh.evaluate("""() => { navigator.mediaDevices.getDisplayMedia = () => navigator.mediaDevices.getUserMedia(
                { video: { width: { exact: 1920 }, height: { exact: 1080 }, frameRate: 30 }, audio: false }); }""")
            sh.click("#shareBtn"); sh.click("#sqGo")
            for n in NAMES[1:]:
                wait_js(pages[n], "!!document.querySelector('#screenTile [data-open]')", 15000)
            time.sleep(3)
            for n in NAMES[1:]:
                v = pages[n].evaluate(VIDEO_IN)
                assert v == {"tracks": 0, "bytes": 0, "frames": 0}, (n, v)
            assert sh.evaluate(VIDEO_OUT) == 0 and sh.evaluate("() => window.__disnuts.viewers") == 0
            pages["w1"].screenshot(path=str(shots / "calls8-not-watching.png"))
            step("  nobody gets video before clicking Watch: " + pages["w1"].evaluate("() => document.querySelector('#screenTile .sfull').textContent"))

            step("w1-w4 click Watch stream")
            for n in ("w1", "w2", "w3", "w4"):
                pages[n].click("#screenTile [data-open]")
            for n in ("w1", "w2", "w3", "w4"):
                wait_js(pages[n], PLAYING, 25000)
            wait_js(sh, "window.__disnuts.viewers === 4", 5000)
            assert sh.evaluate(VIDEO_OUT) == 4, sh.evaluate(VIDEO_OUT)
            step(f"  4 watching; sharer sends {sh.evaluate(VIDEO_OUT)} video copies")

            step("w5 clicks Watch stream: full")
            w5 = pages["w5"]
            wait_js(w5, "/Stream full \\(4 watching\\)/.test((document.querySelector('#screenTile .sfull') || {}).textContent || '')", 10000)
            w5.click("#screenTile [data-open]")
            wait_js(w5, "/spot frees up/.test((document.querySelector('#screenTile .sfull') || {}).textContent || '')", 10000)
            time.sleep(2)
            v = w5.evaluate(VIDEO_IN)
            assert v["tracks"] == 0 and v["bytes"] == 0, v
            assert sh.evaluate(VIDEO_OUT) == 4
            w5.screenshot(path=str(shots / "calls8-stream-full.png"))
            step("  w5: " + w5.evaluate("() => document.querySelector('#screenTile .sfull').textContent") + f" / video in {v}")

            for n in ("n6", "n7"):
                v = pages[n].evaluate(VIDEO_IN)
                assert v == {"tracks": 0, "bytes": 0, "frames": 0}, (n, v)
            step("  n6, n7 (never clicked): no video at all")

            step("w1 closes the stream: w5 gets the spot")
            pages["w1"].click("#screenTile [data-closestream]")
            wait_js(w5, PLAYING, 25000)
            wait_js(pages["w1"], "!document.querySelector('#screenTile')", 5000)
            time.sleep(1)
            assert pages["w1"].evaluate(VIDEO_IN)["tracks"] == 0
            assert sh.evaluate("() => window.__disnuts.viewers") == 4 and sh.evaluate(VIDEO_OUT) == 4
            sh.screenshot(path=str(shots / "calls8-sharer.png"))
            step("  w5 watching, w1 has no video track, sharer still at 4")

            step("stop sharing")
            sh.click("#shareBtn")
            wait_js(sh, "window.__disnuts.sharing === null", 5000)
            wait_js(w5, "!document.querySelector('#screenTile')", 10000)

            step("the old /hangout page follows the same rule (n7 moves there)")
            pages["n7"].click("#leaveBtn")
            wait_js(pages["n7"], "!window.__disnuts.inVoice", 5000)
            out = subprocess.run(cmd + ["hangout", "--for", "n7"], env=env, capture_output=True, text=True, encoding="utf-8").stdout
            code = re.search(r"#t=(\S+)", out).group(1)
            lg = br.new_context(permissions=["microphone", "camera"], viewport={"width": 1280, "height": 800}).new_page()
            lg.on("pageerror", lambda e: errs.append(f"legacy: {e}"))
            lg.add_init_script(script=f"({TRACK_PCS})()")
            lg.goto(base + "/hangout#t=" + code)
            wait_js(lg, "!document.getElementById('join').disabled", 10000)
            lg.click("#join")
            wait_js(lg, "window.__pcs.filter(pc => pc.connectionState === 'connected').length === 7", 40000)
            lg.evaluate("""() => { navigator.mediaDevices.getDisplayMedia = () => navigator.mediaDevices.getUserMedia(
                { video: { width: { exact: 1280 }, height: { exact: 720 }, frameRate: 30 }, audio: false }); }""")
            lg.click("#share")
            wait_js(pages["w2"], "!!document.querySelector('#screenTile [data-open]')", 15000)
            pages["w2"].click("#screenTile [data-open]")
            wait_js(pages["w2"], PLAYING, 25000)
            time.sleep(2)
            assert lg.evaluate(VIDEO_OUT) == 1, lg.evaluate(VIDEO_OUT)
            assert pages["n6"].evaluate(VIDEO_IN)["tracks"] == 0
            step("  legacy sharer: only the one who clicked Watch gets video")
            lg.click("#share")   # stop
            wait_js(pages["w2"], "!document.querySelector('#screenTile')", 10000)
            sh.click("#shareBtn"); sh.click("#sqGo")
            try:
                wait_js(lg, "document.getElementById('screen').videoWidth > 0", 25000)
            except TimeoutError:
                step(f"  DEBUG sharer viewers {sh.evaluate('() => window.__disnuts.viewers')} out {sh.evaluate(VIDEO_OUT)}; legacy in "
                     f"{lg.evaluate(VIDEO_IN)}; legacy says {lg.evaluate('() => document.getElementById(\'watching\').textContent')}")
                raise
            assert sh.evaluate("() => window.__disnuts.viewers") == 1
            step("  legacy watcher asks for the app's share and gets it")
            sh.click("#shareBtn")

            assert not errs, errs
            step("all good")
            br.close()
    finally:
        cleanup(home, srv)


if __name__ == "__main__":
    main()
