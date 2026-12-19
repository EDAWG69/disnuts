"""Layout sweep: the app window at many sizes and Windows scaling levels, in both looks (not part of pytest).

  python tests/e2e_layout.py [--shots DIR] [--server-python PY] [--quick]

Runs a throwaway server on 127.0.0.1, signs one person up, posts a few messages, then for each look
(HUD, Hot Lunch) and each window size (CSS width x height at a device scale) it screenshots the main
view and the Settings dialog and checks: no sideways scroll on the page, nothing visible sticking out
past the window's right edge, no button/input clipped by the box it sits in, and the chat column keeps
a readable width. Chromium is headless on the GPU (never a visible window). Exits 1 on any problem.
"""
from __future__ import annotations

import argparse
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
from e2e_common import ROOT, cleanup, launch, make_home, shots_dir  # noqa: E402

PW = "test password 1"
# (name, css width, css height, device scale): the window's size in CSS px at 100/125/150% Windows scaling.
BASE = [(760, 520), (1024, 700), (1366, 768), (1920, 1080), (2560, 1440), (3440, 1440)]
SIZES = [(f"{w:04d}" + ("" if dsf == 1 else f"-at{round(dsf * 100)}"), w, h, dsf)
         for w, h in BASE for dsf in (1, 1.25, 1.5)]
QUICK = {"0760", "1024", "1366", "1920", "3440", "1366-at150"}

CHECK = r"""() => {
  const vw = document.documentElement.clientWidth, out = [];
  const doc = document.scrollingElement;
  if (doc.scrollWidth > vw + 1) out.push('page scrolls sideways: ' + doc.scrollWidth + ' > ' + vw);
  const vis = el => { const r = el.getBoundingClientRect(), cs = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && cs.visibility !== 'hidden' && cs.display !== 'none' && el.closest('[hidden]') === null; };
  const offDrawer = el => { const d = el.closest('.rail,.srvs,.side'); if (!d) return false;
    const t = getComputedStyle(d).transform; const dr = d.getBoundingClientRect(); return dr.right <= 0 || dr.left >= document.documentElement.clientWidth - 1 || (t && t !== 'none' && dr.left < 0); };
  const name = el => el.tagName.toLowerCase() + (el.id ? '#' + el.id : '') + (el.className && typeof el.className === 'string' ? '.' + el.className.trim().split(/\s+/).join('.') : '');
  for (const el of document.querySelectorAll('button,input,select,textarea,.btn,.lbl,h1,h2,h3,.kbd,a')) {
    if (!vis(el) || offDrawer(el)) continue;
    const r = el.getBoundingClientRect();
    const scroller = (() => { for (let p = el.parentElement; p; p = p.parentElement) { const o = getComputedStyle(p).overflowX; if (o === 'auto' || o === 'scroll') return p; } return null; })();
    if (r.right > vw + 1 && !scroller) { out.push('past right edge: ' + name(el) + ' right=' + Math.round(r.right)); continue; }
    // clipped by an ancestor that hides overflow
    for (let p = el.parentElement; p && p !== document.body; p = p.parentElement) {
      const cs = getComputedStyle(p);
      if (cs.overflowX === 'visible' && cs.overflowY === 'visible') continue;
      if (cs.overflowX === 'auto' || cs.overflowX === 'scroll' || cs.overflowY === 'auto' || cs.overflowY === 'scroll') break;
      const pr = p.getBoundingClientRect();
      if (r.right > pr.right + 2 || r.left < pr.left - 2) out.push('clipped: ' + name(el) + ' in ' + name(p));
      break;
    }
  }
  // text cut off with no ellipsis, or buttons whose label doesn't fit their height
  for (const el of document.querySelectorAll('button,.btn,.lbl,.vu-t,.kbd,h1,h2,.st,.n')) {
    if (!vis(el) || offDrawer(el)) continue;
    const cs = getComputedStyle(el);
    if (cs.overflowX === 'hidden' && cs.textOverflow !== 'ellipsis' && el.scrollWidth > el.clientWidth + 1 && el.clientWidth > 0)
      out.push('text cut: ' + name(el) + ' "' + el.textContent.trim().slice(0, 30) + '"');
    if ((el.tagName === 'BUTTON' || el.classList.contains('btn')) && el.children.length < 3 && el.scrollHeight > el.clientHeight + 2 && cs.overflowY !== 'auto')
      out.push('label does not fit: ' + name(el) + ' "' + el.textContent.trim().slice(0, 30) + '"');
  }
  // closed drawers must be fully off screen
  const app = document.getElementById('app');
  for (const d of document.querySelectorAll('.rail,.srvs,.side')) {
    const cs = getComputedStyle(d);
    if (cs.position !== 'fixed' || cs.display === 'none') continue;
    const open = d.classList.contains('side') ? app.classList.contains('people') : app.classList.contains('nav');
    const r = d.getBoundingClientRect();
    if (!open && r.right > 1 && r.left < vw - 1) out.push('closed drawer still showing: ' + name(d));
  }
  // nothing in the grid should overlap the chat column
  const mr = document.getElementById('main').getBoundingClientRect();
  for (const el of document.querySelectorAll('.rail > *, .side > *')) {
    if (!vis(el) || offDrawer(el)) continue;
    const d = el.parentElement, dcs = getComputedStyle(d);
    if (dcs.position === 'fixed') continue;
    const r = el.getBoundingClientRect();
    if (r.left < mr.right - 1 && r.right > mr.left + 1 && r.top < mr.bottom - 1 && r.bottom > mr.top + 1) out.push('overlaps the chat: ' + name(el));
  }
  // settings nav labels must fit
  for (const el of document.querySelectorAll('#setNav button')) {
    if (!vis(el)) continue;
    if (el.scrollWidth > el.clientWidth + 1) out.push('settings tab cut: ' + el.textContent.trim());
  }
  const main = document.getElementById('main');
  if (main && vis(main) && main.getBoundingClientRect().width < 360) out.push('chat column too narrow: ' + Math.round(main.getBoundingClientRect().width));
  return out;
}"""


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0)); return s.getsockname()[1]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--shots")
    ap.add_argument("--server-python", default=sys.executable)
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--only", help="comma-separated tags, e.g. hud-3440,classic-0760")
    a = ap.parse_args()
    home = make_home("disnuts-layout-")
    shots = shots_dir(a.shots, home)
    port = free_port()
    env = {**os.environ, "DISNUTS_HOME": str(home), "PYTHONIOENCODING": "utf-8",
           "DISNUTS_WG_CONF": str(home / "no-network-here.conf"), "DISNUTS_LOCAL_DIR": str(home / "local")}
    cmd = [a.server_python, str(ROOT / "run_disnuts.py")]
    slog = open(home / "server.log", "w", encoding="utf-8")
    srv = subprocess.Popen(cmd + ["serve", "--port", str(port), "--normal-priority", "--http"], env=env,
                           stdout=slog, stderr=subprocess.STDOUT)  # a pipe nobody reads fills up and stalls the server
    base = f"http://localhost:{port}"
    problems = []
    try:
        for _ in range(150):
            try:
                urllib.request.urlopen(base + "/api/health", timeout=1); break
            except Exception:
                time.sleep(0.1)
        code = re.search(r"Invite code: (\S+)", subprocess.run(cmd + ["invite"], env=env, capture_output=True, text=True,
                                                               encoding="utf-8").stdout).group(1)
        with sync_playwright() as p:
            browser = launch(p, ["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream",
                                 "--autoplay-policy=no-user-gesture-required"])
            ctx = browser.new_context(permissions=["microphone"], viewport={"width": 1400, "height": 860})
            pg = ctx.new_page()
            errors = []
            pg.on("pageerror", lambda e: errors.append(str(e)))
            pg.goto(base + "/")
            pg.click("#gateTabs [data-tab=signup]")
            f = pg.locator("#signupForm")
            f.locator("[name=code]").fill(code); f.locator("[name=name]").fill("alice")
            f.locator("[name=password]").fill(PW); f.locator("[name=password2]").fill(PW)
            f.locator(".go").click()
            expect(pg.locator("#app")).to_be_visible(timeout=10000)
            for m in ["you on tonight?", "after 9",
                      "a longer message to see how the chat wraps when the window gets narrow: " + "words " * 30,
                      "https://example.com/a/really/long/link/without/any/spaces/" + "x" * 120]:
                pg.fill("#input", m); pg.press("#input", "Enter")
            pg.wait_for_timeout(500)
            state = pg.context.storage_state()
            ctx.close()
            for look in ("hud", "classic"):
                for nm, w, h, dsf in SIZES:
                    tag = f"{look}-{nm}"
                    if (a.quick and nm not in QUICK) or (a.only and tag not in a.only.split(",")):
                        continue
                    t0 = time.time()
                    c = browser.new_context(permissions=["microphone"], storage_state=state,
                                            viewport={"width": w, "height": h}, device_scale_factor=dsf)
                    c.add_init_script(f"localStorage.setItem('disnuts-look', '{look}')")
                    q = c.new_page()
                    q.set_default_timeout(30000)
                    q.on("pageerror", lambda e: errors.append(str(e)))
                    q.goto(base + "/", wait_until="domcontentloaded", timeout=60000)
                    expect(q.locator("#app")).to_be_visible(timeout=10000)
                    q.wait_for_timeout(1200)
                    q.screenshot(path=str(shots / f"{tag}-main.png"))
                    problems += [f"{tag} main: {x}" for x in q.evaluate(CHECK)]
                    pb = q.locator("#peopleBtn")
                    if pb.is_visible():
                        pb.click(); q.wait_for_timeout(350)
                        q.screenshot(path=str(shots / f"{tag}-people.png"))
                        problems += [f"{tag} people open: {x}" for x in q.evaluate(CHECK)]
                        q.keyboard.press("Escape"); q.wait_for_timeout(250)
                        if q.evaluate("document.getElementById('app').classList.contains('people')"):
                            problems.append(f"{tag}: Escape didn't close People")
                    if q.locator("#menuBtn").is_visible():
                        q.click("#menuBtn"); q.wait_for_timeout(350)
                        q.screenshot(path=str(shots / f"{tag}-channels.png"))
                        problems += [f"{tag} channels open: {x}" for x in q.evaluate(CHECK)]
                        q.keyboard.press("Escape"); q.wait_for_timeout(250)
                    q.evaluate("document.getElementById('gearBtn').click()"); q.wait_for_timeout(300)   # in the channel drawer below 760
                    for sec in ("voice", "keys"):
                        b = q.locator(f"#setNav [data-sec={sec}]")
                        if b.count():
                            b.click(); q.wait_for_timeout(250)
                            q.screenshot(path=str(shots / f"{tag}-settings-{sec}.png"))
                            problems += [f"{tag} settings/{sec}: {x}" for x in q.evaluate(CHECK)]
                    c.close()
                    print(f"[layout] {tag} done in {time.time() - t0:.1f}s", flush=True)
            problems += [f"page error: {e}" for e in errors]
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(5)
        except Exception:
            srv.kill()
        slog.close()
        cleanup(home, srv)
    for x in problems:
        print("PROBLEM", x)
    print(f"[layout] {'ALL CLEAN' if not problems else str(len(problems)) + ' problems'}  shots in {shots}")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
