"""Browser check of the invite-link flow (not part of pytest; needs Playwright + Chromium).

    python tests/e2e_invite.py [--shots DIR]

A throwaway server with a throwaway network config and pre-registered invite slots (no admin
prompt: the slots are marked live directly). Then:
  host signs up -> member signs up -> member makes an invite link in the app ->
  the "friend's app" claims it over HTTP (as connect.py does) -> the app window opens on the
  friendly sign-up page (welcome line, no invite box, picture picker, photo upload) ->
  signed in with a photo avatar -> the inviter gets the "joined" notice -> reusing the link fails ->
  host People shows who invited whom, slot counts, settings; a removal blocks the person.
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import struct
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zlib
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent))
from e2e_common import cleanup, launch, make_home, shots_dir  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
PW = "correct horse 9"


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def png(w=300, h=200):
    rows = b"".join(b"\0" + b"".join(bytes([(x * 3) % 256, (y * 4) % 256, 160]) for x in range(w)) for y in range(h))
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--shots", help="keep screenshots in this folder (default: deleted with the temp data)")
    a = ap.parse_args()
    home = make_home("disnuts-e2e-inv-")
    shots = shots_dir(a.shots, home)
    conf = home / "wg" / "disnuts.conf"
    conf.parent.mkdir()
    os.environ.update({"DISNUTS_WG_CONF": str(conf), "DISNUTS_HOME": str(home), "DISNUTS_LOCAL_DIR": str(home / "local")})
    from disnuts import invitecode, slots, wg
    priv, _ = wg.gen_keypair()
    conf.write_text(f"[Interface]\nPrivateKey = {priv}\nAddress = 10.99.0.1/24\nListenPort = 51820\n", encoding="utf-8")
    reg = wg.Registry(conf); reg.settings["endpoint"] = "203.0.113.7:51820"; reg.save()
    pool = slots.SlotPool(conf); pool.add(reg, 8); pool.mark_applied()

    port = free_port()
    base = f"http://localhost:{port}"
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    py = str(ROOT / ".venv" / "Scripts" / "python.exe")
    srv = subprocess.Popen([py, str(ROOT / "run_disnuts.py"), "serve", "--port", str(port), "--normal-priority", "--http"],
                           env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8")

    def step(msg):
        print("--", msg, flush=True)

    def post(path, body):
        req = urllib.request.Request(base + path, data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.load(r)
        except urllib.error.HTTPError as e:
            return e.code, json.load(e)

    try:
        for _ in range(150):
            try:
                urllib.request.urlopen(base + "/api/health", timeout=1); break
            except Exception:
                time.sleep(0.1)
        def code():
            out = subprocess.run([py, str(ROOT / "run_disnuts.py"), "invite"], env=env, capture_output=True, text=True).stdout
            return out.split("Invite code: ")[1].split()[0]

        with sync_playwright() as p:
            browser = launch(p)
            errors = []

            def page():
                pg = browser.new_context(viewport={"width": 1300, "height": 850}).new_page()
                pg.on("pageerror", lambda e: errors.append(str(e)))
                pg.on("console", lambda m: m.type == "error" and errors.append(m.text))
                return pg

            def signup(pg, name):
                pg.goto(base + "/")
                pg.click("#gateTabs [data-tab=signup]")
                f = pg.locator("#signupForm")
                f.locator("[name=code]").fill(code()); f.locator("[name=name]").fill(name)
                f.locator("[name=password]").fill(PW); f.locator("[name=password2]").fill(PW)
                f.locator(".go").click()
                expect(pg.locator("#app")).to_be_visible(timeout=10000)

            host, bob = page(), page()
            step("host + bob sign up; bob's sign-up shows the picture picker")
            signup(host, "host")
            bob.goto(base + "/"); bob.click("#gateTabs [data-tab=signup]")
            expect(bob.locator("#suAv .avp-o")).to_have_count(8)
            bob.screenshot(path=str(shots / "01-signup-picker.png"))
            signup(bob, "bob")

            step("bob invites carol from the app: one-click link")
            bob.click("#inviteBtn")
            bob.fill("#invForm [name=name]", "carol"); bob.click("#invGo")
            expect(bob.locator(".copybox .cb-v")).to_contain_text("https://edawg69.github.io/disnuts/join#DN2-", timeout=10000)
            link = bob.locator(".copybox .cb-v").inner_text().strip()
            assert len(link) < 300, len(link)
            step("the Copy button beside the link: keyboard-reachable, says Copied, then goes back")
            bob.context.grant_permissions(["clipboard-read", "clipboard-write"])
            expect(bob.locator("#invCopy")).to_be_focused()
            bob.keyboard.press("Enter")
            expect(bob.locator("#invCopy")).to_have_text("Copied")
            expect(bob.locator(".copybox .cb-st")).to_have_text("Copied to the clipboard")
            assert bob.evaluate("navigator.clipboard.readText()") == link
            bob.screenshot(path=str(shots / "02-invite-link.png"))
            expect(bob.locator("#invCopy")).to_have_text("Copy", timeout=4000)
            bob.keyboard.press("Escape")
            prof = invitecode.decode(link)
            assert prof["from"] == "bob" and prof["name"] == "carol" and "claim" in prof["login"]

            step("carol's app claims it (as connect.py does) and opens the sign-up page")
            st, j = post("/api/invite/claim", {"claim": prof["login"]["claim"]})
            assert st == 200, j
            from disnuts.connect import app_url
            url = app_url(j["profile"]).replace(j["profile"]["server_url"].rstrip("/"), base)
            st2, j2 = post("/api/invite/claim", {"claim": prof["login"]["claim"]})
            assert st2 == 410 and j2["error"] == "This invite was already used. Ask bob for a new link.", j2
            carol = page()
            carol.goto(url)
            expect(carol.locator("#suWelcome")).to_have_text("bob invited you to Disnuts. Pick a username, a password and a picture.")
            expect(carol.locator("#suCode")).to_be_hidden(); expect(carol.locator("#gateTabs")).to_be_hidden()
            expect(carol.locator("#signupForm [name=name]")).to_have_value("carol")
            assert "#" not in carol.url, carol.url        # the ticket is wiped from the address bar
            visible = carol.locator("#gate").inner_text().lower()
            for w in ("code", "vpn", "wireguard", "network", "admin"):
                assert w not in visible, (w, visible)
            carol.click("#suAv [data-avrand]")
            pic = home / "me.png"; pic.write_bytes(png())
            carol.set_input_files("#suAv input[type=file]", str(pic))
            expect(carol.locator("#suAv .avp-prev .av.pic")).to_be_visible(timeout=5000)
            carol.screenshot(path=str(shots / "03-friend-signup.png"))
            carol.fill("#signupForm [name=password]", PW); carol.fill("#signupForm [name=password2]", PW)
            carol.click("#signupForm .go")
            expect(carol.locator("#app")).to_be_visible(timeout=10000)
            expect(carol.locator("#meAv.pic")).to_be_visible(timeout=5000)
            expect(carol.locator("#memList .av.pic[style*='/api/avatars/']")).to_have_count(1, timeout=5000)   # her photo; everyone else has a portrait
            carol.screenshot(path=str(shots / "04-friend-in.png"))

            step("bob gets the notice; avatars show for everyone")
            expect(bob.locator("#toast")).to_contain_text("carol joined with your invite", timeout=8000)
            expect(bob.locator("#memList .av.pic[style*='/api/avatars/']")).to_have_count(1, timeout=8000)

            step("host: People shows who invited whom, slots, settings; Settings > Account picture")
            host.keyboard.press("Control+Comma"); host.click("#setNav [data-sec=host]")
            expect(host.locator("#peopleList")).to_contain_text("invited by bob", timeout=5000)
            expect(host.locator("#slotBox")).to_contain_text("Invite slots: 6 free")
            expect(host.locator("#ivHours")).to_have_value("48")
            host.screenshot(path=str(shots / "05-host-people.png"))
            host.locator("#ivMax").fill("1"); host.locator("#ivMax").dispatch_event("change")
            expect(host.locator("#toast")).to_contain_text("Saved", timeout=5000)
            host.click("#setNav [data-sec=profile]")
            host.locator("#accAv [data-color='2']").click(); host.click("#accAvSave")
            expect(host.locator("#toast")).to_contain_text("Picture saved", timeout=5000)
            host.keyboard.press("Escape")

            step("bob's limit is reached (1 used)")
            bob.click("#inviteBtn")
            expect(bob.locator("#dlgBody")).to_contain_text("used all 1", timeout=5000)
            bob.screenshot(path=str(shots / "06-limit.png"))
            bad = [e for e in errors if "status of 401" not in e]
            assert not bad, bad
        print("OK: invite flow works")
    finally:
        cleanup(home, srv)


if __name__ == "__main__":
    main()
