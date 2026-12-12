"""Browser check of the recorded sound pack (not part of pytest; needs Playwright + Chromium).

    python tests/e2e_sfx.py [--server-python PATH]

In the real app, headless Chromium:
  * nothing from kit/sfx/ loads at startup; the first sound fetches the pack once
  * every event plays its recording (decoded in Chromium), Settings > Sounds previews included
  * the Effects volume sets the gain; an event switched off stays silent (preview still plays)
  * Classic sounds (Clean, Hot Lunch) play the synth
  * a missing file (404) or a broken one falls back to the classic synth for that event only
  * the sounds' AudioContext follows the output device (setSinkId called)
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
from e2e_common import cleanup, launch, make_home  # noqa: E402

PW = "test password 1"
EVENTS = re.findall(r'\["(\w+)", "', re.search(r"var SFX_EVENTS = \[(.*?)\];",
                    (ROOT / "disnuts" / "web" / "app.js").read_text(encoding="utf-8"), re.S).group(1))

# Count gain nodes and setSinkId calls (sounds go through a GainNode set to the Effects volume).
HOOKS = """() => { window.__gains = []; window.__sinks = 0;
  var G = BaseAudioContext.prototype.createGain;
  BaseAudioContext.prototype.createGain = function () { var g = G.call(this); window.__gains.push(g); return g; };
  if (AudioContext.prototype.setSinkId) { var S = AudioContext.prototype.setSinkId;
    AudioContext.prototype.setSinkId = function (id) { window.__sinks++; return S.call(this, id); }; } }"""

DECODE_ALL = """async (evs) => { var out = {}; var ctx = new OfflineAudioContext(1, 48000, 48000);
  for (var ev of evs) { var b = await (await fetch('/kit/sfx/' + ev + '.webm')).arrayBuffer();
    var buf = await ctx.decodeAudioData(b), d = buf.getChannelData(0), pk = 0;
    for (var i = 0; i < d.length; i++) pk = Math.max(pk, Math.abs(d[i]));
    out[ev] = { dur: buf.duration, peak: pk, first: Math.abs(d[0]) }; }
  return out; }"""


def step(m):
    print(f"[sfx] {m}", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--server-python", default=sys.executable)
    a = ap.parse_args()
    home = make_home("disnuts-sfx-")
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

    def played(pg):
        return pg.evaluate("() => window.__disnutsSfx.played.slice()")

    def preview(pg, ev):
        pg.click(f"[data-preview={ev}]")

    try:
        with sync_playwright() as p:
            br = launch(p, ["--autoplay-policy=no-user-gesture-required", "--use-angle=d3d11", "--ignore-gpu-blocklist"])
            ctx = br.new_context(viewport={"width": 1300, "height": 860})
            pg = ctx.new_page()
            errs, sfx_reqs = [], []
            pg.on("pageerror", lambda e: errs.append(str(e)))
            pg.on("request", lambda r: sfx_reqs.append(r.url) if "/kit/sfx/" in r.url else None)
            pg.add_init_script(script=f"({HOOKS})()")
            pg.goto(base + "/")
            pg.click("#gateTabs [data-tab=signup]")
            f = pg.locator("#signupForm")
            f.locator("[name=code]").fill(invite()); f.locator("[name=name]").fill("alice")
            f.locator("[name=password]").fill(PW); f.locator("[name=password2]").fill(PW)
            f.locator(".go").click()
            pg.locator("#app").wait_for(state="visible", timeout=15000)
            pg.wait_for_timeout(1500)

            step("startup: nothing from kit/sfx/ is fetched")
            assert not sfx_reqs, sfx_reqs
            assert pg.evaluate("() => window.__disnutsSfx.loaded()") == 0

            step("every file decodes in Chromium: short, under the -1 dBFS ceiling, clean start")
            info = pg.evaluate(DECODE_ALL, EVENTS)
            for ev, d in info.items():
                assert 0.02 < d["dur"] < 0.7, (ev, d)
                assert 0.05 < d["peak"] <= 0.95, (ev, d)
                assert d["first"] < 0.01, (ev, d)
            sfx_reqs.clear()

            step("Settings > Sounds: the recorded pack is the default; every preview plays its file")
            pg.keyboard.press("Control+Comma")
            pg.click("#setNav [data-sec=sounds]")
            assert pg.locator("select[data-s='sounds.pack']").input_value() == "recorded"
            for ev in EVENTS:
                preview(pg, ev)
            wait_js(pg, f"window.__disnutsSfx.played.filter(x => /:file$/.test(x)).length >= {len(EVENTS)}", 8000)
            got = {x.split(":")[0] for x in played(pg) if x.endswith(":file")}
            assert got == set(EVENTS), set(EVENTS) - got
            assert pg.evaluate("() => window.__disnutsSfx.loaded()") == len(EVENTS)
            n_req = len(sfx_reqs)
            assert n_req == len(EVENTS), n_req
            for ev in EVENTS[:3]:
                preview(pg, ev)
            pg.wait_for_timeout(400)
            assert len(sfx_reqs) == n_req, "the pack is fetched once, then reused"
            assert pg.evaluate("() => window.__sinks") >= 1, "sounds' AudioContext never got the output device"

            step("Effects volume sets the gain of the next sound")
            pg.evaluate("""() => { var r = document.querySelector("[data-s='sounds.volume']"); r.value = '0.2';
                r.dispatchEvent(new Event('input', { bubbles: true })); r.dispatchEvent(new Event('change', { bubbles: true })); }""")
            preview(pg, "join")
            pg.wait_for_timeout(200)
            g = pg.evaluate("() => window.__gains[window.__gains.length - 1].gain.value")
            assert abs(g - 0.2) < 0.01, g
            assert abs(pg.evaluate("() => window.__disnutsSfx.gain()") - 0.2) < 0.01

            step("an event switched off stays silent; its preview still plays")
            pg.locator("[data-s='sounds.events.message']").uncheck(force=True)
            before = len(played(pg))
            pg.evaluate("() => window.__disnutsSfx.play('message')")
            pg.wait_for_timeout(300)
            assert len(played(pg)) == before, "a switched-off event played"
            preview(pg, "message")
            wait_js(pg, f"window.__disnutsSfx.played.length > {before}", 3000)
            pg.locator("[data-s='sounds.events.message']").check(force=True)
            pg.evaluate("() => window.__disnutsSfx.play('message')")
            wait_js(pg, f"window.__disnutsSfx.played.length > {before + 1}", 3000)

            step("Classic sounds: Clean and Hot Lunch play the synth")
            for pack in ("clean", "hotlunch"):
                pg.select_option("select[data-s='sounds.pack']", pack)
                for ev in EVENTS:
                    preview(pg, ev)
                wait_js(pg, f"window.__disnutsSfx.played.filter(x => x.endsWith(':synth:{pack}')).length >= {min(len(EVENTS), 40)}", 5000)
            pg.select_option("select[data-s='sounds.pack']", "off")
            assert pg.locator("[data-preview=join]").is_disabled()
            pg.select_option("select[data-s='sounds.pack']", "recorded")
            pg.keyboard.press("Escape")

            step("a missing file (404) and a broken file fall back to the classic synth, that event only")
            ctx2 = br.new_context(viewport={"width": 1300, "height": 860})
            ctx2.route("**/kit/sfx/mute.webm*", lambda r: r.fulfill(status=404, body="not found"))
            ctx2.route("**/kit/sfx/unmute.webm*", lambda r: r.fulfill(status=200, body=b"not audio at all", content_type="audio/webm"))
            p2 = ctx2.new_page()
            p2.on("pageerror", lambda e: errs.append("p2: " + str(e)))
            p2.goto(base + "/")
            p2.locator("#gateTabs [data-tab=login]").click()
            lf = p2.locator("#loginForm")
            lf.locator("[name=name]").fill("alice"); lf.locator("[name=password]").fill(PW)
            lf.locator(".go").click()
            p2.locator("#app").wait_for(state="visible", timeout=15000)
            p2.keyboard.press("Control+Comma")
            p2.click("#setNav [data-sec=sounds]")
            assert p2.locator("select[data-s='sounds.pack']").input_value() == "recorded"
            for ev in ("mute", "unmute", "join"):
                p2.click(f"[data-preview={ev}]")
            wait_js(p2, "window.__disnutsSfx.played.length >= 3", 5000)
            pl = p2.evaluate("() => window.__disnutsSfx.played.slice()")
            assert "mute:synth:clean" in pl and "unmute:synth:clean" in pl and "join:file" in pl, pl
            p2.click("[data-preview=mute]")
            wait_js(p2, "window.__disnutsSfx.played.length >= 4", 3000)
            assert p2.evaluate("() => window.__disnutsSfx.played[3]") == "mute:synth:clean"
            assert p2.evaluate("() => window.__disnutsSfx.failed.mute && window.__disnutsSfx.failed.unmute && !window.__disnutsSfx.failed.join")

            assert not errs, errs
            step("all good")
            br.close()
    finally:
        cleanup(home, srv)


if __name__ == "__main__":
    main()
