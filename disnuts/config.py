"""Where Disnuts keeps things, and the server/client config files.

Everything lives in one per-user "home" folder, so the program itself can sit anywhere:
  Windows: %APPDATA%\\disnuts
  Linux:   $XDG_DATA_HOME/disnuts or ~/.local/share/disnuts
           (the Debian service uses /var/lib/disnuts)
Override with the DISNUTS_HOME environment variable or `disnuts --home DIR ...`.

Inside it:
  server.toml   server settings (host only)
  data/         disnuts.db (SQLite) + clips/ (host only)
  client.json   your server address, name and token
  web/          optional hotfix copies of app.html / app.js / app.css (host only)
"""
from __future__ import annotations

import json
import os
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

APP = "disnuts"
DEFAULT_PORT = 7787

_home_override: str | None = None


def set_home(path: str | None):
    global _home_override
    _home_override = path


def home() -> Path:
    if _home_override:
        return Path(_home_override).expanduser().resolve()
    env = os.environ.get("DISNUTS_HOME")
    if env:
        return Path(env).expanduser().resolve()
    if os.name == "nt":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / APP
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / APP


DEFAULT_SERVER_TOML = f"""# Disnuts server settings. Restart the server after editing.

# 0.0.0.0 = listen on every network card. Reach it over your own VPN (e.g. WireGuard).
host = "0.0.0.0"

# {DEFAULT_PORT} avoids OBS, Plex (32400), Jellyfin (8096), Sunshine (47984-48010)
# and RTMP (1935). Change it if something else already uses it.
port = {DEFAULT_PORT}

# Messages database and uploaded clips. Relative paths are inside this folder.
data_dir = "data"

# How long a `disnuts invite` code stays valid.
invite_minutes = 30

# Run the server at below-normal CPU priority so it never competes with a stream.
low_priority = true

# Built-in HTTPS with the server's own certificate authority (data/tls/ca.crt).
# Browsers only allow the mic and screen share on HTTPS. Set false only for local testing.
tls = true

# Extra names/IPs to put in the HTTPS certificate, besides this machine's own
# addresses (which are added automatically), e.g. ["10.8.0.1", "disnuts.home"].
tls_hosts = []

# The address friends open, used in links the server prints, e.g. "https://10.8.0.1:7787".
# Empty = worked out from this machine's addresses.
public_url = ""

# Hotfix folder for the web app. If app.html, app.js or app.css is in this folder the server
# serves that copy instead of the one built into the program (each file on its own), and open
# windows are offered a "new version, reload" prompt when the files change. No restart needed.
# Empty = the "web" folder next to this file.
web_dir = ""
"""


@dataclass
class ServerConfig:
    host: str = "0.0.0.0"
    port: int = DEFAULT_PORT
    data_dir: Path = Path("data")
    invite_minutes: float = 30
    low_priority: bool = True
    tls: bool = True
    tls_hosts: tuple = ()
    public_url: str = ""
    path: Path | None = None
    web_dir: Path | None = None   # hotfix folder for the web app (None = only the built-in files)

    @property
    def tls_dir(self) -> Path:
        return self.data_dir / "tls"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "disnuts.db"

    @property
    def clips_dir(self) -> Path:
        return self.data_dir / "clips"


def server_config_path() -> Path:
    return home() / "server.toml"


def load_server_config(create: bool = True) -> ServerConfig:
    path = server_config_path()
    if not path.exists() and create:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(DEFAULT_SERVER_TOML, encoding="utf-8")
    raw = tomllib.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    cfg = ServerConfig(path=path)
    cfg.host = str(raw.get("host", cfg.host))
    cfg.port = int(os.environ.get("DISNUTS_PORT") or raw.get("port", cfg.port))
    data = Path(str(raw.get("data_dir", "data"))).expanduser()
    cfg.data_dir = data if data.is_absolute() else (path.parent / data)
    cfg.invite_minutes = float(raw.get("invite_minutes", cfg.invite_minutes))
    cfg.low_priority = bool(raw.get("low_priority", cfg.low_priority))
    cfg.tls = bool(raw.get("tls", cfg.tls))
    hosts = raw.get("tls_hosts", [])
    cfg.tls_hosts = tuple(str(h) for h in hosts) if isinstance(hosts, list) else ()
    cfg.public_url = str(raw.get("public_url", "") or "").rstrip("/")
    web = str(raw.get("web_dir", "") or "").strip()
    web_p = Path(web).expanduser() if web else Path("web")
    cfg.web_dir = web_p if web_p.is_absolute() else (path.parent / web_p)
    return cfg


def base_url(cfg: ServerConfig) -> str:
    """The address to put in links: public_url, else this machine's LAN/VPN address."""
    if cfg.public_url:
        return cfg.public_url
    from .tls import local_names
    import ipaddress
    ips = sorted(n for n in local_names() if _is_v4(n) and not n.startswith("127."))
    host = ips[0] if ips else "localhost"
    return f"{'https' if cfg.tls else 'http'}://{host}:{cfg.port}"


def _is_v4(n: str) -> bool:
    import ipaddress
    try:
        return ipaddress.ip_address(n).version == 4
    except ValueError:
        return False


# ---- client side ---------------------------------------------------------
def client_config_path() -> Path:
    return home() / "client.json"


def load_client_config() -> dict:
    p = client_config_path()
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_client_config(data: dict):
    p = client_config_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(tmp, p)
    if os.name != "nt":
        os.chmod(p, 0o600)


def normalize_server_url(url: str) -> str:
    url = url.strip().rstrip("/")
    if "://" not in url:
        url = "http://" + url
    parts = urlsplit(url)
    if parts.port is None and parts.hostname:
        host = f"[{parts.hostname}]" if ":" in parts.hostname else parts.hostname
        parts = parts._replace(netloc=f"{host}:{DEFAULT_PORT}")
    return urlunsplit(parts)


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))
