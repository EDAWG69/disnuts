"""Browser check of channel management (not part of pytest; needs Playwright + Chromium).

    python tests/e2e_channels.py [--shots DIR] [--server-python PATH]

Throwaway server, two browsers (host + member): create a text channel, a voice channel and a
category from the "+" buttons, see them appear live in the other window, edit and reorder from the
right-click menu and the "..." button, delete with the confirm dialog, server name + icon, the
server list strip and its "Add a server" dialogs.
"""
from __future__ import annotations

import argparse
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent))
from e2e_common import cleanup, launch, make_home, shots_dir  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
PW = "test password 1"
PNG_1PX = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000"
                        "1f15c4890000000d49444154789c63f8cfc0f01f0005000201a5d4"
                        "1b6c0000000049454e44ae426082")



def wait_js(pg, expr, timeout=10000):
    """Poll a JS expression (wait_for_function uses eval, which the app's CSP blocks)."""
    end = time.time() + timeout / 1000
    while time.time() < end:
        if pg.evaluate("() => " + expr):
            return
        pg.wait_for_timeout(150)
    raise TimeoutError(expr)

def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def step(msg):
    print(f"[e2e] {msg}", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--shots", help="keep screenshots in this folder (default: deleted with the temp data)")
    ap.add_argument("--server-python", default=sys.executable)
    a = ap.parse_args()
    home = make_home("disnuts-e2e-ch-")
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

        def invite():
            out = subprocess.run(cmd + ["invite"], env=env, capture_output=True, text=True, encoding="utf-8").stdout
            return re.search(r"Invite code: (\S+)", out).group(1)

        with sync_playwright() as p:
            browser = launch(p)
            A = browser.new_context(viewport={"width": 1400, "height": 860})
            B = browser.new_context(viewport={"width": 1400, "height": 860})
            pa, pb = A.new_page(), B.new_page()
            errors = []
            for pg, who in ((pa, "A"), (pb, "B")):
                pg.on("pageerror", lambda e, who=who: errors.append(f"{who}: {e}"))
                pg.on("console", lambda m, who=who: m.type == "error" and "status of 401" not in m.text   # the login page's first /api/me
                      and errors.append(f"{who} console: {m.text}"))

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

            step("sign up host + member")
            signup(pa, "alice"); signup(pb, "bob")
            expect(pa.locator('#chs [data-ch="general"]')).to_be_visible()
            expect(pa.locator('#chs [data-voice="squad"]')).to_be_visible()
            expect(pa.locator("#srvBtn")).to_be_visible(); expect(pb.locator("#srvBtn")).to_be_hidden()
            pa.screenshot(path=str(shots / "01-start.png"))

            step("member creates a text channel from the + next to TEXT; host sees it live")
            pb.locator('#chs .gadd[data-new="text"]').first.click()
            pb.fill("#chForm [name=name]", "Raid Night")
            pb.fill("#chForm [name=topic]", "tuesdays")
            pb.screenshot(path=str(shots / "02-create-dialog.png"))
            pb.click("#chGo")
            expect(pb.locator("#chName")).to_have_text("# raid-night", timeout=5000)
            expect(pb.locator("#chTopic")).to_have_text("tuesdays")
            expect(pa.locator('#chs [data-ch="raid-night"]')).to_be_visible(timeout=5000)

            step("voice channel from the + next to VOICE, keyboard only")
            pa.locator('#chs .gadd[data-new="voice"]').first.focus()
            pa.keyboard.press("Enter")
            expect(pa.locator("#chForm input[name=kind][value=voice]")).to_be_checked()
            pa.keyboard.type("duos")
            pa.keyboard.press("Enter")
            expect(pb.locator('#chs [data-voice="duos"]')).to_be_visible(timeout=5000)

            step("create a category, move the channel into it")
            pa.click('#chs [data-newcat]')
            pa.fill("#catForm [name=name]", "Games")
            pa.click("#catGo")
            expect(pb.locator("#chs .grp.cat")).to_contain_text("Games", timeout=5000)
            pb.locator('#chs [data-ch="raid-night"]').click(button="right")
            pb.click('#pmenu [data-cm="edit"]')
            pb.select_option("#chForm [name=cat]", label="Games")
            pb.fill("#chForm [name=name]", "raids")
            pb.click("#chGo")
            expect(pa.locator('#chs .grp.cat ~ .chw [data-ch="raids"]')).to_be_visible(timeout=5000)
            expect(pb.locator("#chName")).to_have_text("# raids", timeout=5000)

            step("member can't edit #general (no menu); host reorders with Move down")
            pb.locator('#chs [data-ch="general"]').click(button="right")
            expect(pb.locator("#pmenu")).to_be_hidden()
            pa.locator('#chs [data-ch="general"]').hover()
            pa.locator('#chs .chw:has([data-ch="general"]) .chm').click()
            pa.click('#pmenu [data-cm="down"]')
            expect(pb.locator('#chs .chw [data-ch]').first).to_have_attribute("data-ch", "clips", timeout=5000)

            step("delete a channel with the confirm dialog; the member in it lands on #general")
            pa.locator('#chs [data-ch="raids"]').click(button="right")
            pa.click('#pmenu [data-cm="del"]')
            expect(pa.locator("#dlgT")).to_have_text("DELETE CHANNEL")
            pa.screenshot(path=str(shots / "03-delete-confirm.png"))
            pa.click("#chDelGo")
            expect(pb.locator('#chs [data-ch="raids"]')).to_have_count(0, timeout=5000)
            expect(pb.locator("#chName")).to_have_text("# general", timeout=5000)

            step("delete the category; rename the server and give it an icon")
            pa.locator("#chs .grp.cat").click(button="right")
            pa.click('#pmenu [data-km="del"]')
            pa.click("#catDelGo")
            expect(pb.locator("#chs .grp.cat")).to_have_count(0, timeout=5000)
            pa.click("#srvBtn")
            pa.fill("#svForm [name=name]", "Lunch Room")
            icon = home / "icon.png"; icon.write_bytes(PNG_1PX)
            pa.set_input_files("#svFile", str(icon))
            expect(pa.locator("#svRm")).to_be_visible(timeout=5000)
            pa.click("#svGo")
            expect(pb.locator("#srvName")).to_have_text("Lunch Room", timeout=5000)
            expect(pb.locator("#srvs .svicon.on img")).to_be_attached(timeout=5000)
            # one server: the strip stays hidden and the HUD header shows the server's icon instead
            wait_js(pb, "(() => { const a = document.querySelector('#srvs .svicon.on img'), b = document.querySelector('#glyph img');"
                        " return !!(a && b && a.getAttribute('src') === b.getAttribute('src')); })()", 5000)
            expect(pb.locator("#glyph img")).to_be_visible()

            step("server list: + opens Join / Host your own")
            pb.click("#srvMenuBtn"); pb.click("#srvMenu [data-joinsrv]")
            pb.click("#asHost")
            expect(pb.locator("#dlgBody")).to_contain_text("UDP 51820")
            pb.keyboard.press("Escape")
            pb.click("#srvMenuBtn"); pb.click("#srvMenu [data-joinsrv]"); pb.click("#asJoin")
            pb.fill("#jsForm [name=inv]", "ABCD-EFGH-JKMN")
            expect(pb.locator("#jsAddrF")).to_be_visible()
            pb.screenshot(path=str(shots / "04-join.png"))
            pb.keyboard.press("Escape")
            pa.screenshot(path=str(shots / "05-host-view.png"))
            pb.screenshot(path=str(shots / "06-member-view.png"))
            if errors:
                raise SystemExit("browser errors:\n" + "\n".join(errors))
            step("all good" + (f"; screenshots in {shots}" if a.shots else ""))
            browser.close()
    finally:
        cleanup(home, srv)


if __name__ == "__main__":
    main()
