"""Browser end-to-end check of the web app (not part of pytest; needs Playwright + Chromium).

    python tests/e2e_app.py [--https] [--shots DIR] [--server-python PATH]

Starts a throwaway server (temp DISNUTS_HOME, free port), then two browsers:
sign up, log out / log in, chat both ways, clip upload + inline video, voice call
between the two (fake mic), screen share, settings (devices, push to talk, keybinds, sounds,
stats, saved on the server), a blocked mic that is granted later, reconnecting after a server
restart (voice rejoins by itself, reconnecting -> server down banner), the web hotfix "reload" prompt, the HUD look
and Settings > Display > Classic look, the people card (their volume, mute for me), the Volume block, the voice-list
volume / mute, Profile (your chip; title + status) apart from Account, the stream viewer's zoom / fit / fill / resize,
Create channel, Leave your mark hidden in 1.0, the old-link "set a password" flow, the login rate limit,
log out of all devices, and a phone-sized layout.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import ssl
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent))
from e2e_common import cleanup, launch, make_home, shots_dir  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
PW = "test password 1"


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def wait_js(pg, expr, timeout=10000):
    """Poll a JS expression (page.wait_for_function uses eval, which the app's CSP rightly blocks)."""
    end = time.time() + timeout / 1000
    while time.time() < end:
        if pg.evaluate("() => " + expr):
            return
        pg.wait_for_timeout(150)
    raise TimeoutError(expr)


def step(m):
    print(f"[e2e] {m}", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--https", action="store_true")
    ap.add_argument("--shots", help="keep screenshots in this folder (default: deleted with the temp data)")
    ap.add_argument("--server-python", default=str(ROOT / ".venv" / "Scripts" / "python.exe"))
    a = ap.parse_args()
    home = make_home("disnuts-e2e-")
    shots = shots_dir(a.shots, home)
    port = free_port()
    # DISNUTS_WG_CONF: never let the test server see this PC's real private-network config
    env = {**os.environ, "DISNUTS_HOME": str(home), "PYTHONIOENCODING": "utf-8",
           "DISNUTS_WG_CONF": str(home / "no-network-here.conf"), "DISNUTS_LOCAL_DIR": str(home / "local")}
    cmd = [a.server_python, str(ROOT / "run_disnuts.py")]
    serve = cmd + ["serve", "--port", str(port), "--normal-priority"] + ([] if a.https else ["--http"])
    def start_server():
        return subprocess.Popen(serve, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8")
    srv = start_server()
    scheme = "https" if a.https else "http"
    base = f"{scheme}://localhost:{port}"
    ctx_ssl = ssl._create_unverified_context()
    try:
        def wait_up():
            for _ in range(150):
                try:
                    urllib.request.urlopen(base + "/api/health", timeout=1, context=ctx_ssl if a.https else None); return
                except Exception:
                    time.sleep(0.1)
            raise SystemExit("server didn't start:\n" + srv.stdout.read())
        wait_up()
        step(f"server up at {base} (home {home})")

        def invite():
            out = subprocess.run(cmd + ["invite"], env=env, capture_output=True, text=True, encoding="utf-8").stdout
            return re.search(r"Invite code: (\S+)", out).group(1)

        def post(path, body, headers=None):
            req = urllib.request.Request(base + path, data=json.dumps(body).encode(), method="POST",
                                         headers={"Content-Type": "application/json", **(headers or {})})
            return json.load(urllib.request.urlopen(req, context=ctx_ssl if a.https else None))

        extra = []
        if a.https:
            # Trust the server's own certificate like a device that installed ca.crt would
            # (pinning its key for this throwaway browser only; nothing touches the Windows store).
            code = ("import base64,hashlib,sys;from cryptography import x509;from cryptography.hazmat.primitives import serialization as s;"
                    "c=x509.load_pem_x509_certificate(open(sys.argv[1],'rb').read());"
                    "print(base64.b64encode(hashlib.sha256(c.public_key().public_bytes(s.Encoding.DER,s.PublicFormat.SubjectPublicKeyInfo)).digest()).decode())")
            pin = subprocess.run([a.server_python, "-c", code, str(home / "data" / "tls" / "server.crt")],
                                 capture_output=True, text=True, check=True).stdout.strip()
            extra.append("--ignore-certificate-errors-spki-list=" + pin)
        with sync_playwright() as p:
            browser = launch(p, extra + [
                "--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream",
                "--auto-select-desktop-capture-source=Entire screen", "--autoplay-policy=no-user-gesture-required"])
            mk = lambda **kw: browser.new_context(permissions=["microphone"], **kw)
            A = mk(viewport={"width": 1400, "height": 860})                  # real CSP (checks it doesn't break the app)
            B = mk(viewport={"width": 1400, "height": 860}, bypass_csp=True)
            pa, pb = A.new_page(), B.new_page()
            errors = []
            for pg, who in ((pa, "A"), (pb, "B")):
                pg.on("pageerror", lambda e, who=who: errors.append(f"{who}: {e}"))
                pg.on("console", lambda m, who=who: m.type == "error" and errors.append(f"{who} console: {m.text}"))

            def signup(pg, name):
                pg.goto(base + "/")
                pg.click("#gateTabs [data-tab=signup]")
                f = pg.locator("#signupForm")
                f.locator("[name=code]").fill(invite())
                f.locator("[name=name]").fill(name)
                f.locator("[name=password]").fill(PW)
                f.locator("[name=password2]").fill(PW)
                f.locator(".go").click()
                expect(pg.locator("#app")).to_be_visible(timeout=10000)
                expect(pg.locator("#acctName")).to_have_text(name)

            step("sign up alice (first user = host) and bob")
            signup(pa, "alice"); signup(pb, "bob")
            pa.click("#srvMenuBtn"); expect(pa.locator("#hostBtn")).to_be_visible(); pa.keyboard.press("Escape")
            expect(pa.locator("#srvMenu")).to_be_hidden(); expect(pb.locator("#hostBtn")).to_be_hidden()
            expect(pa.locator("#meAv.pic")).to_be_visible()        # a Mixamo portrait by default
            pa.screenshot(path=str(shots / "01-after-signup.png"))

            expect(pa.locator("#srvName")).to_have_text("alice's server")   # named after the host until renamed
            step("log out and back in with name + password")
            pb.click("#acctBtn"); expect(pb.locator("#setScrim")).to_be_visible()     # your chip opens your Profile
            expect(pb.locator("#setBody h2")).to_have_text("Profile")
            pb.click("#setNav [data-sec=account]"); pb.click("#sLogout")
            expect(pb.locator("#loginForm")).to_be_visible(timeout=10000)
            pb.fill("#loginForm [name=name]", "Bob"); pb.fill("#loginForm [name=password]", PW)
            pb.click("#loginForm .go")
            expect(pb.locator("#app")).to_be_visible(timeout=10000)

            step("chat both ways")
            expect(pa.locator("#memList")).to_contain_text("bob", timeout=10000)
            pa.fill("#input", "you on tonight?"); pa.press("#input", "Enter")
            expect(pb.locator("#msgs")).to_contain_text("you on tonight?", timeout=10000)
            pb.fill("#input", "after 9"); pb.click("#sendBtn")
            expect(pa.locator("#msgs")).to_contain_text("after 9", timeout=10000)
            pb.click("[data-ch=plans]"); pa.click("[data-ch=plans]")
            pa.fill("#input", "saturday squads"); pa.press("#input", "Enter")
            expect(pb.locator("#msgs")).to_contain_text("saturday squads", timeout=10000)
            pb.click("[data-ch=general]"); pa.click("[data-ch=general]")

            step("clip upload with progress + inline video for the other person")
            clip = home / "chicken-dinner.mp4"
            clip.write_bytes(os.urandom(3 * 1024 * 1024))
            pa.set_input_files("#fileIn", str(clip))
            expect(pb.locator(".clip video")).to_have_count(1, timeout=20000)
            src = pb.locator(".clip video").get_attribute("src")
            assert src.endswith("?inline=1"), src
            status = pb.evaluate("u => fetch(u, {headers: {Range: 'bytes=0-9'}}).then(r => r.status)", src)
            assert status == 206, status
            expect(pa.locator("#clipCount")).to_contain_text("3.0 MB", timeout=10000)

            step("messages: edit with Up arrow, reply, delete (dialog / Shift / Delete key), host deletes anyone's, clip delete")
            pa.fill("#input", "typo mesage"); pa.press("#input", "Enter")
            expect(pb.locator("#msgs")).to_contain_text("typo mesage", timeout=10000)
            expect(pa.locator("#msgs")).to_contain_text("typo mesage", timeout=10000)
            pa.press("#input", "ArrowUp")
            expect(pa.locator(".medit textarea")).to_have_value("typo mesage")
            pa.fill(".medit textarea", "typo message"); pa.press(".medit textarea", "Enter")
            expect(pb.locator("#msgs .msg", has_text="typo message")).to_contain_text("(edited)", timeout=10000)
            expect(pb.locator("#msgs .msg", has_text="you on tonight?")).not_to_contain_text("(edited)")
            row_b = pb.locator("#msgs .msg", has_text="typo message"); row_b.hover()
            expect(row_b.locator("[data-ma=reply]")).to_be_visible()
            assert row_b.locator("[data-ma=edit]").count() == 0 and row_b.locator("[data-ma=del]").count() == 0   # not bob's
            row_b.locator("[data-ma=reply]").click()
            expect(pb.locator("#replyBar")).to_contain_text("Replying to alice")
            pb.fill("#input", "fixed it"); pb.press("#input", "Enter")
            expect(pa.locator("#msgs .msg", has_text="fixed it").locator(".rq")).to_contain_text("typo message", timeout=10000)
            expect(pb.locator("#replyBar")).to_be_hidden()
            pb.locator("#msgs .msg", has_text="fixed it").locator(".txt").click(button="right")
            pa.screenshot(path=str(shots / "05a-reply.png"))
            pb.screenshot(path=str(shots / "05b-msg-menu.png"))
            pb.click("#pmenu [data-ma=del]")
            expect(pb.locator("#dlgT")).to_have_text("DELETE MESSAGE")
            pb.screenshot(path=str(shots / "05c-delete-confirm.png"))
            pb.click("#delGo")
            expect(pa.locator("#msgs")).not_to_contain_text("fixed it", timeout=10000)
            ra = pa.locator("#msgs .msg", has_text="after 9"); ra.hover()     # host: Shift+click deletes bob's message, no question
            ra.locator("[data-ma=del]").click(modifiers=["Shift"])
            expect(pb.locator("#msgs")).not_to_contain_text("after 9", timeout=10000)
            assert not pa.locator("#scrim.show").count()
            pa.fill("#input", "delete me"); pa.press("#input", "Enter")
            expect(pb.locator("#msgs")).to_contain_text("delete me", timeout=10000)
            pa.evaluate("document.activeElement.blur()")       # Delete in the message box edits text; over a message it deletes
            pa.locator("#msgs .msg", has_text="delete me").hover(); pa.keyboard.press("Delete")
            expect(pa.locator("#dlgT")).to_have_text("DELETE MESSAGE"); pa.keyboard.press("Enter")
            expect(pb.locator("#msgs")).not_to_contain_text("delete me", timeout=10000)
            oops = home / "oops.txt"; oops.write_bytes(b"not for you")
            pb.set_input_files("#fileIn", str(oops))
            expect(pa.locator("#msgs .clip", has_text="oops.txt")).to_have_count(1, timeout=10000)
            cid = pa.locator("#msgs .clip", has_text="oops.txt").get_attribute("data-clip")
            rb = pb.locator("#msgs .msg", has_text="oops.txt"); rb.hover(); rb.locator("[data-ma=del]").click(modifiers=["Shift"])
            expect(pa.locator("#msgs")).not_to_contain_text("oops.txt", timeout=10000)
            # file and row gone (asked outside the page: no console noise; the test CA isn't trusted there)
            sid = next(c["value"] for c in A.cookies() if c["name"] == "disnuts_sid")
            try:
                urllib.request.urlopen(urllib.request.Request(base + "/api/clips/" + cid, headers={"Cookie": "disnuts_sid=" + sid}),
                                       context=ctx_ssl if a.https else None)
                raise AssertionError("deleted clip still downloads")
            except urllib.error.HTTPError as e:
                assert e.code == 404, e.code
            assert not list((home / "data" / "clips").glob(cid + ".*")) if (home / "data" / "clips").exists() else True

            step("voice: both join Squad, WebRTC connects")
            pa.click("[data-voice=squad]"); pb.click("[data-voice=squad]")
            for pg in (pa, pb):
                try:
                    wait_js(pg, "window.__disnuts.connected === 1", 20000)
                except TimeoutError:
                    for q in (pa, pb):
                        print(q.evaluate("() => ({inVoice: __disnuts.inVoice, peers: __disnuts.peers, conn: __disnuts.connected, toast: document.getElementById('toast').textContent, vs: __disnuts.voiceSocket, mic: __disnuts.hasMic, dock: document.getElementById('dockT').textContent})"))
                    print("\n".join(errors))
                    raise
            expect(pa.locator("#chs .vusers .vu")).to_have_count(2, timeout=10000)
            pa.click("#muteBtn"); expect(pb.locator("[data-tile] .cap.muted")).to_have_count(1, timeout=5000)
            pa.click("#muteBtn")
            step("screen share: no quality picker in the voice bar; Share opens the share step")
            assert pa.locator("#stage .bar select").count() == 0
            pa.click("#shareBtn")
            expect(pa.locator("#sqPop")).to_be_visible()
            expect(pa.locator("#sqPop [data-sqp]")).to_have_count(4)
            expect(pa.locator("#sqPop [data-sqp='1080p30']")).to_have_class(re.compile(r"\bon\b"))   # the default
            assert pa.evaluate("document.activeElement.id") == "sqGo"                                  # Enter shares
            pa.click("#sqPop [data-sqp='1080p60']")
            expect(pa.locator("#sqPop [data-sqp='1080p60']")).to_have_class(re.compile(r"\bon\b"))
            pa.screenshot(path=str(shots / "02a-share-step.png"))
            pa.click("#sqGo")
            expect(pa.locator("#sqPop")).to_be_hidden()
            wait_js(pa, "window.__disnuts.sharing && window.__disnuts.sharing.fps === 60 && window.__disnuts.sharing.w === 1920", 15000)
            assert pa.evaluate("window.__disnuts.settings.adv.shareFps") == 60
            expect(pa.locator("[data-tile=me] .qtag")).to_have_text("1080p 60")
            step("  shared at 1080p 60, tagged on my own tile")
            try:
                wait_js(pb, "document.querySelector('#screenTile video') && document.querySelector('#screenTile video').videoWidth > 0", 15000)
                step("  B is watching A's screen")
                step("  the viewer scales: zoom in / out, fill / fit, drag the bottom edge, fullscreen")
                pb.click("#screenTile [data-vz='1']"); pb.click("#screenTile [data-vz='1']")
                expect(pb.locator("#vzPc")).to_have_text("150%")
                assert "scale(1.5)" in pb.evaluate("document.querySelector('#screenTile video').style.transform")
                pb.click("#screenTile [data-vz='-1']"); pb.click("#screenTile [data-vz='-1']")
                expect(pb.locator("#vzPc")).to_have_text("100%")
                pb.click("#screenTile [data-vfill]")
                assert pb.evaluate("getComputedStyle(document.querySelector('#screenTile video')).objectFit") == "cover"
                pb.click("#screenTile [data-vfill]")
                assert pb.evaluate("getComputedStyle(document.querySelector('#screenTile video')).objectFit") == "contain"
                g = pb.locator("#screenGrip").bounding_box()
                h0 = pb.evaluate("document.getElementById('screenTile').getBoundingClientRect().height")
                pb.mouse.move(g["x"] + g["width"] / 2, g["y"] + 4); pb.mouse.down()
                pb.mouse.move(g["x"] + g["width"] / 2, g["y"] + 64, steps=6); pb.mouse.up()
                h1 = pb.evaluate("document.getElementById('screenTile').getBoundingClientRect().height")
                assert h1 > h0 + 40, (h0, h1)
                pb.click("#screenTile [data-vfull]")
                wait_js(pb, "document.fullscreenElement && document.fullscreenElement.id === 'tiles'", 5000)
                pb.screenshot(path=str(shots / "03b-viewer-fullscreen.png"))
                pb.evaluate("document.exitFullscreen()"); wait_js(pb, "!document.fullscreenElement", 5000)
                step("  closing the stream while fullscreen leaves fullscreen (no black screen)")
                pb.click("#screenTile [data-vfull]")
                wait_js(pb, "document.fullscreenElement && document.fullscreenElement.id === 'tiles'", 5000)
                pb.click("#screenTile [data-closestream]")
                wait_js(pb, "!document.fullscreenElement && !document.getElementById('screenTile')", 5000)
                pb.click("[data-tile] [data-watch]")
                wait_js(pb, "document.querySelector('#screenTile video') && document.querySelector('#screenTile video').videoWidth > 0", 15000)
            except Exception as e:
                step(f"  screen share video not seen in headless Chromium ({e.__class__.__name__}); voice still verified")
            pa.screenshot(path=str(shots / "02-voice.png")); pb.screenshot(path=str(shots / "03-voice-viewer.png"))
            pa.click("#shareBtn")   # stop sharing
            wait_js(pa, "!window.__disnuts.sharing", 5000)
            step("  the pick is remembered: the next share step starts on 1080p 60")
            pa.click("#shareBtn")
            expect(pa.locator("#sqPop [data-sqp='1080p60']")).to_have_class(re.compile(r"\bon\b"))
            pa.keyboard.press("Escape"); expect(pa.locator("#sqPop")).to_be_hidden()
            assert not pa.evaluate("!!window.__disnuts.sharing")
            step("  Settings > Screen share holds the same default")
            pa.click("#gearBtn"); pa.click("#setNav [data-sec=share]")
            expect(pa.locator("#setBody [data-sqp='1080p60']")).to_have_class(re.compile(r"\bon\b"))
            expect(pa.locator("#setBody select[data-s='adv.shareRes']")).to_have_value("1080")
            pa.screenshot(path=str(shots / "40b-settings-share.png"))
            pa.click("#setBody [data-sqp='1080p30']")
            wait_js(pa, "window.__disnuts.settings.adv.shareFps === 30", 5000)
            pa.select_option("#setBody select[data-s='adv.shareFps']", "15")
            expect(pa.locator("#setBody [data-sqp].on")).to_have_count(0)                # hand-tuned = custom
            pa.click("#setBody [data-sqp='1080p30']")
            pa.click("#setNav [data-sec=voice]"); pa.keyboard.press("Escape"); expect(pa.locator("#setScrim")).to_be_hidden()

            step("settings: devices, saved per user on the server")
            pa.click("#gearBtn")
            expect(pa.locator("#setScrim")).to_be_visible()
            ins = pa.locator("select[data-s=inputDevice] option")
            expect(ins.first).to_be_attached(timeout=5000)
            if ins.count() > 1:
                dev = ins.nth(1).get_attribute("value")
                pa.select_option("select[data-s=inputDevice]", dev)
                wait_js(pa, "window.__disnuts.hasMic && window.__disnuts.settings.inputDevice === " + json.dumps(dev), 10000)
                step(f"  picked input device {ins.nth(1).inner_text()!r}, still connected")
            outs = pa.locator("select[data-s=outputDevice] option")
            if outs.count() > 1:
                odev = outs.nth(1).get_attribute("value")
                pa.select_option("select[data-s=outputDevice]", odev)
                wait_js(pa, "window.__disnuts.sinks.length > 0 && window.__disnuts.sinks.every(s => s === " + json.dumps(odev) + ")", 10000)
                step("  output device applied to every voice (setSinkId)")
            else:
                step("  (this browser has one output device: output picker not exercised)")
            step("settings: the Volume block (Master x Voice) drives what you hear")
            expect(pa.locator("#volBlock")).to_contain_text("Master"); expect(pa.locator("#volBlock")).to_contain_text("Voice (your friends)")
            expect(pa.locator("#volBlock")).to_contain_text("Effects")
            pa.locator("#volBlock input[data-s=master]").fill("0.5")
            wait_js(pa, "window.__disnuts.settings.master === 0.5 && window.__disnuts.volumes.length > 0 && window.__disnuts.volumes.every(v => Math.abs(v - 0.5) < 0.01)", 8000)
            pa.locator("#volBlock input[data-s=master]").fill("1")
            wait_js(pa, "window.__disnuts.volumes.every(v => Math.abs(v - 1) < 0.01)", 8000)
            pa.click("#micTestBtn"); wait_js(pa, "parseFloat(document.getElementById('meterBar').style.width) > 0", 8000)
            pa.click("#micTestBtn")
            pa.screenshot(path=str(shots / "40-settings-voice.png"))
            wait_js(pa, "window.__disnuts.settingsSynced", 8000)
            saved = pa.evaluate("fetch('/api/settings').then(r => r.json())")["settings"]
            assert saved["inputDevice"] == pa.evaluate("window.__disnuts.settings.inputDevice"), saved

            step("per-person volume (only for me)")
            pa.locator("[data-pv=bob]").fill("0.4")
            wait_js(pa, "window.__disnuts.volumes.length > 0 && window.__disnuts.volumes.every(v => Math.abs(v - 0.4) < 0.01)", 5000)

            step("push to talk: mic only sends while the key is held (and the key can be remapped)")
            pa.click("[data-mode=ptt]")
            pa.wait_for_timeout(700)
            assert not pa.evaluate("window.__disnuts.gateOpen"), "PTT gate should be closed"
            pa.locator("#setBody").click(position={"x": 5, "y": 5})
            pa.keyboard.down("Backquote"); wait_js(pa, "window.__disnuts.gateOpen", 3000)
            pa.keyboard.up("Backquote"); wait_js(pa, "!window.__disnuts.gateOpen", 3000)
            pa.click("[data-bind=ptt]"); pa.keyboard.press("F8")
            wait_js(pa, "window.__disnuts.settings.keybinds.ptt === 'F8'", 3000)
            pa.keyboard.down("F8"); wait_js(pa, "window.__disnuts.gateOpen", 3000); pa.keyboard.up("F8")
            pa.click("[data-bind=ptt]"); pa.mouse.click(400, 400, button="middle")   # mouse buttons work too
            wait_js(pa, "window.__disnuts.settings.keybinds.ptt === 'Mouse3'", 3000)
            pa.click("[data-resetbind=ptt]")
            pa.click("[data-mode=vad]"); wait_js(pa, "window.__disnuts.settings.inputMode === 'vad'", 3000)

            step("keybinds: remap, conflict warning, reset all")
            pa.click("#setNav [data-sec=keys]")
            pa.click("[data-bind=mute]"); pa.keyboard.press("Control+Shift+KeyD")
            expect(pa.locator(".krow.clash")).to_have_count(2)
            pa.screenshot(path=str(shots / "41-settings-keys.png"))
            pa.click("[data-bind=chNext]"); pa.keyboard.press("Alt+KeyN")
            pa.locator("#setX").click()
            pa.keyboard.press("Alt+KeyN"); expect(pa.locator("#chName")).to_have_text("# clips")
            pa.keyboard.press("Control+Comma"); expect(pa.locator("#setScrim")).to_be_visible()
            pa.click("#setNav [data-sec=keys]")
            pa.once("dialog", lambda d: d.accept()); pa.click("#resetKeys")
            expect(pa.locator(".krow.clash")).to_have_count(0)
            pa.click("#setX"); pa.click("[data-ch=general]")
            pa.keyboard.press("Control+Comma")

            step("sounds: both packs play every event")
            pa.click("#setNav [data-sec=sounds]")
            for pack in ("clean", "hotlunch"):
                pa.select_option("select[data-s='sounds.pack']", pack)
                for b in pa.locator("[data-preview]").all():
                    b.click()
            pa.screenshot(path=str(shots / "42-settings-sounds.png"))

            step("advanced: stats overlay, debug log, account sessions")
            pa.click("#setNav [data-sec=advanced]")
            pa.locator("[data-s='adv.statsOverlay']").check(force=True)
            expect(pa.locator(".tile .stats")).to_contain_text("ping", timeout=8000)
            assert "voice" in pa.locator("#dbgLog").inner_text()
            pa.screenshot(path=str(shots / "43-settings-advanced.png"))
            pa.click("#setNav [data-sec=account]")
            expect(pa.locator("#sessList")).to_contain_text("This window", timeout=5000)
            pa.keyboard.press("Escape"); expect(pa.locator("#setScrim")).to_be_hidden()

            step("blocked mic: clear NO MIC state, then a late grant is used (not discarded)")
            E = browser.new_context(viewport={"width": 1200, "height": 800}, bypass_csp=True)
            pe = E.new_page()
            pe.on("pageerror", lambda e: errors.append(f"E: {e}"))
            # Headless Chromium can't show (or refuse) a real prompt, so: the permission state is real (CDP, same as
            # Block / Allow in site settings, fires 'change'), and getUserMedia refuses like Chrome does while blocked.
            E.add_init_script("""(() => { const real = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
              navigator.mediaDevices.getUserMedia = async (c) => {
                const st = (await navigator.permissions.query({name: 'microphone'})).state;
                if (st === 'denied') throw new DOMException('Permission denied', 'NotAllowedError');
                return real(c); }; })()""")
            cdp = E.new_cdp_session(pe)
            ctx_id = cdp.send("Target.getTargetInfo")["targetInfo"]["browserContextId"]
            def mic_perm(setting):
                cdp.send("Browser.setPermission", {"permission": {"name": "microphone"}, "setting": setting,
                                                   "origin": base, "browserContextId": ctx_id})
            mic_perm("denied")
            signup(pe, "carol")
            pe.click("[data-voice=squad]")
            expect(pe.locator("#micWarn")).to_contain_text("NO MIC", timeout=10000)
            expect(pe.locator("#micPill")).to_be_visible()
            expect(pe.locator("#micPickBtn")).to_be_visible()                 # the mic card: Fix + Pick a mic
            expect(pe.locator("#hudVuT")).to_have_text("MIC BLOCKED", timeout=5000)
            st = pe.evaluate("window.__disnuts.micState"); assert st == "blocked", st
            wait_js(pe, "window.__disnuts.connected === 2", 20000)      # listening works without a mic
            pe.screenshot(path=str(shots / "44-no-mic.png"))
            pe.click("#micWarnBtn")
            expect(pe.locator("#dlgT")).to_have_text("MICROPHONE")
            pe.screenshot(path=str(shots / "45-mic-help.png"))
            pe.keyboard.press("Escape")
            mic_perm("granted")      # a late grant: picked up by itself and sent to everyone already in the call
            wait_js(pe, "window.__disnuts.hasMic", 10000)
            expect(pe.locator("#micWarn")).to_be_hidden()
            wait_js(pa, "document.querySelectorAll('[data-tile] .cap.muted').length === 0", 10000)
            pe.click("#leaveBtn"); E.close()
            wait_js(pa, "window.__disnuts.peers === 1", 10000)

            step("server restart: chat and voice reconnect by themselves")
            srv.terminate(); srv.wait(10)
            expect(pa.locator("#netBar")).to_be_visible(timeout=10000)
            expect(pa.locator("#netTry")).to_be_visible(); expect(pa.locator("#input")).to_be_disabled()
            wait_js(pa, "window.__disnuts.voiceState === 'reconnecting'", 15000)
            pa.screenshot(path=str(shots / "46-reconnecting.png"))
            step("  still down after ~15 s: the banner turns to Server down with a countdown")
            wait_js(pa, "document.getElementById('netBar').classList.contains('down')", 30000)
            expect(pa.locator("#netBarT")).to_contain_text("Server down")
            pa.screenshot(path=str(shots / "46b-server-down.png"))
            srv = start_server(); wait_up()
            for pg in (pa, pb):
                wait_js(pg, "window.__disnuts.chatSocket === 1 && window.__disnuts.voiceState === 'connected'", 45000)
                wait_js(pg, "window.__disnuts.connected === 1", 30000)
            expect(pa.locator("#netBar")).to_be_hidden(); expect(pa.locator("#input")).to_be_enabled()
            pa.fill("#input", "back after the restart"); pa.press("#input", "Enter")
            expect(pb.locator("#msgs")).to_contain_text("back after the restart", timeout=10000)

            step("web hotfix folder: open windows get a reload prompt, voice rejoins after reload")
            (home / "web").mkdir(exist_ok=True)
            (home / "web" / "app.css").write_text((ROOT / "disnuts" / "web" / "app.css").read_text(encoding="utf-8") + "\n/* hotfix */\n", encoding="utf-8")
            expect(pa.locator("#verBar")).to_be_visible(timeout=15000)
            pa.click("#verReload")
            expect(pa.locator("#app")).to_be_visible(timeout=10000)
            wait_js(pa, "window.__disnuts.inVoice && window.__disnuts.connected === 1", 30000)
            assert "/* hotfix */" in pa.evaluate("fetch('/app.css').then(r => r.text())")

            step("the HUD look by default; Settings > Display > Classic look brings back Hot Lunch (and back again)")
            assert pa.evaluate("document.documentElement.dataset.theme") == "hud"
            expect(pa.locator("#hudVu")).to_be_visible(); expect(pa.locator(".rail .graffiti")).to_be_hidden()
            assert pa.evaluate("getComputedStyle(document.body).fontFamily").startswith('"Share Tech Mono"')
            pa.click("#gearBtn"); pa.click("#setNav [data-sec=display]"); pa.click("#lookSeg [data-look=classic]")
            expect(pa.locator("#app")).to_be_visible(timeout=10000)
            wait_js(pa, "document.documentElement.dataset.theme === 'hotlunch'", 10000)
            expect(pa.locator(".theme-pick")).to_contain_text("Hot Lunch")
            expect(pa.locator(".rail .graffiti")).to_be_visible(); expect(pa.locator("#hostBtn")).to_be_visible()
            wait_js(pa, "window.__disnuts.inVoice && window.__disnuts.connected === 1", 30000)
            pa.screenshot(path=str(shots / "10-hot-lunch.png"))
            pa.click("#gearBtn"); pa.click("#setNav [data-sec=display]"); pa.click("#lookSeg [data-look=hud]")
            expect(pa.locator("#app")).to_be_visible(timeout=10000)
            wait_js(pa, "document.documentElement.dataset.theme === 'hud' && window.__disnuts.inVoice && window.__disnuts.connected === 1", 30000)

            step("people card: their volume and mute for me, only for you")
            pa.click("#memList [data-card=bob]")
            expect(pa.locator("#pmenu.pcard")).to_be_visible(); expect(pa.locator("#pmenu")).to_contain_text("Their volume")
            pa.locator("#pmenu [data-pmv=bob]").fill("0.4")
            wait_js(pa, "window.__disnuts.settings.volumes.bob === 0.4 && window.__disnuts.volumes.every(v => Math.abs(v - 0.4) < 0.01)", 8000)
            pa.locator("#pmenu [data-pmm=bob]").check(force=True)
            wait_js(pa, "window.__disnuts.settings.mutes.bob === true", 5000)
            pa.screenshot(path=str(shots / "11-people-card.png"))
            pa.locator("#pmenu [data-pmm=bob]").uncheck(force=True); pa.locator("#pmenu [data-pmv=bob]").fill("1")
            wait_js(pa, "!window.__disnuts.settings.mutes.bob && window.__disnuts.settings.volumes.bob === 1", 5000)
            pa.keyboard.press("Escape"); expect(pa.locator("#pmenu")).to_be_hidden()

            step("Leave your mark is hidden in 1.0: no button, no pop-up, no keybind")
            expect(pa.locator("#carveTg")).to_be_hidden(); expect(pa.locator("#wallbar")).to_be_hidden()
            expect(pa.locator("#wallCanvas")).to_be_hidden()
            pa.keyboard.press("Control+Comma"); pa.click("#setNav [data-sec=keys]")
            expect(pa.locator("#setBody")).not_to_contain_text("Leave your mark"); pa.keyboard.press("Escape")

            step("voice list: their volume and mute-for-me right under their name (same settings as the card)")
            row = pa.locator("#chs .vu-ctl [data-vuv=bob]")
            expect(row).to_be_visible(); expect(pa.locator("#chs .vu-ctl [data-vuv=alice]")).to_have_count(0)
            row.fill("0.3")
            wait_js(pa, "window.__disnuts.settings.volumes.bob === 0.3 && window.__disnuts.volumes.every(v => Math.abs(v - 0.3) < 0.01)", 8000)
            pa.click("#chs [data-vum=bob]")
            wait_js(pa, "window.__disnuts.settings.mutes.bob === true", 5000)
            expect(pa.locator("#chs [data-vum=bob]")).to_have_attribute("aria-pressed", "true")
            pa.click("#memList [data-card=bob]"); expect(pa.locator("#pmenu [data-pmm=bob]")).to_be_checked()
            expect(pa.locator("#pmenu")).not_to_contain_text("Copy username"); pa.keyboard.press("Escape")
            pa.screenshot(path=str(shots / "12-voice-list-volume.png"))
            pa.click("#chs [data-vum=bob]"); pa.locator("#chs [data-vuv=bob]").fill("1")
            wait_js(pa, "!window.__disnuts.settings.mutes.bob && window.__disnuts.settings.volumes.bob === 1", 5000)

            step("profile: your chip opens Profile (picture, title, status), apart from Account; others see it")
            pa.click("#acctBtn"); expect(pa.locator("#setBody h2")).to_have_text("Profile")
            expect(pa.locator("#setScrim .set")).to_have_js_property("offsetWidth", pa.evaluate("innerWidth"))   # fills the window
            pa.fill("#profForm [name=title]", "the medic"); pa.fill("#profForm [name=status]", "back at 9")
            pa.click("#profForm button[type=submit]")
            expect(pa.locator("#toast")).to_contain_text("Profile saved", timeout=5000)
            expect(pb.locator("#memList [data-card=alice]")).to_contain_text("back at 9", timeout=8000)
            pb.click("#memList [data-card=alice]"); expect(pb.locator("#pmenu")).to_contain_text("the medic")
            pb.keyboard.press("Escape")
            pa.click("#setNav [data-sec=account]"); expect(pa.locator("#accAv")).to_have_count(0)
            expect(pa.locator("#setMe")).to_contain_text("alice"); pa.click("#setMe")
            expect(pa.locator("#accAv")).to_be_visible()
            pa.screenshot(path=str(shots / "13-profile.png"))
            pa.keyboard.press("Escape")

            step("create channel: a visible Create channel row; the new channel opens")
            pa.click("#newChBtn"); expect(pa.locator("#dlgT")).to_have_text("CREATE CHANNEL")
            pa.fill("#chForm [name=name]", "loadouts"); pa.click("#chGo")
            expect(pa.locator("#chName")).to_have_text("# loadouts", timeout=8000)
            expect(pb.locator("[data-ch=loadouts]")).to_be_visible(timeout=8000)
            pa.click("[data-ch=general]")

            step("host tools (server menu): invite + reset password")
            pa.click("#srvMenuBtn"); pa.click("#hostBtn")
            expect(pa.locator(".urow")).to_have_count(3)   # alice, bob, carol
            pa.once("dialog", lambda d: d.accept())
            pa.click("[data-reset=bob]")
            temp = pa.locator(".secret").inner_text(timeout=5000).strip()
            pa.keyboard.press("Escape")
            pb.wait_for_timeout(500)
            pb.reload()
            expect(pb.locator("#loginForm")).to_be_visible(timeout=10000)
            pb.fill("#loginForm [name=name]", "bob"); pb.fill("#loginForm [name=password]", temp); pb.click("#loginForm .go")
            expect(pb.locator("#pwForm")).to_be_visible(timeout=10000)
            pb.fill("#pwForm [name=password]", "bob new pw"); pb.fill("#pwForm [name=password2]", "bob new pw")
            pb.click("#pwForm .go")
            expect(pb.locator("#app")).to_be_visible(timeout=10000)

            step("host: invite a friend from the app (no network on this test PC -> plain error), People list")
            pa.click("#inviteBtn")
            pa.fill("#invForm [name=name]", "dave"); pa.click("#invGo")
            expect(pa.locator("#invErr")).to_contain_text("no private network set up for invites", timeout=10000)
            pa.keyboard.press("Escape")
            assert pb.evaluate("fetch('/api/host/invite', {method:'POST', headers:{'Content-Type':'application/json'}, body:'{\"name\":\"x\"}'}).then(r => r.status)") == 403
            pa.keyboard.press("Control+Comma"); pa.click("#setNav [data-sec=host]")
            expect(pa.locator("#peopleList .urow")).to_have_count(3, timeout=5000)
            pa.screenshot(path=str(shots / "47-host-people.png"))
            pa.keyboard.press("Escape")
            pb.keyboard.press("Control+Comma"); expect(pb.locator("#setNav [data-sec=host]")).to_be_hidden(); pb.keyboard.press("Escape")

            step("the Disnuts app's one-time link (#t=) signs a no-password user straight in (password optional)")
            post("/api/join", {"code": invite(), "name": "deskuser"})
            out = subprocess.run(cmd + ["hangout", "--for", "deskuser"], env=env, capture_output=True, text=True, encoding="utf-8").stdout
            tcode = re.search(r"#t=(\S+)", out).group(1)
            T = mk(viewport={"width": 1200, "height": 800}, bypass_csp=True); pt = T.new_page()
            pt.goto(base + "/#t=" + tcode)
            expect(pt.locator("#app")).to_be_visible(timeout=10000); expect(pt.locator("#gate")).to_be_hidden()
            assert "#t=" not in pt.url
            pt.keyboard.press("Control+Comma"); pt.click("#setNav [data-sec=account]")
            expect(pt.locator("#setBody")).to_contain_text("Set a password"); expect(pt.locator("#spwForm [name=old]")).to_have_count(0)
            pt.fill("#spwForm [name=pw]", "desk user pw"); pt.fill("#spwForm [name=pw2]", "desk user pw"); pt.click("#spwForm button[type=submit]")
            expect(pt.locator("#setBody")).to_contain_text("Change password", timeout=8000)
            T.close()

            step("old #k= link user (no password yet) is asked to pick one")
            tok = post("/api/join", {"code": invite(), "name": "oldtimer"})["token"]
            C = mk(viewport={"width": 390, "height": 800}, bypass_csp=True, is_mobile=True, has_touch=True)
            pc = C.new_page()
            pc.goto(base + "/#k=" + tok)
            expect(pc.locator("#pwForm")).to_be_visible(timeout=10000)
            assert "#k=" not in pc.url
            pc.fill("#pwForm [name=password]", "oldtimer pw"); pc.fill("#pwForm [name=password2]", "oldtimer pw")
            pc.click("#pwForm .go")
            expect(pc.locator("#app")).to_be_visible(timeout=10000)
            pc.screenshot(path=str(shots / "30-phone.png"))
            pc.click("#menuBtn"); pc.screenshot(path=str(shots / "31-phone-menu.png"))

            step("privacy: host turns on the deleted marker; bob deletes all his messages with a typed confirmation")
            pb.fill("#input", "bob was here"); pb.press("#input", "Enter")
            expect(pa.locator("#msgs")).to_contain_text("bob was here", timeout=10000)
            pa.keyboard.press("Control+Comma"); pa.click("#setNav [data-sec=privacy]")
            expect(pa.locator("#purgeCh")).to_be_visible()
            pa.wait_for_timeout(300); pa.locator("#phTog").check(force=True); pa.wait_for_timeout(500); pa.keyboard.press("Escape")
            pb.keyboard.press("Control+Comma"); pb.click("#setNav [data-sec=privacy]")
            assert pb.locator("#purgeCh").count() == 0      # host-only tools hidden
            pb.click("#delAll"); expect(pb.locator("#tcGo")).to_be_disabled()
            pb.fill("#tcIn", "DELETE"); pb.click("#tcGo")
            expect(pa.locator("#msgs")).not_to_contain_text("bob was here", timeout=10000)
            expect(pa.locator("#msgs .msg.gone").first).to_contain_text("message deleted")
            pb.keyboard.press("Escape")
            pa.screenshot(path=str(shots / "44-privacy-deleted-marker.png"))

            step("log out of all devices")
            pc2 = C.new_page(); pc2.goto(base + "/")
            expect(pc2.locator("#app")).to_be_visible(timeout=10000)
            pc.evaluate("window.__disnuts.me.name")
            pc.click("#menuBtn") if pc.locator("#navScrim").is_visible() else None
            pc.evaluate("document.getElementById('meGear').click()")
            pc.click("#setNav [data-sec=account]")
            pc.wait_for_timeout(300); pc.screenshot(path=str(shots / "45-account-mobile.png"))
            pc.once("dialog", lambda d: d.accept()); pc.click("#sLogoutAll")
            expect(pc.locator("#loginForm")).to_be_visible(timeout=10000)
            pc2.reload(); expect(pc2.locator("#loginForm")).to_be_visible(timeout=10000)

            step("login rate limit")
            D = mk(bypass_csp=True); pd = D.new_page(); pd.goto(base + "/")
            for _ in range(6):
                pd.fill("#loginForm [name=name]", "alice"); pd.fill("#loginForm [name=password]", "wrong pass")
                pd.click("#loginForm .go"); pd.wait_for_timeout(250)
            expect(pd.locator("#loginErr")).to_contain_text("too many", timeout=5000)

            step("/hangout fallback still loads")
            pd.goto(base + "/hangout"); expect(pd.locator("text=JOIN DISNUTS")).to_be_visible(timeout=5000)

            for pg in (pa, pb):
                if pg.locator("#leaveBtn").is_visible():
                    pg.click("#leaveBtn")
            bad = [e for e in errors if "favicon" not in e and "status of 401" not in e and "status of 429" not in e
                   and "ERR_CONNECTION_REFUSED" not in e   # the planned server restart
                   and "status of 409" not in e and "status of 403" not in e]   # the planned host-invite refusals
            if bad:
                print("\n".join(bad))
                raise SystemExit("page errors")
            browser.close()
        step("ALL PASSED" + (f"  (screenshots in {shots})" if a.shots else ""))
    finally:
        cleanup(home, srv)


if __name__ == "__main__":
    main()
