"""Disnuts' own window (WebView2) vs the Chrome/Edge app window: choosing, fallback, trust, autostart."""
from __future__ import annotations

import argparse
import datetime as dt
import os
from pathlib import Path

import pytest

from disnuts import appwindow as aw
from disnuts import cli, connect


# ---- which window --------------------------------------------------------------------------------
def pick(**kw):
    base = dict(force_browser=False, os_name="nt", env={}, runtime=lambda: "140.0.1", library=lambda: True)
    base.update(kw)
    return aw.choose_window(**base)[0]


def test_webview_is_the_default_on_windows():
    assert pick() == aw.WEBVIEW


def test_missing_runtime_falls_back_to_browser():
    assert pick(runtime=lambda: None) == aw.BROWSER


def test_missing_library_falls_back_to_browser():
    assert pick(library=lambda: False) == aw.BROWSER


def test_browser_flag_and_env_force_browser():
    assert pick(force_browser=True) == aw.BROWSER
    assert pick(env={"DISNUTS_WINDOW": "browser"}) == aw.BROWSER
    assert pick(env={"DISNUTS_WINDOW": "webview"}) == aw.WEBVIEW


def test_linux_always_uses_the_browser():
    assert pick(os_name="posix") == aw.BROWSER


class FakeReg:
    HKEY_LOCAL_MACHINE, HKEY_CURRENT_USER = "HKLM", "HKCU"
    REG_SZ, KEY_SET_VALUE = 1, 2

    def __init__(self, values=None):
        self.values = values or {}

    class _K:
        def __init__(self, path):
            self.path = path

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def OpenKey(self, root, path, *a):
        if not any(k[0] == (root, path) for k in self.values) and (root, path) not in getattr(self, "keys", set()):
            raise OSError("no key")
        return self._K((root, path))

    def CreateKeyEx(self, root, path, *a):
        self.keys = getattr(self, "keys", set()) | {(root, path)}
        return self._K((root, path))

    def QueryValueEx(self, k, name):
        if (k.path, name) not in self.values:
            raise OSError("no value")
        return self.values[(k.path, name)], 1

    def SetValueEx(self, k, name, _r, _t, value):
        self.values[(k.path, name)] = value

    def DeleteValue(self, k, name):
        if (k.path, name) not in self.values:
            raise OSError("no value")
        del self.values[(k.path, name)]


def test_webview2_runtime_detection():
    key = ("HKLM", "SOFTWARE\\WOW6432Node\\" + aw.WEBVIEW2_CLIENT)
    assert aw.webview2_version(FakeReg({(key, "pv"): "143.0.3650.80"})) == "143.0.3650.80"
    assert aw.webview2_version(FakeReg({(key, "pv"): "0.0.0.0"})) is None
    assert aw.webview2_version(FakeReg()) is None
    user = ("HKCU", "Software\\" + aw.WEBVIEW2_CLIENT)
    assert aw.webview2_version(FakeReg({(user, "pv"): "142.0.1"})) == "142.0.1"


# ---- connect() / app choose the window and fall back ---------------------------------------------
PROFILE = {"v": 1, "name": "carol", "server_url": "https://10.99.0.1:7787", "ca_spki": "PIN=", "login": {"token": "t"}}


@pytest.fixture
def friend(monkeypatch, tmp_path):
    monkeypatch.setenv("DISNUTS_LOCAL_DIR", str(tmp_path))
    monkeypatch.setattr(connect, "load_profile", lambda path=None: dict(PROFILE))
    monkeypatch.setattr(connect, "reachable", lambda url, timeout=1.5: True)
    calls = {}
    monkeypatch.setattr(connect, "run_window", lambda *a, **k: calls.setdefault("browser", a))
    monkeypatch.setattr(connect, "find_browser", lambda: "chrome.exe")
    monkeypatch.setattr(connect, "LocalHelper", lambda: None)
    return calls


def test_connect_opens_the_webview_window(friend, monkeypatch):
    from disnuts import webshell
    seen = {}
    monkeypatch.setattr(aw, "choose_window", lambda force=False, **k: (aw.WEBVIEW, "test"))
    monkeypatch.setattr(webshell, "run_shell", lambda spec, instance=None: seen.setdefault("spec", spec) and aw.ShellResult())
    assert connect.connect() == 0
    spec = seen["spec"]
    assert spec.pin == "PIN=" and spec.server_url == PROFILE["server_url"] and spec.url.startswith(PROFILE["server_url"])
    assert "lh=" not in spec.url            # no Chrome mic-reset helper in the WebView2 window
    assert "browser" not in friend


def test_connect_falls_back_when_webview2_fails(friend, monkeypatch):
    from disnuts import webshell

    def boom(spec, instance=None):
        raise webshell.ShellUnavailable("no runtime")
    monkeypatch.setattr(aw, "choose_window", lambda force=False, **k: (aw.WEBVIEW, "test"))
    monkeypatch.setattr(webshell, "run_shell", boom)
    assert connect.connect() == 0
    assert friend["browser"][0] == "chrome.exe"


def test_connect_browser_flag_skips_webview(friend, monkeypatch):
    from disnuts import webshell
    monkeypatch.setattr(webshell, "run_shell", lambda *a, **k: pytest.fail("webview used"))
    assert connect.connect(force_browser=True) == 0
    assert friend["browser"][0] == "chrome.exe"


def test_connect_second_start_focuses_the_first(friend, monkeypatch):
    from disnuts import webshell
    monkeypatch.setattr(aw, "choose_window", lambda force=False, **k: (aw.WEBVIEW, "test"))
    monkeypatch.setattr(connect, "claim_window", lambda: None)
    monkeypatch.setattr(webshell, "run_shell", lambda *a, **k: pytest.fail("second window"))
    assert connect.connect() == 0
    assert "browser" not in friend


def test_cli_parses_browser_and_tray_flags():
    p = cli.build_parser()
    for argv in (["app", "--browser"], ["--browser", "app"], ["connect", "--browser", "--tray"], ["--browser"]):
        a = p.parse_args(argv)
        assert a.browser_mode is True, argv
    assert p.parse_args(["app"]).browser_mode is False
    assert p.parse_args(["--tray"]).tray is True and p.parse_args(["app"]).tray is False


def test_open_app_window_uses_browser_when_forced(monkeypatch):
    import subprocess
    started = []
    monkeypatch.setattr(subprocess, "Popen", lambda args, **k: started.append(args))
    monkeypatch.setattr(os.path, "exists", lambda p: p.endswith("chrome.exe"))
    monkeypatch.setenv("PROGRAMFILES", "C:\\PF")
    cli.open_app_window("https://x:1/#t=abc", force_browser=True)
    assert started and started[0][1] == "--app=https://x:1/#t=abc"


# ---- one window per session -----------------------------------------------------------------------
def test_instance_name_is_per_data_folder(tmp_path):
    a, b = aw.instance_name(tmp_path / "a"), aw.instance_name(tmp_path / "b")
    assert a != b and a.startswith("Local\\Disnuts-App-")


@pytest.mark.skipif(os.name != "nt", reason="Windows named objects")
def test_single_instance_signals_the_first(tmp_path):
    import threading
    name = aw.instance_name(tmp_path)
    first = aw.SingleInstance(name)
    assert first.acquire()
    shown = threading.Event()
    first.listen(shown.set)
    second = aw.SingleInstance(name)
    assert not second.acquire()
    assert second.signal()
    assert shown.wait(5)
    first.release()
    third = aw.SingleInstance(name)
    assert third.acquire()             # free again once the first one quits
    third.release()


# ---- Start with Windows ---------------------------------------------------------------------------
def test_autostart_is_off_by_default_and_toggles():
    reg = FakeReg()
    assert aw.autostart_enabled(reg) is False
    assert aw.set_autostart(True, reg, command='"C:\\D\\disnuts.exe" --tray') is True
    assert aw.autostart_enabled(reg) is True
    assert reg.values[(("HKCU", aw.RUN_KEY), "Disnuts")] == '"C:\\D\\disnuts.exe" --tray'
    assert aw.set_autostart(False, reg) is False
    assert aw.autostart_enabled(reg) is False
    assert aw.set_autostart(False, reg) is False      # already off: fine


def test_autostart_command_starts_in_the_tray():
    assert aw.autostart_command(Path("C:/D/disnuts.exe"), frozen=True) == f'"{Path("C:/D/disnuts.exe")}" --tray'
    assert aw.autostart_command(Path("C:/src/run_disnuts.py"), frozen=False).endswith('run_disnuts.py" --tray')


# ---- trusting only the Disnuts CA -----------------------------------------------------------------
def _ca_and_leaf(tmp_path):
    from disnuts import tls
    tls.ensure_server_cert(tmp_path)
    ca = (tmp_path / "ca.crt").read_text("ascii")
    full = (tmp_path / "server.crt").read_text("ascii")
    leaf = full.split("-----END CERTIFICATE-----")[0] + "-----END CERTIFICATE-----\n"
    return ca, leaf


def test_chain_signed_by_the_pinned_ca_is_trusted(tmp_path):
    ca, leaf = _ca_and_leaf(tmp_path / "a")
    pin = aw.pin_from_pem(ca)
    assert aw.chain_is_pinned(leaf, [ca], pin)


def test_other_ca_or_forged_chain_is_refused(tmp_path):
    ca, leaf = _ca_and_leaf(tmp_path / "a")
    ca2, leaf2 = _ca_and_leaf(tmp_path / "b")
    pin = aw.pin_from_pem(ca)
    assert not aw.chain_is_pinned(leaf2, [ca2], pin)       # someone else's Disnuts
    assert not aw.chain_is_pinned(leaf2, [ca], pin)        # our CA sent along, but it didn't sign this
    assert not aw.chain_is_pinned(leaf, [], pin)           # CA not in the chain: can't check, refuse
    assert not aw.chain_is_pinned(leaf, [ca], None)
    assert not aw.chain_is_pinned("garbage", [ca], pin)


def test_expired_certificate_is_refused(tmp_path):
    ca, leaf = _ca_and_leaf(tmp_path / "a")
    later = dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=4000)
    assert not aw.chain_is_pinned(leaf, [ca], aw.pin_from_pem(ca), now=later)


# ---- permissions ----------------------------------------------------------------------------------
def test_media_allowed_only_for_the_server():
    srv = "https://10.99.0.1:7787"
    for kind in ("Microphone", "Camera", "Notifications", "ClipboardRead", "Autoplay"):
        assert aw.permission_allowed(kind, srv + "/", srv) is True
    assert aw.permission_allowed("Microphone", "https://evil.example/", srv) is None
    assert aw.permission_allowed("Microphone", "https://10.99.0.1:7788/", srv) is None
    assert aw.permission_allowed("Geolocation", srv + "/", srv) is None


def test_same_origin_default_ports():
    assert aw.same_origin("https://a/x", "https://A:443/")
    assert not aw.same_origin("http://a/", "https://a/")


# ---- WebView2 arguments keep the lean rules ---------------------------------------------------------
def test_webview_args_keep_throttling_and_gpu(monkeypatch):
    from disnuts import webshell
    monkeypatch.delenv(webshell.EXTRA_ARGS_ENV, raising=False)
    args = webshell.browser_arguments()
    assert "WebRtcHideLocalIpsWithMdns" in args and "ElasticOverscroll" in args
    assert args.count("--disable-features=") == 1
    for bad in ("--disable-gpu", "--disable-background-timer-throttling", "--disable-renderer-backgrounding",
                "--disable-backgrounding-occluded-windows", "--ignore-certificate-errors "):
        assert bad not in args
    monkeypatch.setenv(webshell.EXTRA_ARGS_ENV, "--disable-features=Foo --remote-debugging-port=9")
    args = webshell.browser_arguments()
    assert args.count("--disable-features=") == 1 and ",Foo" in args and "--remote-debugging-port=9" in args


# ---- the update slot (not an updater) -------------------------------------------------------------
def test_updater_slot_only_remembers():
    u = aw.Updater("1.0.0")
    assert u.on_server_version("1.1.0", aw.ShellState()) is None
    assert u.server_version == "1.1.0"


def test_launch_after_none_is_noop():
    aw.launch_after(None)
    aw.launch_after([])


def test_shell_reports_page_state_and_update_label(monkeypatch):
    from disnuts import webshell

    class U(aw.Updater):
        def on_server_version(self, v, state):
            super().on_server_version(v, state)
            return "Update to " + v if v != self.current else None

    sh = webshell.Shell(aw.WindowSpec(url="https://x/", server_url="https://x"), updater=U("1.0.0"))
    sh.on_page_state({"inVoice": True, "muted": True, "server": "1.0.0"})
    assert sh.state.in_voice and sh.state.muted and sh.update_label is None
    sh.on_page_state({"inVoice": False, "server": "1.1.0"})
    assert sh.update_label == "Update to 1.1.0" and not sh.state.in_voice
