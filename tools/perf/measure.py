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
    a = ap.parse_args()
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


if __name__ == "__main__":
    main()
