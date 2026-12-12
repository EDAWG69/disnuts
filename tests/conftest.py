"""Every test runs with its own throwaway folders: never the real %APPDATA%\\disnuts,
%LOCALAPPDATA%\\Disnuts or the host's WireGuard folder (slots.json, devices.json, disnuts.conf),
and never a real app window."""
import pytest


@pytest.fixture(autouse=True)
def _isolate_folders(tmp_path_factory, monkeypatch):
    base = tmp_path_factory.mktemp("iso")
    monkeypatch.setenv("DISNUTS_HOME", str(base / "home"))
    monkeypatch.setenv("DISNUTS_LOCAL_DIR", str(base / "local"))
    monkeypatch.setenv("DISNUTS_WG_CONF", str(base / "wireguard" / "disnuts.conf"))
    # Never open a real WebView2 window from a test: code that picks the window sees "browser"
    # (tests of the WebView2 path stub appwindow.choose_window / webshell.run_shell themselves).
    monkeypatch.setenv("DISNUTS_WINDOW", "browser")
    yield
