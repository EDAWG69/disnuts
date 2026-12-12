"""Runs Disnuts' WebView2 window (disnuts/webshell.py) for the perf tool and smoke tests.

    python tools/perf/webview_host.py URL [--pin SPKI] [--x X --y Y] [--hidden]

Same window, tray and settings as disnuts.exe, in its own temp data folder (DISNUTS_LOCAL_DIR), so
it never meets the real Disnuts. Extra WebView2 arguments (a remote-debugging port, fake media
devices) come from DISNUTS_WEBVIEW_ARGS. Commands on stdin, one per line:
    hide | show | minimize | restore | quit | state
"""
from __future__ import annotations

import argparse
import sys
import threading
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from disnuts.appwindow import SingleInstance, WindowSpec, instance_name  # noqa: E402
from disnuts.connect import local_dir  # noqa: E402
from disnuts.webshell import Shell  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("url")
    ap.add_argument("--pin")
    ap.add_argument("--x", type=int)
    ap.add_argument("--y", type=int)
    ap.add_argument("--hidden", action="store_true")
    a = ap.parse_args()
    import logging
    logging.basicConfig(level=logging.INFO, format="%(name)s %(levelname)s %(message)s")
    u = urlsplit(a.url)
    inst = SingleInstance(instance_name(local_dir()))
    if not inst.acquire():
        print("already running", flush=True)
        inst.signal()
        return
    shell = Shell(WindowSpec(url=a.url, server_url=f"{u.scheme}://{u.netloc}", pin=a.pin, x=a.x, y=a.y,
                             start_hidden=a.hidden), instance=inst)

    def commands():
        import System.Windows.Forms as WF
        for line in sys.stdin:
            c = line.strip()
            if c == "hide":
                shell.hide()
            elif c == "show":
                shell.show()
            elif c == "minimize":
                shell._invoke(lambda: setattr(shell.form, "WindowState", WF.FormWindowState.Minimized))
            elif c == "restore":
                shell._invoke(lambda: setattr(shell.form, "WindowState", WF.FormWindowState.Normal))
            elif c == "state":
                print("state", shell.state, "label", shell.update_label, flush=True)
            elif c.startswith("menushot "):
                path = c[9:]

                def shot():
                    from System.Drawing import Bitmap, Point, Rectangle
                    m = shell.tray.ContextMenuStrip
                    shell._refresh_menu()
                    m.Show(Point(-2400, 200))
                    bmp = Bitmap(m.Width, m.Height)
                    m.DrawToBitmap(bmp, Rectangle(0, 0, m.Width, m.Height))
                    bmp.Save(path)
                    m.Close()
                    print("menushot", path, flush=True)
                shell._invoke(shot)
            elif c.startswith("js "):
                print("js", shell.window.evaluate_js(c[3:]), flush=True)
            elif c == "debug":
                def dbg():
                    from System.Reflection import BindingFlags
                    wv = shell.form.webview
                    f = wv.GetType().GetField("_coreWebView2Controller", BindingFlags.NonPublic | BindingFlags.Instance)
                    ctl = f.GetValue(wv) if f else None
                    print("debug form", shell.form.Visible, shell.form.WindowState, "wv", wv.Visible,
                          "controller", ctl.IsVisible if ctl else None, flush=True)
                shell._invoke(dbg)
            elif c == "quit":
                shell.quit("host")
                return
        shell.quit("stdin closed")

    def start_commands():
        import time
        while shell.form is None:
            time.sleep(0.1)
        threading.Thread(target=commands, daemon=True).start()

    threading.Thread(target=start_commands, daemon=True).start()
    r = shell.run()
    print("closed", r.quit_reason, flush=True)


if __name__ == "__main__":
    main()
