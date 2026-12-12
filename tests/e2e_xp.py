"""Browser end-to-end check of reactions + EBT-REWARDS (not part of pytest; needs Playwright + Chromium).

    python tests/e2e_xp.py [--shots DIR] [--server-python PATH]

A throwaway server (temp DISNUTS_HOME, 127.0.0.1, free port) and two headless browsers on the GPU:
alice posts, bob reacts from the message's React menu, and alice's EBT-REWARDS block updates live
(number, tube, LV plate, glint) with a "+10" beside that message's reactions row. Also: taking a
reaction back and adding it again pays nothing, reacting to yourself pays nothing, the people card
shows "LVL n", and the level reaches everyone when it changes.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent))
from e2e_common import cleanup, launch, make_home, shots_dir  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
PW = "test password 1"
GPU = ["--headless=new", "--use-angle=d3d11", "--ignore-gpu-blocklist", "--enable-gpu"]
THUMB, LAUGH, FIRE = "\U0001F44D", "\U0001F602", "\U0001F525"


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def step(m):
    print(f"[e2e-xp] {m}", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--shots", help="keep screenshots in this folder (default: deleted with the temp data)")
    ap.add_argument("--server-python", default=str(ROOT / ".venv" / "Scripts" / "python.exe"))
    a = ap.parse_args()
    home = make_home("disnuts-e2e-xp-")
    shots = shots_dir(a.shots, home)
    port = free_port()
    env = {**os.environ, "DISNUTS_HOME": str(home), "PYTHONIOENCODING": "utf-8",
           "DISNUTS_WG_CONF": str(home / "no-network-here.conf"), "DISNUTS_LOCAL_DIR": str(home / "local")}
    cmd = [a.server_python, str(ROOT / "run_disnuts.py")]
    srv = subprocess.Popen(cmd + ["serve", "--port", str(port), "--normal-priority", "--http"], env=env,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8")
    base = f"http://localhost:{port}"
    try:
        for _ in range(150):
            try:
                urllib.request.urlopen(base + "/api/health", timeout=1); break
            except Exception:
                time.sleep(0.1)
        else:
            raise SystemExit("server didn't start:\n" + srv.stdout.read())
        step(f"server up at {base}")

        def invite():
            out = subprocess.run(cmd + ["invite"], env=env, capture_output=True, text=True, encoding="utf-8").stdout
            return re.search(r"Invite code: (\S+)", out).group(1)

        def call(method, path, body=None, tok=None):
            req = urllib.request.Request(base + path, data=json.dumps(body).encode() if body is not None else None, method=method,
                                         headers={"Content-Type": "application/json", **({"Authorization": "Bearer " + tok} if tok else {})})
            return json.load(urllib.request.urlopen(req))

        with sync_playwright() as p:
            browser = launch(p, GPU + ["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream"])
            A = browser.new_context(viewport={"width": 1920, "height": 1080})
            B = browser.new_context(viewport={"width": 1920, "height": 1080})
            pa, pb = A.new_page(), B.new_page()
            errors = []
            for pg, who in ((pa, "A"), (pb, "B")):
                pg.on("pageerror", lambda e, who=who: errors.append(f"{who}: {e}"))
                pg.on("console", lambda m, who=who: m.type == "error" and "status of 401" not in m.text   # the gate's own /api/me
                      and errors.append(f"{who} console: {m.text}"))
                pg.on("response", lambda r, who=who: r.status >= 400 and ("/api/xp" in r.url or "reaction" in r.url)
                      and errors.append(f"{who}: {r.status} {r.url}"))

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

            step("sign up alice and bob; the EBT-REWARDS block starts at LV 1, 0 / 100")
            signup(pa, "alice"); signup(pb, "bob")
            for pg in (pa, pb):
                expect(pg.locator("#ebtBlock")).to_be_visible(timeout=10000)
                expect(pg.locator("#ebtNum")).to_have_text("0 / 100", timeout=10000)
                expect(pg.locator("#ebtLv")).to_have_text("LV 1")
            assert pa.locator(".side-foot #ebtBlock").count() == 1     # in the HUD's right column footer

            step("alice's first message of the day: +50")
            pa.fill("#input", "anyone up for squads after 9?"); pa.press("#input", "Enter")
            expect(pa.locator("#ebtNum")).to_have_text("50 / 100", timeout=10000)
            expect(pb.locator("#msgs")).to_contain_text("squads after 9", timeout=10000)
            assert pa.locator("#ebtTube").get_attribute("aria-valuenow") == "50"

            step("bob reacts from the React menu; alice's bar updates live with a +10 beside the reactions row")
            row_b = pb.locator("#msgs .msg", has_text="squads after 9"); row_b.hover()
            row_b.locator("[data-xp-react]").click()
            expect(pb.locator(".rx-pick")).to_be_visible()
            pb.locator(f".rx-pick [data-rx='{THUMB}']").click()
            expect(pb.locator(".rx-pick")).to_be_hidden()
            row_a = pa.locator("#msgs .msg", has_text="squads after 9")
            expect(row_a.locator(".rx .xp-plus")).to_have_text("+10", timeout=10000)
            expect(pa.locator("#ebtNum")).to_have_text("60 / 100")
            expect(pa.locator("#ebtBlock")).to_have_class(re.compile(r"\bglint\b"))
            expect(row_a.locator(f".rx-c[data-rx='{THUMB}']")).to_contain_text("1")
            expect(row_b.locator(f".rx-c[data-rx='{THUMB}']")).to_have_attribute("aria-pressed", "true")
            # the "+10" sits in the reactions row, below the text, never on top of it
            t, r = row_a.locator(".txt").bounding_box(), row_a.locator(".rx .xp-plus").bounding_box()
            assert r["y"] >= t["y"] + t["height"] - 1, (t, r)
            pa.screenshot(path=str(shots / "xp-earn-1920.png"))
            expect(row_a.locator(".rx .xp-plus")).to_have_count(0, timeout=5000)   # fades and goes

            step("take it back and add it again: the chip follows, the bar doesn't")
            row_b.locator(f".rx-c[data-rx='{THUMB}']").click()
            expect(pa.locator(f"#msgs .rx-c[data-rx='{THUMB}']")).to_have_count(0, timeout=10000)
            row_b.hover(); row_b.locator("[data-xp-react]").click(); pb.locator(f".rx-pick [data-rx='{THUMB}']").click()
            expect(row_a.locator(f".rx-c[data-rx='{THUMB}']")).to_contain_text("1", timeout=10000)
            pa.wait_for_timeout(600)
            expect(pa.locator("#ebtNum")).to_have_text("60 / 100")

            step("alice reacts to her own message: the chip shows, nothing is earned")
            row_a.hover(); row_a.locator("[data-xp-react]").click(); pa.locator(f".rx-pick [data-rx='{LAUGH}']").click()
            expect(row_a.locator(f".rx-c[data-rx='{LAUGH}']")).to_have_attribute("aria-pressed", "true", timeout=10000)
            pa.wait_for_timeout(600)
            expect(pa.locator("#ebtNum")).to_have_text("60 / 100")

            step("more friends: carol and dave (API) react; alice reaches LV 2 and bob's people card shows it")
            tok = {}
            for n in ("carol", "dave", "eve", "frank"):
                tok[n] = call("POST", "/api/join", {"code": invite(), "name": n})["token"]
            call("POST", "/api/messages", {"channel": "general", "text": "im in. bringing snacks"}, tok["carol"])
            pb.fill("#input", "same, after dinner"); pb.press("#input", "Enter")
            mid = int(row_a.get_attribute("data-id"))
            for n, e in (("carol", THUMB), ("dave", FIRE), ("eve", FIRE), ("frank", THUMB)):
                call("POST", f"/api/messages/{mid}/reactions", {"emoji": e}, tok[n])
            expect(pa.locator("#ebtLv")).to_have_text("LV 2", timeout=10000)      # 60 + 10 x 4 = 100
            expect(pa.locator("#ebtNum")).to_have_text("0 / 255")
            pa.fill("#input", "ok see you all at 9"); pa.press("#input", "Enter")
            mine = pa.locator("#msgs .msg", has_text="ok see you all at 9")
            expect(mine).to_have_count(1, timeout=10000)
            last = int(mine.get_attribute("data-id"))
            for n, e in (("carol", LAUGH), ("dave", THUMB)):
                call("POST", f"/api/messages/{last}/reactions", {"emoji": e}, tok[n])
            expect(pa.locator("#ebtNum")).to_have_text("14 / 255", timeout=10000)    # 7 + 7 (each friend's 2nd today)
            pa.wait_for_timeout(1800)
            pa.screenshot(path=str(shots / "xp-chat-1920.png"))
            pb.locator("#memList [data-card=alice]").click()
            expect(pb.locator("#pmenu .pc-lv")).to_have_text("LVL 2", timeout=10000)
            pb.screenshot(path=str(shots / "xp-people-1920.png"))
            pb.keyboard.press("Escape")
            pb.locator("#memList [data-card=bob]").click()
            expect(pb.locator("#pmenu .pc-lv")).to_have_text("LVL 1", timeout=10000)
            pb.keyboard.press("Escape")

            step("the React menu, open, for the screenshot; Escape closes it")
            rb = pb.locator("#msgs .msg", has_text="ok see you all"); rb.hover(); rb.locator("[data-xp-react]").click()
            expect(pb.locator(".rx-pick")).to_be_visible()
            pb.screenshot(path=str(shots / "xp-react-1920.png"))
            pb.keyboard.press("Escape")
            expect(pb.locator(".rx-pick")).to_be_hidden()

            step("the numbers come from the server: a reload shows the same")
            pa.reload()
            expect(pa.locator("#ebtNum")).to_have_text("14 / 255", timeout=10000)
            expect(pa.locator(f"#msgs .rx-c[data-rx='{FIRE}']")).to_contain_text("2", timeout=10000)
            assert pa.evaluate("() => getComputedStyle(document.querySelector('#ebtTube > i')).backgroundImage").startswith("linear-gradient")

            if errors:
                raise SystemExit("page errors:\n" + "\n".join(errors))
            browser.close()
        step("ALL PASSED")
    finally:
        cleanup(home, srv)


if __name__ == "__main__":
    main()
