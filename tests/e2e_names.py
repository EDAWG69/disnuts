"""Browser end-to-end check of display names (not part of pytest; needs Playwright + Chromium).

    python tests/e2e_names.py [--shots DIR] [--server-python PATH]

A throwaway server (temp DISNUTS_HOME, 127.0.0.1, free port) and two headless browsers on the GPU:
bob mentions alice with the @ picker, then alice renames herself in Settings > Profile. Without a
reload bob sees the new name on her old message, in the mention, in Members, on her people card
(with the login in small text) and in the @ picker; the login stays "alice". Taken names, a name
with @ and too many renames are refused with a clear line; an empty name goes back to the login.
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


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def step(m):
    print(f"[e2e-names] {m}", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--shots", help="keep screenshots in this folder (default: deleted with the temp data)")
    ap.add_argument("--server-python", default=str(ROOT / ".venv" / "Scripts" / "python.exe"))
    a = ap.parse_args()
    home = make_home("disnuts-e2e-names-")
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
                pg.on("pageerror", lambda e, who=who: (errors.append(f"{who}: {e}"), print(f"[e2e-names] page error {who}: {e}", flush=True)))
                pg.on("console", lambda m, who=who: m.type == "error" and not re.search(r"status of (401|400|429)", m.text)   # the gate's /api/me; the refusals checked below
                      and errors.append(f"{who} console: {m.text}"))
                pg.on("response", lambda r, who=who: r.status >= 400 and r.status != 401 and "/api/me/profile" not in r.url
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

            def rename(pg, name):
                pg.click("#acctBtn"); expect(pg.locator("#setBody h2")).to_have_text("Profile")
                pg.fill("#profForm [name=display_name]", name); pg.click("#profForm button[type=submit]")

            step("sign up alice and bob; bob mentions alice with the @ picker")
            signup(pa, "alice"); signup(pb, "bob")
            pa.fill("#input", "squads at 9?"); pa.press("#input", "Enter")
            expect(pb.locator("#msgs")).to_contain_text("squads at 9", timeout=10000)
            pb.click("#input"); pb.keyboard.type("in, @al")
            expect(pb.locator("#mnPick")).to_be_visible()
            expect(pb.locator("#mnPick .mp-r")).to_have_count(1)
            pb.keyboard.press("Enter")                                   # Enter picks; it doesn't send
            assert pb.input_value("#input") == "in, @alice ", pb.input_value("#input")
            pb.keyboard.type("bring snacks"); pb.keyboard.press("Enter")
            mention_b = pb.locator("#msgs .msg", has_text="bring snacks").locator(".mn")
            expect(mention_b).to_have_text("@alice", timeout=10000)
            expect(pa.locator("#msgs .mn.me")).to_have_text("@alice", timeout=10000)
            pb.screenshot(path=str(shots / "names-chat-before.png"))

            step("alice renames herself in Settings > Profile; bob sees it live, old messages included")
            n_members = []
            pb.on("request", lambda r: "/api/members" in r.url and n_members.append(r.url))
            rename(pa, "Sharpshooter Al")
            expect(pa.locator("#toast")).to_contain_text("Profile saved", timeout=5000)
            expect(pa.locator(".prof-n")).to_have_text("Sharpshooter Al")
            expect(pa.locator("#setBody .pc-l")).to_have_text("@alice")
            pa.screenshot(path=str(shots / "names-profile.png"))
            pa.keyboard.press("Escape")
            old = pb.locator("#msgs .msg", has_text="squads at 9")
            expect(old.locator(".who b")).to_have_text("Sharpshooter Al", timeout=5000)
            expect(mention_b).to_have_text("@Sharpshooter Al")
            expect(pb.locator("#memList [data-card=alice] .n")).to_have_text("Sharpshooter Al")
            expect(pa.locator("#acctName")).to_have_text("Sharpshooter Al")
            expect(pa.locator("#msgs .mn.me")).to_have_text("@Sharpshooter Al")
            assert not n_members, "the rename should arrive on the live socket, not by refetching members"
            assert pa.evaluate("window.__disnuts.me.name") == "alice"     # the login never changes
            pb.screenshot(path=str(shots / "names-chat-after.png"))

            step("bob's people card: display name, login in small text")
            pb.click("#memList [data-card=alice]")
            expect(pb.locator("#pmenu .pm-h")).to_have_text("Sharpshooter Al")
            expect(pb.locator("#pmenu .pc-l")).to_have_text("@alice")
            pb.screenshot(path=str(shots / "names-card.png"))
            pb.keyboard.press("Escape")

            step("the @ picker finds her by the new name (and still by the login); the message stores the login")
            pb.click("#input"); pb.keyboard.type("gg @sharp")
            expect(pb.locator("#mnPick .mp-n")).to_have_text(["Sharpshooter Al"])
            expect(pb.locator("#mnPick .mp-l")).to_have_text(["@alice"])
            pb.screenshot(path=str(shots / "names-picker.png"))
            pb.keyboard.press("Tab")
            assert pb.input_value("#input") == "gg @Sharpshooter Al ", pb.input_value("#input")
            pb.keyboard.press("Enter")
            expect(pb.locator("#msgs .msg", has_text="gg").locator(".mn")).to_have_text("@Sharpshooter Al", timeout=10000)
            last = pb.evaluate("fetch('/api/messages?channel=general').then(r => r.json()).then(j => j.messages.slice(-1)[0].text)")
            assert last == "gg @alice", last
            pb.fill("#input", "x @al"); expect(pb.locator("#mnPick")).to_be_visible()
            pb.keyboard.press("Escape"); expect(pb.locator("#mnPick")).to_be_hidden()
            assert pb.input_value("#input") == "x @al"; pb.fill("#input", "")

            step("rules: a taken name and @ are refused with a clear line")
            rename(pb, "SHARPSHOOTER al")
            expect(pb.locator("#profErr")).to_contain_text("already called", timeout=5000)
            pb.fill("#profForm [name=display_name]", "@bob"); pb.click("#profForm button[type=submit]")
            expect(pb.locator("#profErr")).to_contain_text("@", timeout=5000)
            pb.keyboard.press("Escape")

            step("empty goes back to the login, live")
            rename(pa, "")
            expect(pa.locator("#toast")).to_contain_text("Profile saved", timeout=5000)
            pa.keyboard.press("Escape")
            expect(old.locator(".who b")).to_have_text("alice", timeout=5000)
            expect(pb.locator("#memList [data-card=alice] .n")).to_have_text("alice")

            step("too many renames in a minute: told to wait")
            for i in range(3):                                           # 2 renames so far: 5 in all
                rename(pa, f"Al {i}"); expect(pa.locator("#toast")).to_contain_text("Profile saved", timeout=5000)
                expect(pb.locator("#memList [data-card=alice] .n")).to_have_text(f"Al {i}", timeout=5000)
                pa.keyboard.press("Escape"); pa.wait_for_timeout(150)
            rename(pa, "Al 5")
            expect(pa.locator("#profErr")).to_contain_text("try again", timeout=5000)
            pa.keyboard.press("Escape")

            step("a reload shows the same")
            pb.reload()
            expect(pb.locator("#msgs .msg", has_text="squads at 9").locator(".who b")).to_have_text("Al 2", timeout=10000)

            if errors:
                raise SystemExit("page errors:\n" + "\n".join(errors))
            browser.close()
        step("ALL PASSED")
    finally:
        cleanup(home, srv)


if __name__ == "__main__":
    main()
