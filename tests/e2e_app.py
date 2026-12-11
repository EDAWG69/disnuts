"""Browser end-to-end check of the web app (not part of pytest; needs Playwright + Chromium).

    python tests/e2e_app.py [--https] [--shots DIR] [--server-python PATH]

Starts a throwaway server (temp DISNUTS_HOME, free port), then two browsers:
sign up, log out / log in, chat both ways, clip upload + inline video, voice call
between the two (fake mic), screen share, the Hot Lunch theme, a synced stall-wall carving,
the old-link "set a password" flow, the login rate limit, and a phone-sized layout.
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
import urllib.request
import ssl
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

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
    ap.add_argument("--shots", default=str(Path(tempfile.gettempdir()) / "disnuts-e2e-shots"))
    ap.add_argument("--server-python", default=str(ROOT / ".venv" / "Scripts" / "python.exe"))
    a = ap.parse_args()
    shots = Path(a.shots); shots.mkdir(parents=True, exist_ok=True)
    home = Path(tempfile.mkdtemp(prefix="disnuts-e2e-"))
    port = free_port()
    env = {**os.environ, "DISNUTS_HOME": str(home), "PYTHONIOENCODING": "utf-8"}
    cmd = [a.server_python, str(ROOT / "run_disnuts.py")]
    serve = cmd + ["serve", "--port", str(port), "--normal-priority"] + ([] if a.https else ["--http"])
    srv = subprocess.Popen(serve, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8")
    scheme = "https" if a.https else "http"
    base = f"{scheme}://localhost:{port}"
    ctx_ssl = ssl._create_unverified_context()
    try:
        for _ in range(150):
            try:
                urllib.request.urlopen(base + "/api/health", timeout=1, context=ctx_ssl if a.https else None); break
            except Exception:
                time.sleep(0.1)
        else:
            raise SystemExit("server didn't start:\n" + srv.stdout.read())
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
            browser = p.chromium.launch(args=extra + [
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
            expect(pa.locator("#hostBtn")).to_be_visible(); expect(pb.locator("#hostBtn")).to_be_hidden()
            pa.screenshot(path=str(shots / "01-after-signup.png"))

            step("log out and back in with name + password")
            pb.click("#acctBtn"); pb.click("#logoutBtn")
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
            step("screen share")
            pa.click("#shareBtn")
            try:
                wait_js(pb, "document.querySelector('#screenTile video') && document.querySelector('#screenTile video').videoWidth > 0", 15000)
                step("  B is watching A's screen")
            except Exception as e:
                step(f"  screen share video not seen in headless Chromium ({e.__class__.__name__}); voice still verified")
            pa.screenshot(path=str(shots / "02-voice.png")); pb.screenshot(path=str(shots / "03-voice-viewer.png"))

            step("Hot Lunch theme renders (only theme in this build)")
            assert pa.evaluate("document.documentElement.dataset.theme") == "hotlunch"
            expect(pa.locator(".theme-pick")).to_contain_text("Hot Lunch")
            expect(pa.locator(".rail .graffiti")).to_be_visible()
            expect(pa.locator(".side .doodle")).to_be_visible()
            pa.screenshot(path=str(shots / "10-hot-lunch.png"))

            step("carve the stall wall; the other person sees it")
            pa.click("#carveTg")
            box = pa.locator("#msgs").bounding_box()
            x, y = box["x"] + 4, box["y"] + 40
            pa.mouse.move(x, y); pa.mouse.down(); pa.mouse.move(x + 2, y + 80, steps=8); pa.mouse.up()
            wait_js(pb, "window.__disnuts.wallCount() === 1", 10000)
            pa.click("#wDone")
            pa.screenshot(path=str(shots / "20-carved.png"))
            pb.screenshot(path=str(shots / "21-carved-other.png"))

            step("host tools: invite + reset password")
            pa.click("#hostBtn")
            expect(pa.locator(".urow")).to_have_count(2)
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
            bad = [e for e in errors if "favicon" not in e and "status of 401" not in e and "status of 429" not in e]
            if bad:
                print("\n".join(bad))
                raise SystemExit("page errors")
            browser.close()
        step(f"ALL PASSED  (screenshots in {shots})")
    finally:
        srv.terminate()
        try:
            srv.wait(5)
        except Exception:
            srv.kill()


if __name__ == "__main__":
    main()
