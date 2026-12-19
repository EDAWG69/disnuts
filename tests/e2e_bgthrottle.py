"""Browser check: a hidden window whose timers are slowed to once a minute must not drop and
re-open its chat link (which played a reconnect chime every minute). Not part of pytest.

    python tests/e2e_bgthrottle.py [--server-python PATH]

Uses Playwright's fake clock: fast_forward(60 s) fires each due timer once with the clock a minute
later, which is what Chromium's intensive throttling does to a hidden page.
"""
from __future__ import annotations
import argparse, os, re, subprocess, sys, time, urllib.request
from pathlib import Path
from playwright.sync_api import sync_playwright
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
from e2e_app import free_port  # noqa: E402
from e2e_common import cleanup, launch, make_home  # noqa: E402

PW = "test password 1"

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--server-python", default=sys.executable); a = ap.parse_args()
    home = make_home("disnuts-bg-"); port = free_port()
    env = {**os.environ, "DISNUTS_HOME": str(home), "PYTHONIOENCODING": "utf-8",
           "DISNUTS_WG_CONF": str(home / "no-network-here.conf"), "DISNUTS_LOCAL_DIR": str(home / "local")}
    cmd = [a.server_python, str(ROOT / "run_disnuts.py")]
    srv = subprocess.Popen(cmd + ["serve", "--port", str(port), "--http"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    base = f"http://localhost:{port}"
    for _ in range(150):
        try: urllib.request.urlopen(base + "/api/health", timeout=1); break
        except Exception: time.sleep(0.1)
    code = re.search(r"Invite code: (\S+)", subprocess.run(cmd + ["invite"], env=env, capture_output=True, text=True, encoding="utf-8").stdout).group(1)
    try:
        with sync_playwright() as p:
            br = launch(p); pg = br.new_page(viewport={"width": 1300, "height": 860}); errs = []
            pg.on("pageerror", lambda e: errs.append(str(e)))
            pg.clock.install()
            pg.goto(base + "/")
            pg.click("#gateTabs [data-tab=signup]")
            f = pg.locator("#signupForm")
            f.locator("[name=code]").fill(code); f.locator("[name=name]").fill("alice")
            f.locator("[name=password]").fill(PW); f.locator("[name=password2]").fill(PW)
            f.locator(".go").click()
            pg.locator("#app").wait_for(state="visible", timeout=15000)
            pg.wait_for_timeout(2000)
            before = pg.evaluate("() => window.__disnutsSfx.played.slice()")
            for i in range(4):                       # four slowed minutes
                pg.clock.fast_forward(60000); pg.wait_for_timeout(1500)
            after = pg.evaluate("() => window.__disnutsSfx.played.slice()")[len(before):]
            log = pg.evaluate("() => (typeof LOG !== 'undefined' ? LOG : []).filter(l => /chat|lost|reconnect/.test(l))")
            print("sounds during slowed minutes:", after); print("chat log:", log); print("page errors:", errs)
            ok = not any(re.match(r"(reconnected|disconnected)", s) for s in after) and not errs
            print("PASS" if ok else "FAIL"); br.close()
            return 0 if ok else 1
    finally:
        cleanup(home, srv)

if __name__ == "__main__":
    sys.exit(main())
