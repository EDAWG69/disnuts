"""Every test runs with its own throwaway folders: never the real %APPDATA%\\disnuts,
%LOCALAPPDATA%\\Disnuts or the host's WireGuard folder (slots.json, devices.json, disnuts.conf)."""
import pytest


@pytest.fixture(autouse=True)
def _isolate_folders(tmp_path_factory, monkeypatch):
    base = tmp_path_factory.mktemp("iso")
    monkeypatch.setenv("DISNUTS_HOME", str(base / "home"))
    monkeypatch.setenv("DISNUTS_LOCAL_DIR", str(base / "local"))
    monkeypatch.setenv("DISNUTS_WG_CONF", str(base / "wireguard" / "disnuts.conf"))
    yield
