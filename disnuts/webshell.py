"""Disnuts' own window on Windows: WebView2 (through pywebview) plus a tray icon.

  - a real window with the Disnuts icon and title; × quits Disnuts (same as Quit in the tray menu)
  - tray icon: Open, Mute/Unmute, Quit (and a hidden "update ready" item, see appwindow.Updater)
  - opens at 80% of the monitor's work area, centred (or at a saved spot); per-monitor DPI aware,
    so it stays sharp and the right size at 100-175% scaling and when dragged between monitors
  - one window per Windows session: a second start brings this one to the front
  - trusts only the Disnuts server's own certificate authority (appwindow.chain_is_pinned), and
    only when Windows' normal check fails; nothing is turned off for other sites
  - mic, camera, notifications, clipboard and autoplay are allowed for the server's own pages
    without a prompt each start; screen share uses WebView2's own picker
  - the window stays on the server: links elsewhere open in the normal browser
  - runs below normal priority (the game comes first), like the Chrome window; WebView2's own
    background throttling stays on, and minimised/hidden pages are told they're hidden

Only imported on Windows when appwindow.choose_window() said WEBVIEW. Raises ShellUnavailable
when WebView2 can't start, so the caller can open the Chrome/Edge window instead.
"""
from __future__ import annotations

import logging
import os
import threading
import webbrowser
from pathlib import Path

from .appwindow import (ShellResult, ShellState, Updater, WindowSpec, chain_is_pinned, initial_bounds,
                        permission_allowed, same_origin, autostart_enabled, set_autostart)

log = logging.getLogger("disnuts.window")

ICON = Path(__file__).with_name("disnuts.ico")
BG = "#1b2430"

# pywebview's own browser arguments plus Disnuts'. Chromium reads only one --disable-features, so
# they are merged. WebRtcHideLocalIpsWithMdns: show real (VPN) addresses to WebRTC, same reason as
# connect.browser_args. Never add --disable-gpu, --disable-background-timer-throttling,
# --disable-renderer-backgrounding or --disable-backgrounding-occluded-windows (tests check this).
DISABLE_FEATURES = ["ElasticOverscroll", "WebRtcHideLocalIpsWithMdns"]
ARGS_ENV = "WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"
EXTRA_ARGS_ENV = "DISNUTS_WEBVIEW_ARGS"      # diagnostics / perf runs only, e.g. fake media devices

TRAY_TIP = "Disnuts"
MIN_SIZE = (760, 520)       # logical (96 dpi) pixels; the page's narrowest layout is built for 760


class ShellUnavailable(Exception):
    pass


def browser_arguments(extra: list[str] | tuple = ()) -> str:
    args = ["--disable-features=" + ",".join(DISABLE_FEATURES)]
    for a in list(extra) + (os.environ.get(EXTRA_ARGS_ENV, "").split() if os.environ.get(EXTRA_ARGS_ENV) else []):
        if a.startswith("--disable-features="):
            args[0] += "," + a.split("=", 1)[1]
        else:
            args.append(a)
    return " ".join(args)


def per_monitor_dpi() -> bool:
    """Make this process per-monitor DPI aware (v2) before any window exists. pywebview only calls
    SetProcessDPIAware (one system-wide scale): on a second monitor with different scaling Windows
    then stretches the window's bitmap (blurry) and sizes come out wrong. The first call wins, so
    this goes before webview.start; pywebview's later call then changes nothing."""
    if os.name != "nt":
        return False
    import ctypes
    u32 = ctypes.windll.user32
    try:
        u32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        if u32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):      # PER_MONITOR_AWARE_V2
            return True
    except (AttributeError, OSError):                                     # before Windows 10 1703
        pass
    try:
        return ctypes.windll.shcore.SetProcessDpiAwareness(2) == 0        # PROCESS_PER_MONITOR_DPI_AWARE
    except (AttributeError, OSError):
        return False


def lower_priority():
    """Below normal for this process; WebView2's processes start from it and inherit it."""
    if os.name != "nt" or os.environ.get("DISNUTS_NORMAL_PRIORITY") == "1":
        return
    import ctypes
    from .connect import BELOW_NORMAL_PRIORITY_CLASS
    k32 = ctypes.windll.kernel32
    k32.SetPriorityClass(k32.GetCurrentProcess(), BELOW_NORMAL_PRIORITY_CLASS)


class ShellApi:
    """What the page can ask of the window (window.pywebview.api.*). Only the server's own pages
    run in this window (see Shell._on_navigation)."""

    def __init__(self, shell: "Shell"):
        self._shell = shell

    def report(self, state):
        """The page tells the window what the tray needs: in voice, muted, the server's version."""
        self._shell.on_page_state(state if isinstance(state, dict) else {})
        return True

    def info(self):
        from . import __version__
        return {"version": __version__, "autostart": autostart_enabled(), "update": self._shell.update_label}

    def close_quits(self):
        """Here only so the page can tell this window quits on × (1.0.3 and older hid to the tray)."""
        return True

    def set_autostart(self, on):
        return set_autostart(bool(on))

    def install_update(self):
        """The page's "Update ready" button: same as the tray item (Windows asks first; never in a call)."""
        return self._shell.start_update()

    # ---- the in-game overlay (disnuts/overlay.py) ------------------------------------------------
    def overlay(self, state):
        """Who's in voice and how loud, sent only when it changes. Returns the picture keys the
        overlay still needs from the page (uploaded photos, initials)."""
        ov = self._shell.overlay
        if ov is None or not isinstance(state, dict):
            return []
        ov.feed(state)
        return ov.wanted()

    def overlay_pic(self, key, pics):
        """One person's tile pictures, drawn by the page (photos and initials), once per change."""
        ov = self._shell.overlay
        if ov is None or not isinstance(key, str) or not key.startswith("pic:") or len(key) > 200:
            return False
        from .overlay_pack import PackError, Pictures
        try:
            ov.pictures(key, Pictures.from_page(key, pics))
        except PackError as e:
            log.info("overlay picture %s: %s", key[:40], e)
            return False
        return True

    def overlay_presets(self):
        """Portraits the overlay has ready-made talking pictures for; the page draws the rest."""
        from .overlay_pack import available
        return available() if self._shell.overlay is not None else []


class Shell:
    def __init__(self, spec: WindowSpec, updater: Updater | None = None, instance=None):
        self.spec = spec
        self.updater = updater or Updater()
        self.updater.attach(self)
        self.instance = instance
        self.state = ShellState(hidden=spec.start_hidden)
        self.result = ShellResult()
        self.update_label: str | None = None
        self.window = None
        self.form = None
        self.tray = None
        self.failed: str | None = None
        self.quitting = False
        self._lock = threading.Lock()
        self.overlay = None
        self._placing = False

    # ---- start / stop ------------------------------------------------------------------------
    def run(self) -> ShellResult:
        os.environ[ARGS_ENV] = browser_arguments(self.spec.extra_args)
        try:
            import importlib
            import webview
            importlib.import_module("webview.guilib").initialize("edgechromium")
            winforms = importlib.import_module("webview.platforms.winforms")
        except Exception as e:                       # pythonnet / .NET / pywebview can't load
            raise ShellUnavailable(f"{e.__class__.__name__}: {e}") from None
        if not getattr(winforms, "is_chromium", False):
            raise ShellUnavailable("WebView2 is not available")
        lower_priority()
        log.info("per-monitor DPI aware: %s", per_monitor_dpi())
        from .connect import local_dir
        storage = local_dir() / "webview"
        storage.mkdir(parents=True, exist_ok=True)
        webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
        webview.settings["ALLOW_DOWNLOADS"] = True
        try:   # group the taskbar button with the Start menu shortcut, so a pinned Disnuts shows the headset
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Disnuts.App")
        except Exception:
            pass
        self.window = webview.create_window(
            self.spec.title, self.spec.url, js_api=ShellApi(self), width=1400, height=900, min_size=MIN_SIZE,
            x=self.spec.x, y=self.spec.y, hidden=self.spec.start_hidden, background_color=BG, text_select=True)
        self.window.events.before_show += self._on_before_show
        if self.instance:
            self.instance.listen(self.show)
        self._start_overlay()
        webview.start(gui="edgechromium", private_mode=False, storage_path=str(storage),
                      icon=str(ICON) if ICON.exists() else None)
        if self.failed:
            raise ShellUnavailable(self.failed)
        return self.result

    def _invoke(self, fn):
        """Run fn on the window's thread (fire and forget). Safe from any thread."""
        form = self.form
        if form is None:
            return
        from System import Action
        try:
            if form.InvokeRequired:
                form.BeginInvoke(Action(fn))
            else:
                fn()
        except Exception:
            log.exception("window call failed")

    def show(self):
        self._invoke(self._show_ui)

    def hide(self):
        self._invoke(self._hide_ui)

    def quit(self, reason: str = "quit", after: list[str] | None = None):
        """Close for real (tunnel goes down after). `after` starts once everything has shut down."""
        self.result.quit_reason = reason
        self.updater.stop()
        if after:
            self.result.after = list(after)
        self.quitting = True
        self._invoke(lambda: self.form.Close())

    def restart_into(self, command: list[str]):
        """Close Disnuts, then run `command` (e.g. an installer that reopens Disnuts when done).
        The path a later self-update uses; nothing calls it yet."""
        self.quit("restart", after=command)

    # ---- window thread ---------------------------------------------------------------------
    def _on_before_show(self, window):
        """Runs on the window's thread, after the form exists and before it is shown."""
        import System.Windows.Forms as WF
        self.form = window.native
        wv = self.form.webview
        wv.CoreWebView2InitializationCompleted += self._on_core_ready
        self.form.FormClosing += self._on_form_closing
        self.form.FormClosed += self._on_form_closed
        self.form.Resize += self._on_resize
        try:
            self._place(WF)
        except Exception:
            log.exception("window placement")
        try:
            self.form.DpiChanged += self._on_dpi_changed
        except Exception:                            # .NET without DpiChanged: Windows' default handling
            log.debug("no DpiChanged event")
        self._make_tray(WF)

    def _dpi_scale(self) -> float:
        import ctypes
        try:
            return ctypes.windll.user32.GetDpiForWindow(self.form.Handle.ToInt64()) / 96 or 1.0
        except Exception:
            return 1.0

    def _place(self, WF):
        """80% of the work area of the monitor under the mouse (or the one holding the saved spot),
        centred. Physical pixels throughout; pywebview's 1400x900 is only the fallback."""
        from System.Drawing import Point, Rectangle, Size
        f = self.form
        saved = (f.Location.X, f.Location.Y) if self.spec.x is not None and self.spec.y is not None else None
        screen = WF.Screen.FromPoint(Point(*saved)) if saved else WF.Screen.FromPoint(WF.Cursor.Position)
        wa = screen.WorkingArea
        self._placing = True
        try:
            f.StartPosition = WF.FormStartPosition.Manual
            f.Location = Point(wa.X + wa.Width // 2, wa.Y + wa.Height // 2)   # on that monitor first: its DPI
            s = self._dpi_scale()
            mins = (int(MIN_SIZE[0] * s), int(MIN_SIZE[1] * s))
            f.MinimumSize = Size(*mins)
            x, y, w, h = initial_bounds((wa.X, wa.Y, wa.Width, wa.Height), mins, saved)
            if saved and not screen.Bounds.Contains(Point(*saved)):
                x, y = saved                        # parked off every screen on purpose (perf and smoke tests)
            f.Bounds = Rectangle(x, y, w, h)
        finally:
            self._placing = False

    def _on_dpi_changed(self, sender, e):
        """Dragged to a monitor with other scaling: take Windows' suggested size (same look, sharp) and
        keep the minimum in step. WebView2 rescales the page by itself."""
        if self._placing:
            e.Cancel = True
            return
        from System.Drawing import Size
        s = e.DeviceDpiNew / 96
        self.form.MinimumSize = Size(int(MIN_SIZE[0] * s), int(MIN_SIZE[1] * s))
        self.form.Bounds = e.SuggestedRectangle
        e.Cancel = True                              # done here; WinForms must not scale it again

    def _make_tray(self, WF):
        from System.Drawing import Font, FontStyle, Icon
        tray = WF.NotifyIcon()
        if ICON.exists():
            tray.Icon = Icon(str(ICON))
        tray.Text = TRAY_TIP
        menu = WF.ContextMenuStrip()
        self.mi_open = WF.ToolStripMenuItem("Open")
        self.mi_open.Font = Font(self.mi_open.Font, FontStyle.Bold)
        self.mi_open.Click += lambda s, e: self._show_ui()
        self.mi_mute = WF.ToolStripMenuItem("Mute")
        self.mi_mute.Click += lambda s, e: self._tray_mute()
        self.mi_update = WF.ToolStripMenuItem("Update ready")
        self.mi_update.Visible = False
        self.mi_update.Click += lambda s, e: self._tray_update()
        self.mi_quit = WF.ToolStripMenuItem("Quit")
        self.mi_quit.Click += lambda s, e: self.quit("tray")
        for it in (self.mi_open, self.mi_mute, self.mi_update):
            menu.Items.Add(it)
        menu.Items.Add(WF.ToolStripSeparator())
        menu.Items.Add(self.mi_quit)
        menu.Opening += lambda s, e: self._refresh_menu()
        tray.ContextMenuStrip = menu
        tray.MouseClick += self._on_tray_click
        tray.Visible = True
        self.tray = tray

    def _refresh_menu(self):
        st = self.state
        self.mi_mute.Enabled = st.in_voice
        self.mi_mute.Text = "Unmute" if st.in_voice and st.muted else "Mute"
        self.mi_update.Visible = bool(self.update_label)
        if self.update_label:
            self.mi_update.Text = self.update_label
            self.mi_update.Enabled = not st.in_voice      # never during a voice call

    def _on_tray_click(self, sender, e):
        import System.Windows.Forms as WF
        if e.Button == WF.MouseButtons.Left:
            if self.form.Visible and self.form.WindowState != WF.FormWindowState.Minimized:
                self._hide_ui()
            else:
                self._show_ui()

    def _tray_mute(self):
        try:
            self.form.webview.ExecuteScriptAsync("window.DisnutsShell && window.DisnutsShell.toggleMute()")
        except Exception:
            log.exception("tray mute")

    def _tray_update(self):
        self.start_update()

    def start_update(self) -> bool:
        """Run the update off the window thread: Windows' Yes/No prompt would freeze the window."""
        if self.state.in_voice or not self.update_label:
            return False
        threading.Thread(target=self.updater.on_click, args=(self,), name="disnuts-install", daemon=True).start()
        return True

    def set_update_label(self, label: str | None):
        """From the updater's background thread: show or clear "Update ready"."""
        with self._lock:
            if label == self.update_label:
                return
            self.update_label = label
        self._invoke(self._show_update_state)
        self._invoke(lambda: self.form.webview.ExecuteScriptAsync(
            "window.DisnutsShell && window.DisnutsShell.updateChanged && window.DisnutsShell.updateChanged()"))

    def _show_ui(self):
        import System.Windows.Forms as WF
        f = self.form
        f.Show()
        if f.WindowState == WF.FormWindowState.Minimized:
            f.WindowState = WF.FormWindowState.Normal
        f.webview.Visible = True
        f.Activate()
        try:
            import ctypes
            ctypes.windll.user32.SetForegroundWindow(f.Handle.ToInt64())
        except Exception:
            pass
        self.state.hidden = False

    def _hide_ui(self):
        # The WebView2 control doesn't pass its form's Hide on to the page: hide it first, so the page
        # knows it's hidden and Chromium throttles it like a minimised Chrome window (voice keeps going).
        self.form.webview.Visible = False
        self.form.Hide()
        self.state.hidden = True

    def _on_resize(self, sender, e):
        # Chrome tells a minimised page it's hidden (and throttles it); the WebView2 control doesn't
        # by itself, so do it here. Voice keeps running either way.
        import System.Windows.Forms as WF
        wv = self.form.webview
        minimised = self.form.WindowState == WF.FormWindowState.Minimized
        if wv.Visible == minimised:
            wv.Visible = not minimised

    def _on_form_closing(self, sender, e):
        import System.Windows.Forms as WF
        if self.quitting:
            return
        self.quitting = True                # × (or Alt+F4) quits, like Quit in the tray menu
        self.result.quit_reason = "window" if e.CloseReason == WF.CloseReason.UserClosing else str(e.CloseReason)

    def _start_overlay(self):
        if os.environ.get("DISNUTS_NO_OVERLAY") == "1":
            return
        try:
            from .overlay import Overlay
            ov = Overlay()
            if ov.start():
                self.overlay = ov
        except Exception:
            log.exception("overlay didn't start")

    def _on_form_closed(self, sender, e):
        if self.overlay is not None:
            self.overlay.stop()
            self.overlay = None
        if self.tray is not None:
            self.tray.Visible = False
            self.tray.Dispose()
            self.tray = None
        if self.instance:
            self.instance.release()

    def _on_core_ready(self, sender, args):
        if not args.IsSuccess:
            self.failed = "WebView2 didn't start: " + str(args.InitializationException)
            self.quit("failed")
            return
        from Microsoft.Web.WebView2.Core import CoreWebView2WebResourceContext
        core = sender.CoreWebView2
        core.ServerCertificateErrorDetected += self._on_cert_error
        core.PermissionRequested += self._on_permission
        core.NavigationStarting += self._on_navigation
        edge = self.form.browser
        # pywebview calls into Python for every request and response, and asks "Save as" for every
        # download: drop those (CPU per request; downloads go to Downloads like in Chrome).
        def drop_filter():
            core.RemoveWebResourceRequestedFilter("*", CoreWebView2WebResourceContext.All)

        def drop_request():
            core.WebResourceRequested -= edge.on_web_resource_request

        def drop_response():
            core.WebResourceResponseReceived -= edge.on_web_resource_response

        def drop_download():
            core.DownloadStarting -= edge.on_download_starting

        for undo in (drop_filter, drop_request, drop_response, drop_download):
            try:
                undo()
            except Exception as ex:
                log.debug("couldn't drop a pywebview hook: %s", ex)
        s = core.Settings
        s.AreDefaultContextMenusEnabled = True      # copy / paste / spelling on right-click, like Chrome
        s.AreBrowserAcceleratorKeysEnabled = True    # F5, Ctrl+F, zoom keys
        s.AreDevToolsEnabled = os.environ.get("DISNUTS_DEVTOOLS") == "1"
        s.IsStatusBarEnabled = False

    def _on_cert_error(self, sender, args):
        from Microsoft.Web.WebView2.Core import CoreWebView2ServerCertificateErrorAction as Act
        ok = False
        try:
            cert = args.ServerCertificate
            ok = chain_is_pinned(str(cert.ToPemEncoding()), [str(p) for p in cert.PemEncodedIssuerCertificateChain],
                                 self.spec.pin)
        except Exception:
            log.exception("certificate check")
        log.info("certificate for %s: %s", args.RequestUri, "the Disnuts server's own CA" if ok else "refused")
        args.Action = Act.AlwaysAllow if ok else Act.Cancel

    def _on_permission(self, sender, args):
        from Microsoft.Web.WebView2.Core import CoreWebView2PermissionState
        kind = str(args.PermissionKind).rsplit(".", 1)[-1]
        if permission_allowed(kind, str(args.Uri), self.spec.server_url):
            args.State = CoreWebView2PermissionState.Allow
            for attr in ("SavesInProfile", "Handled"):
                try:
                    setattr(args, attr, True)
                except Exception:
                    pass

    def _on_navigation(self, sender, args):
        uri = str(args.Uri)
        if uri.startswith(("about:", "data:")) or same_origin(uri, self.spec.server_url):
            return
        args.Cancel = True                           # keep the window on the Disnuts server
        if uri.startswith(("https://", "http://")) and args.IsUserInitiated:
            webbrowser.open(uri)

    # ---- page → window ----------------------------------------------------------------------
    def on_page_state(self, d: dict):
        with self._lock:
            self.state.in_voice = bool(d.get("inVoice"))
            self.state.muted = bool(d.get("muted"))
            v = d.get("server")
            if isinstance(v, str) and v and v != self.state.server_version:
                self.state.server_version = v[:40]
                label = self.updater.on_server_version(self.state.server_version, self.state)
                if label != self.update_label:
                    self.update_label = label
                    self._invoke(self._show_update_state)

    def _show_update_state(self):
        """"Update ready" in the tray menu, the tray tooltip and the window title (window thread)."""
        label = self.update_label
        self._refresh_menu()
        if self.tray is not None:
            self.tray.Text = (TRAY_TIP + ": " + label)[:63] if label else TRAY_TIP
        if self.form is not None:
            self.form.Text = self.spec.title + (" · " + label if label else "")


def run_shell(spec: WindowSpec, updater: Updater | None = None, instance=None) -> ShellResult:
    return Shell(spec, updater, instance).run()
