"""Measure how much CPU and memory Disnuts uses, scenario by scenario (Windows; needs Playwright + Chromium).

    python tools/perf/measure.py [--root DIR] [--seconds 20] [--headed] [--out results.json]

Starts a throwaway server (temp DISNUTS_HOME, free port, plain http on localhost, which browsers
treat as secure enough for the mic), then two separate Chromium instances, "A" (the one measured
as a listener / watcher) and "B" (the other person: talks with the fake mic, shares a fake 1080p30
"screen"). Each browser is its own process tree, so its numbers are only its own.

Scenarios (each: settle, then sample for --seconds):
  idle        both logged in, sitting in a text channel
  voice       both in a voice channel, fake mics beeping (synthetic audio)
  watch       B shares a 1080p30 stream, A has it open           (A = watching, B = sharing)
  unfocused   same, A's window loses focus (the game has it)
  minimised   same, A's window is minimised (--headed: really minimised; headless: the page is told it's
              hidden, so Chrome's own background throttling, which only lowers it further, isn't counted)

CPU is "% of one core" (100 = one logical core flat out) and "Task Manager %" (that / logical
cores). Memory is private bytes summed over the browser's processes (Task Manager's "Memory").
Nothing is sent anywhere: the server, the browsers and the numbers all stay on this PC.

--root lets you measure another checkout (e.g. the code before a change) with the same script.

--webview: A is Disnuts' own Windows window (WebView2, tools/perf/webview_host.py) instead of Chromium, placed
off-screen (x=-2600) so it never covers anything. Playwright drives it over a local debugging port for the
clicks only and disconnects before every measurement (an attached debugger keeps the page "visible").
Focus is told to the page (as above); minimised is a real minimise; two more scenarios:
  tray voice   A's window hidden to the tray (tray icon click), still in voice, still "watching"
  tray idle    A left voice, window hidden to the tray: should be about 0
A's numbers include the host Python process (the tray and window code) and every msedgewebview2 process.

--crowd: bigger calls (1.0.2: up to 8 in voice, 4 watching a stream). A = one person in the call, B = the one who
shares, C = six more people (one more browser, not counted in A or B). All headless=new on the GPU (ANGLE d3d11).
  voice2      A and B alone in voice
  voice8      all 8 in voice (A has 7 connections)
  share4      B shares 1080p30; A and 3 others watch it (B encodes 4 copies; A decodes 1)
  share4 A-off  same, but A stopped watching and a 4th other took the spot (A: voice only, no video)
"""
from __future__ import annotations

import argparse
import ctypes
import ctypes.wintypes as wt
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
PW = "perf test password 1"

# ---------------------------------------------------------------- process sampling (ctypes, no psutil)
k32 = ctypes.WinDLL("kernel32", use_last_error=True)
psapi = ctypes.WinDLL("psapi", use_last_error=True)


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [("dwSize", wt.DWORD), ("cntUsage", wt.DWORD), ("th32ProcessID", wt.DWORD),
                ("th32DefaultHeapID", ctypes.c_void_p), ("th32ModuleID", wt.DWORD), ("cntThreads", wt.DWORD),
                ("th32ParentProcessID", wt.DWORD), ("pcPriClassBase", ctypes.c_long), ("dwFlags", wt.DWORD),
                ("szExeFile", ctypes.c_wchar * 260)]


class PMC(ctypes.Structure):
    _fields_ = [("cb", wt.DWORD), ("PageFaultCount", wt.DWORD), ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t), ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t), ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t), ("PrivateUsage", ctypes.c_size_t)]


k32.CreateToolhelp32Snapshot.restype = wt.HANDLE
k32.OpenProcess.restype = wt.HANDLE


def processes() -> dict[int, tuple[int, str]]:
    """pid -> (parent pid, exe name)"""
    snap = k32.CreateToolhelp32Snapshot(2, 0)
    e = PROCESSENTRY32W(); e.dwSize = ctypes.sizeof(e)
    out = {}
    ok = k32.Process32FirstW(snap, ctypes.byref(e))
    while ok:
        out[e.th32ProcessID] = (e.th32ParentProcessID, e.szExeFile.lower())
        ok = k32.Process32NextW(snap, ctypes.byref(e))
    k32.CloseHandle(snap)
    return out


def tree(root: int) -> list[int]:
    ps = processes(); out = [root]; i = 0
    while i < len(out):
        out += [p for p, (pp, _) in ps.items() if pp == out[i] and p not in out]
        i += 1
    return [p for p in out if p in ps]


def proc_stats(pid: int) -> tuple[float, int]:
    """(cpu seconds so far, private bytes)"""
    h = k32.OpenProcess(0x1000 | 0x0010, False, pid)   # QUERY_LIMITED_INFORMATION | VM_READ
    if not h:
        return 0.0, 0
    try:
        c, x, kt, ut = wt.FILETIME(), wt.FILETIME(), wt.FILETIME(), wt.FILETIME()
        k32.GetProcessTimes(h, ctypes.byref(c), ctypes.byref(x), ctypes.byref(kt), ctypes.byref(ut))
        cpu = ((kt.dwHighDateTime << 32 | kt.dwLowDateTime) + (ut.dwHighDateTime << 32 | ut.dwLowDateTime)) / 1e7
        m = PMC(); m.cb = ctypes.sizeof(m)
        psapi.GetProcessMemoryInfo(h, ctypes.byref(m), m.cb)
        return cpu, m.PrivateUsage
    finally:
        k32.CloseHandle(h)


def sample(groups: dict[str, list[int] | int], seconds: float, tick=None) -> dict:
    """CPU % of one core and peak private MB for each group of process trees over `seconds`."""
    roots = {k: (v if isinstance(v, list) else [v]) for k, v in groups.items()}
    def snap():
        out = {}
        for k, rs in roots.items():
            pids = [p for r in rs for p in tree(r)]
            st = {p: proc_stats(p) for p in pids}
            out[k] = st
        return out
    t0, s0 = time.perf_counter(), snap()
    peak = {k: 0 for k in roots}
    end = t0 + seconds
    while time.perf_counter() < end:
        time.sleep(min(2.0, max(0.0, end - time.perf_counter())))
        if tick:
            tick()
        cur = snap()
        for k in roots:
            peak[k] = max(peak[k], sum(m for _, m in cur[k].values()))
    t1, s1 = time.perf_counter(), snap()
    cores = os.cpu_count() or 1
    res = {}
    for k in roots:
        cpu = sum(c for p, (c, _) in s1[k].items()) - sum(s0[k].get(p, (0, 0))[0] for p in s1[k])
        pct = 100 * cpu / (t1 - t0)
        res[k] = {"core_pct": round(pct, 1), "taskmgr_pct": round(pct / cores, 2), "mb": round(peak[k] / 2**20)}
    return res


# ---------------------------------------------------------------- the scenario run
def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=str(HERE.parent.parent), help="Disnuts checkout to measure")
    ap.add_argument("--python", default=sys.executable, help="python that runs the server")
    ap.add_argument("--seconds", type=float, default=20)
    ap.add_argument("--settle", type=float, default=6)
    ap.add_argument("--headed", action="store_true", help="real windows (otherwise headless=new, still real window states)")
    ap.add_argument("--out", default="")
    ap.add_argument("--webview", action="store_true", help="measure A in Disnuts' WebView2 window (Windows)")
    ap.add_argument("--crowd", action="store_true", help="8-person voice call and a stream with 4 watching")
    a = ap.parse_args()
    if a.webview:
        return main_webview(a)
    if a.crowd:
        return main_crowd(a)
    from playwright.sync_api import sync_playwright

    root = Path(a.root).resolve()
    home = Path(tempfile.mkdtemp(prefix="disnuts-perf-"))
    port = free_port()
    env = {**os.environ, "DISNUTS_HOME": str(home), "PYTHONIOENCODING": "utf-8",
           "DISNUTS_WG_CONF": str(home / "no-network-here.conf"), "DISNUTS_LOCAL_DIR": str(home / "local")}
    cmd = [a.python, str(root / "run_disnuts.py")]
    srv = subprocess.Popen(cmd + ["serve", "--port", str(port), "--http"], env=env,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    base = f"http://localhost:{port}"
    for _ in range(150):
        try:
            urllib.request.urlopen(base + "/api/health", timeout=1); break
        except Exception:
            time.sleep(0.1)
    results = {"root": root.name, "cores": os.cpu_count(), "seconds": a.seconds, "scenarios": {}}

    def invite():
        out = subprocess.run(cmd + ["invite"], env=env, capture_output=True, text=True, encoding="utf-8").stdout
        return re.search(r"Invite code: (\S+)", out).group(1)

    def log(m):
        print(f"[perf] {m}", flush=True)

    try:
        with sync_playwright() as p:
            def launch():
                before = set(processes())
                kw = dict(headless=not a.headed, args=[
                    "--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream",
                    "--autoplay-policy=no-user-gesture-required", "--window-size=1400,900"])
                if not a.headed:
                    kw["channel"] = "chromium"      # full Chromium in headless=new: real visibility / window states
                br = p.chromium.launch(**kw)
                ps = processes()
                roots = [pid for pid in set(ps) - before
                         if ("chrom" in ps[pid][1] or "headless" in ps[pid][1]) and "chrom" not in ps.get(ps[pid][0], (0, ""))[1]
                         and "headless" not in ps.get(ps[pid][0], (0, ""))[1]]
                ctx = br.new_context(permissions=["microphone", "camera"], viewport={"width": 1400, "height": 860})
                pg = ctx.new_page()
                pg.on("pageerror", lambda e: log(f"page error: {e}"))
                return br, ctx, pg, roots

            ba, ca, pa, ra = launch()
            bb, cb, pb, rb = launch()
            log(f"browser A processes {ra}, B {rb}, server {srv.pid}")
            groups = {"A": ra, "B": rb, "server": srv.pid}

            def signup(pg, name):
                pg.goto(base + "/")
                pg.click("#gateTabs [data-tab=signup]")
                f = pg.locator("#signupForm")
                f.locator("[name=code]").fill(invite())
                f.locator("[name=name]").fill(name)
                f.locator("[name=password]").fill(PW)
                f.locator("[name=password2]").fill(PW)
                f.locator(".go").click()
                pg.locator("#app").wait_for(state="visible", timeout=15000)

            signup(pa, "alice"); signup(pb, "bob")

            def run(name, note=""):
                time.sleep(a.settle)
                r = sample(groups, a.seconds)
                r["note"] = note
                results["scenarios"][name] = r
                log(f"{name:10s} A {r['A']['core_pct']:6.1f}% core ({r['A']['taskmgr_pct']:5.2f}% TM) {r['A']['mb']:5d} MB | "
                    f"B {r['B']['core_pct']:6.1f}% core {r['B']['mb']:5d} MB | server {r['server']['core_pct']:5.1f}% core {r['server']['mb']} MB"
                    + (f"  ({note})" if note else ""))

            run("idle")

            vsel = "[data-voice]"
            pa.locator(vsel).first.click(); pb.locator(vsel).first.click()
            for _ in range(100):
                if pa.evaluate("() => window.__disnuts.connected") and pb.evaluate("() => window.__disnuts.connected"):
                    break
                time.sleep(0.2)
            run("voice", "fake mics, both connected" if pa.evaluate("() => window.__disnuts.connected") else "NOT connected")

            # B "shares its screen": the fake camera at 1080p30 stands in for the capture (headless has no desktop)
            pb.evaluate("""() => { navigator.mediaDevices.getDisplayMedia = () => navigator.mediaDevices.getUserMedia(
                { video: { width: { exact: 1920 }, height: { exact: 1080 }, frameRate: 30 }, audio: false }).then(s => (window.__perfShare = s)); }""")
            pb.click("#shareBtn")
            time.sleep(0.5)
            go = pb.locator("#sqGo")           # 1.0: Share opens the share step; its Share button starts it
            if go.count() and go.is_visible():
                go.click()
            time.sleep(2)
            w = pa.locator("[data-watch]")
            if w.count():
                w.first.click()
            time.sleep(1)
            o = pa.locator("[data-open]")      # newer apps show a small preview until "Watch stream" is clicked
            if o.count():
                o.first.click()
            time.sleep(8)                      # let the bandwidth estimate ramp up to the full picture
            vinfo = pa.evaluate("""() => { var v = document.querySelector('#screenTile video');
                return v ? v.videoWidth + 'x' + v.videoHeight : 'no video'; }""")
            sinfo = pb.evaluate("""() => { var s = window.__perfShare, t = s && s.getVideoTracks()[0], g = t && t.getSettings(); return g ? g.width + 'x' + g.height + '@' + g.frameRate : ''; }""")
            run("watch", "A watching " + vinfo + (" / B sends " + sinfo if sinfo else ""))

            # unfocused: the game has focus. Headless pages all think they're focused, so take it away.
            cdp = ca.new_cdp_session(pa)
            cdp.send("Emulation.setFocusEmulationEnabled", {"enabled": False})
            pa.evaluate("() => { document.hasFocus = () => false; window.dispatchEvent(new Event('blur')); }")
            run("unfocused", "A unfocused")

            if a.headed:
                win = cdp.send("Browser.getWindowForTarget")["windowId"]
                cdp.send("Browser.setWindowBounds", {"windowId": win, "bounds": {"windowState": "minimized"}})
                time.sleep(1)
            else:   # headless windows never become hidden: tell the page it is (Chrome's own extra throttling not included)
                pa.evaluate("""() => { Object.defineProperty(document, 'hidden', { configurable: true, get: () => true });
                    Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => 'hidden' });
                    document.dispatchEvent(new Event('visibilitychange')); }""")
            vis = pa.evaluate("() => document.visibilityState")
            run("minimised", "A visibilityState=" + vis + ("" if a.headed else " (simulated; real minimise also gets Chrome's throttling)"))

            if a.headed:
                cdp.send("Browser.setWindowBounds", {"windowId": win, "bounds": {"windowState": "normal"}})
            else:
                pa.evaluate("() => { delete document.hidden; delete document.visibilityState; document.dispatchEvent(new Event('visibilitychange')); }")
            gpu = pa.evaluate("""() => navigator.mediaCapabilities ? Promise.all(['video/H264;profile-level-id=42e01f;packetization-mode=1', 'video/VP8'].map(c =>
                navigator.mediaCapabilities.encodingInfo({ type: 'webrtc', video: { contentType: c.split(';')[0].replace('H264','h264'), width: 1920, height: 1080, framerate: 30, bitrate: 8e6 } })
                  .then(r => c.split(';')[0] + ' encode powerEfficient=' + r.powerEfficient).catch(e => c + ' ' + e.message))) : []""")
            results["hw"] = gpu
            log("hardware: " + "; ".join(gpu))
            for b in (ba, bb):
                b.close()
    finally:
        srv.terminate()
        try:
            srv.wait(5)
        except subprocess.TimeoutExpired:
            srv.kill()
    if a.out:
        Path(a.out).write_text(json.dumps(results, indent=2), encoding="utf-8")
        log("saved " + a.out)


def main_webview(a):
    """A = the WebView2 window, B = headless Chromium (the other person, as in main())."""
    from playwright.sync_api import sync_playwright

    root = Path(a.root).resolve()
    home = Path(tempfile.mkdtemp(prefix="disnuts-perf-"))
    port, dbg = free_port(), free_port()
    env = {**os.environ, "DISNUTS_HOME": str(home), "PYTHONIOENCODING": "utf-8",
           "DISNUTS_WG_CONF": str(home / "no-network-here.conf"), "DISNUTS_LOCAL_DIR": str(home / "local")}
    cmd = [a.python, str(root / "run_disnuts.py")]
    srv = subprocess.Popen(cmd + ["serve", "--port", str(port), "--http"], env=env,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    base = f"http://localhost:{port}"
    for _ in range(150):
        try:
            urllib.request.urlopen(base + "/api/health", timeout=1); break
        except Exception:
            time.sleep(0.1)
    results = {"root": root.name, "cores": os.cpu_count(), "seconds": a.seconds, "a": "webview2", "scenarios": {}}
    henv = {**env, "DISNUTS_WEBVIEW_ARGS": f"--remote-debugging-port={dbg} --use-fake-device-for-media-stream "
                                           "--autoplay-policy=no-user-gesture-required"}
    host = subprocess.Popen([a.python, str(root / "tools" / "perf" / "webview_host.py"), base + "/", "--x", "-2600", "--y", "40"],
                            env=henv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            encoding="utf-8")
    replies = []
    import threading
    threading.Thread(target=lambda: [replies.append(l.rstrip()) for l in host.stdout], daemon=True).start()

    def log(m):
        print(f"[perf] {m}", flush=True)

    def hostcmd(c, wait=0.8):
        host.stdin.write(c + "\n"); host.stdin.flush(); time.sleep(wait)

    def hostjs(expr):
        n = len(replies)
        hostcmd("js " + expr, 0.1)
        for _ in range(50):
            got = [r for r in replies[n:] if r.startswith("js ")]
            if got:
                return got[0][3:]
            time.sleep(0.1)
        return None

    def invite():
        out = subprocess.run(cmd + ["invite"], env=env, capture_output=True, text=True, encoding="utf-8").stdout
        return re.search(r"Invite code: (\S+)", out).group(1)

    def signup(pg, name):
        pg.goto(base + "/") if not pg.evaluate("() => location.href").startswith(base) else None
        pg.click("#gateTabs [data-tab=signup]")
        f = pg.locator("#signupForm")
        f.locator("[name=code]").fill(invite())
        f.locator("[name=name]").fill(name)
        f.locator("[name=password]").fill(PW)
        f.locator("[name=password2]").fill(PW)
        f.locator(".go").click()
        pg.locator("#app").wait_for(state="visible", timeout=15000)

    try:
        with sync_playwright() as p:
            def drive():
                """Attach to A for some clicks; detach (close) before measuring."""
                for _ in range(100):
                    try:
                        br = p.chromium.connect_over_cdp(f"http://127.0.0.1:{dbg}")
                        break
                    except Exception:
                        time.sleep(0.3)
                for _ in range(100):
                    pages = [x for c in br.contexts for x in c.pages]
                    try:
                        if pages and pages[0].evaluate("() => location.href").startswith(base):
                            return br, pages[0]
                    except Exception:
                        pass
                    time.sleep(0.3)
                raise RuntimeError("the WebView2 window didn't load")

            before = set(processes())
            bb = p.chromium.launch(headless=True, channel="chromium", args=[
                "--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream",
                "--autoplay-policy=no-user-gesture-required", "--window-size=1400,900"])
            ps = processes()
            rb = [pid for pid in set(ps) - before if ("chrom" in ps[pid][1] or "headless" in ps[pid][1])
                  and "chrom" not in ps.get(ps[pid][0], (0, ""))[1] and "headless" not in ps.get(ps[pid][0], (0, ""))[1]]
            cb = bb.new_context(permissions=["microphone", "camera"], viewport={"width": 1400, "height": 860})
            pb = cb.new_page()
            groups = {"A": host.pid, "B": rb, "server": srv.pid}
            log(f"WebView2 window A (host {host.pid}), browser B {rb}, server {srv.pid}")

            def run(name, note=""):
                time.sleep(a.settle)
                vis = hostjs("document.visibilityState")
                r = sample(groups, a.seconds)
                r["note"] = (note + " " if note else "") + f"(A visibilityState={vis})"
                results["scenarios"][name] = r
                log(f"{name:10s} A {r['A']['core_pct']:6.1f}% core ({r['A']['taskmgr_pct']:5.2f}% TM) {r['A']['mb']:5d} MB | "
                    f"B {r['B']['core_pct']:6.1f}% core {r['B']['mb']:5d} MB | server {r['server']['core_pct']:5.1f}% core  {r['note']}")

            br, pa = drive()
            signup(pa, "alice")
            br.close()
            signup(pb, "bob")
            hostjs("document.hasFocus = () => true, window.dispatchEvent(new Event('focus')), 1")
            run("idle")

            br, pa = drive()
            pa.locator("[data-voice]").first.click()
            pb.locator("[data-voice]").first.click()
            for _ in range(100):
                if pa.evaluate("() => window.__disnuts.connected") and pb.evaluate("() => window.__disnuts.connected"):
                    break
                time.sleep(0.2)
            ok = pa.evaluate("() => window.__disnuts.connected")
            br.close()
            run("voice", "fake mics, both connected" if ok else "NOT connected")

            pb.evaluate("""() => { navigator.mediaDevices.getDisplayMedia = () => navigator.mediaDevices.getUserMedia(
                { video: { width: { exact: 1920 }, height: { exact: 1080 }, frameRate: 30 }, audio: false }).then(s => (window.__perfShare = s)); }""")
            pb.click("#shareBtn")
            time.sleep(0.5)
            go = pb.locator("#sqGo")
            if go.count() and go.is_visible():
                go.click()
            time.sleep(2)
            br, pa = drive()
            w = pa.locator("[data-watch]")
            if w.count():
                w.first.click()
            time.sleep(1)
            o = pa.locator("[data-open]")
            if o.count():
                o.first.click()
            time.sleep(8)
            vinfo = pa.evaluate("""() => { var v = document.querySelector('#screenTile video');
                return v ? v.videoWidth + 'x' + v.videoHeight : 'no video'; }""")
            br.close()
            hostjs("document.hasFocus = () => true, window.dispatchEvent(new Event('focus')), 1")
            run("watch", "A watching " + vinfo)

            hostjs("document.hasFocus = () => false, window.dispatchEvent(new Event('blur')), 1")
            run("unfocused", "A unfocused")

            hostcmd("minimize", 1.5)
            run("minimised", "real minimise")
            hostcmd("restore", 1.5)

            hostcmd("hide", 1.5)
            run("tray voice", "hidden to the tray, in voice, watching")
            hostcmd("show", 1.5)

            hostjs("document.getElementById('leaveBtn').click(), 1")
            time.sleep(1)
            pb.evaluate("() => { var s = window.__perfShare; if (s) s.getTracks().forEach(t => t.stop()); }")
            hostcmd("hide", 1.5)
            run("tray idle", "left voice, hidden to the tray")
            hostcmd("quit", 2)
            bb.close()
    finally:
        if host.poll() is None:
            try:
                host.wait(15)
            except subprocess.TimeoutExpired:
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(host.pid)], capture_output=True)
        srv.terminate()
        try:
            srv.wait(5)
        except subprocess.TimeoutExpired:
            srv.kill()
        import shutil
        for _ in range(20):
            shutil.rmtree(home, ignore_errors=True)
            if not home.exists():
                break
            time.sleep(0.5)
    if a.out:
        Path(a.out).write_text(json.dumps(results, indent=2), encoding="utf-8")
        log("saved " + a.out)


def main_crowd(a):
    from playwright.sync_api import sync_playwright

    root = Path(a.root).resolve()
    home = Path(tempfile.mkdtemp(prefix="disnuts-perf-"))
    port = free_port()
    env = {**os.environ, "DISNUTS_HOME": str(home), "PYTHONIOENCODING": "utf-8",
           "DISNUTS_WG_CONF": str(home / "no-network-here.conf"), "DISNUTS_LOCAL_DIR": str(home / "local")}
    cmd = [a.python, str(root / "run_disnuts.py")]
    srv = subprocess.Popen(cmd + ["serve", "--port", str(port), "--http"], env=env,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    base = f"http://localhost:{port}"
    for _ in range(150):
        try:
            urllib.request.urlopen(base + "/api/health", timeout=1); break
        except Exception:
            time.sleep(0.1)
    results = {"root": root.name, "cores": os.cpu_count(), "seconds": a.seconds, "mode": "crowd", "scenarios": {}}

    def invite():
        out = subprocess.run(cmd + ["invite"], env=env, capture_output=True, text=True, encoding="utf-8").stdout
        return re.search(r"Invite code: (\S+)", out).group(1)

    def log(m):
        print(f"[perf] {m}", flush=True)

    def wait(pg, expr, secs=40):
        end = time.time() + secs
        while time.time() < end:
            if pg.evaluate("() => " + expr):
                return True
            time.sleep(0.25)
        raise TimeoutError(expr)

    try:
        with sync_playwright() as p:
            def launch():
                before = set(processes())
                br = p.chromium.launch(headless=True, channel="chromium", args=[
                    "--headless=new", "--use-angle=d3d11", "--ignore-gpu-blocklist", "--enable-gpu",
                    "--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream",
                    "--autoplay-policy=no-user-gesture-required", "--window-size=1400,900"])
                ps = processes()
                roots = [pid for pid in set(ps) - before
                         if ("chrom" in ps[pid][1] or "headless" in ps[pid][1]) and "chrom" not in ps.get(ps[pid][0], (0, ""))[1]
                         and "headless" not in ps.get(ps[pid][0], (0, ""))[1]]
                return br, roots

            def page(br, name):
                ctx = br.new_context(permissions=["microphone", "camera"], viewport={"width": 1400, "height": 860})
                pg = ctx.new_page()
                pg.on("pageerror", lambda e: log(f"page error ({name}): {e}"))
                pg.goto(base + "/")
                pg.click("#gateTabs [data-tab=signup]")
                f = pg.locator("#signupForm")
                f.locator("[name=code]").fill(invite()); f.locator("[name=name]").fill(name)
                f.locator("[name=password]").fill(PW); f.locator("[name=password2]").fill(PW)
                f.locator(".go").click()
                pg.locator("#app").wait_for(state="visible", timeout=20000)
                return pg

            ba, ra = launch(); bb, rb = launch(); bc, rc = launch()
            groups = {"A": ra, "B": rb, "C": rc, "server": srv.pid}
            pa, pb = page(ba, "alice"), page(bb, "bob")
            others = [page(bc, f"friend{i}") for i in range(6)]

            def run(name, note=""):
                time.sleep(a.settle)
                r = sample(groups, a.seconds)
                r["note"] = note
                results["scenarios"][name] = r
                log(f"{name:13s} A {r['A']['core_pct']:6.1f}% core ({r['A']['taskmgr_pct']:5.2f}% TM) {r['A']['mb']:5d} MB | "
                    f"B {r['B']['core_pct']:6.1f}% core ({r['B']['taskmgr_pct']:5.2f}% TM) {r['B']['mb']:5d} MB | "
                    f"6 others {r['C']['core_pct']:6.1f}% core | server {r['server']['core_pct']:5.1f}% core" + (f"  ({note})" if note else ""))

            for pg in (pa, pb):
                pg.locator("[data-voice]").first.click()
            wait(pa, "window.__disnuts.connected === 1"); wait(pb, "window.__disnuts.connected === 1")
            run("voice2", "A and B in voice")
            for pg in others:
                pg.locator("[data-voice]").first.click()
            for pg in [pa, pb] + others:
                wait(pg, "window.__disnuts.connected === 7", 60)
            run("voice8", "8 in voice, A has 7 connections")

            pb.evaluate("""() => { navigator.mediaDevices.getDisplayMedia = () => navigator.mediaDevices.getUserMedia(
                { video: { width: { exact: 1920 }, height: { exact: 1080 }, frameRate: 30 }, audio: false }); }""")
            pb.click("#shareBtn"); pb.click("#sqGo")
            playing = "document.querySelector('#screenTile video') && document.querySelector('#screenTile video').videoWidth > 0"
            for pg in [pa] + others[:3]:
                wait(pg, "!!document.querySelector('#screenTile [data-open]')", 20)
                pg.click("#screenTile [data-open]")
            for pg in [pa] + others[:3]:
                wait(pg, playing, 30)
            wait(pb, "window.__disnuts.viewers === 4", 10)
            time.sleep(8)   # let the bandwidth estimate ramp up to the full picture
            vinfo = pa.evaluate("() => { var v = document.querySelector('#screenTile video'); return v.videoWidth + 'x' + v.videoHeight; }")
            run("share4", f"B shares 1080p30 to 4 (A watching {vinfo})")

            pa.click("#screenTile [data-closestream]")
            wait(others[3], "!!document.querySelector('#screenTile [data-open]')", 20)
            others[3].click("#screenTile [data-open]")
            wait(others[3], playing, 30)
            wait(pb, "window.__disnuts.viewers === 4", 10)
            time.sleep(4)
            run("share4 A-off", "B still sends 4 copies; A in voice, not watching")
            for b in (ba, bb, bc):
                b.close()
    finally:
        srv.terminate()
        try:
            srv.wait(5)
        except subprocess.TimeoutExpired:
            srv.kill()
        import shutil
        for _ in range(20):
            shutil.rmtree(home, ignore_errors=True)
            if not home.exists():
                break
            time.sleep(0.5)
    if a.out:
        Path(a.out).write_text(json.dumps(results, indent=2), encoding="utf-8")
        log("saved " + a.out)


if __name__ == "__main__":
    main()
