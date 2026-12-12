"""Browser check of the first-run paste box (not part of pytest; needs Playwright + Chromium).

    python tests/e2e_firstrun.py [--shots DIR]

Starts the real paste box (disnuts.firstrun.PasteServer, 127.0.0.1 only, its own strict CSP) with a temp
profile path, opens it in headless Chromium, checks the HUD-styled box and its wording, pastes something
that isn't an invite and checks the friendly error. Nothing is saved outside the temp folder.
"""
from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent))
from e2e_common import ROOT, launch  # noqa: E402

sys.path.insert(0, str(ROOT))
from disnuts import firstrun  # noqa: E402


def step(m):
    print(f"[e2e] {m}", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--shots")
    a = ap.parse_args()
    tmp = Path(tempfile.mkdtemp(prefix="disnuts-firstrun-"))
    shots = Path(a.shots) if a.shots else tmp
    shots.mkdir(parents=True, exist_ok=True)
    srv = firstrun.PasteServer(path=tmp / "profile.json")
    errors = []
    try:
        with sync_playwright() as p:
            browser = launch(p)
            pg = browser.new_page(viewport={"width": 1366, "height": 768})
            pg.on("pageerror", lambda e: errors.append(str(e)))
            pg.on("console", lambda m: m.type == "error" and "status of 400" not in m.text and errors.append(m.text))
            step("the paste box: one solid box, amber title band, the real wording")
            pg.goto(srv.url)
            expect(pg.locator(".box .brand")).to_be_visible()
            expect(pg.locator("label[for=t]")).to_contain_text("Paste the invite your friend sent you")
            band = pg.evaluate("getComputedStyle(document.querySelector('.brand')).backgroundColor")
            assert band == "rgb(255, 182, 66)", band
            assert "data:image/svg+xml" in pg.evaluate("getComputedStyle(document.querySelector('.brand')).backgroundImage")
            pg.screenshot(path=str(shots / "firstrun-1366.png"))
            step("something that isn't an invite: a friendly error, nothing saved")
            pg.fill("#t", "hello there"); pg.click("#go")
            expect(pg.locator("#e")).not_to_be_empty(timeout=5000)
            assert not (tmp / "profile.json").exists()
            pg.screenshot(path=str(shots / "firstrun-error-1366.png"))
            browser.close()
        if errors:
            raise SystemExit("page errors:\n" + "\n".join(errors))
        step("ALL PASSED")
    finally:
        srv.close()
        if not a.shots:
            import shutil
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
