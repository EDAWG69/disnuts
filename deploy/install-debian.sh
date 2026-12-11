#!/usr/bin/env bash
# Install (or upgrade) the Disnuts server on Debian/Ubuntu as a systemd service.
#
#   sudo ./deploy/install-debian.sh            # default port 7787
#   sudo DISNUTS_PORT=7790 ./deploy/install-debian.sh
#
# What it does:
#   - installs python3 + python3-venv from Debian's own repos if missing
#   - copies the app to /opt/disnuts and makes a venv there
#   - creates the `disnuts` system user; data lives in /var/lib/disnuts
#   - installs disnuts.service (Restart=always, Nice=10, CPUQuota=50%, MemoryMax=512M)
#   - adds two commands: `disnuts` (client) and `disnuts-admin` (invite/users/kick)
#   - prints the Tailscale address and a first invite code
# Re-running it upgrades the app and keeps all messages, clips and users.
set -euo pipefail

APP_DIR=/opt/disnuts
DATA_DIR=/var/lib/disnuts
SVC_USER=disnuts
UNIT=/etc/systemd/system/disnuts.service
PORT="${DISNUTS_PORT:-7787}"
SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

if [[ $EUID -ne 0 ]]; then
    echo "Run this with sudo:  sudo $0" >&2
    exit 1
fi
if [[ ! -f "$SRC/disnuts/server.py" ]]; then
    echo "Can't find the Disnuts source next to this script (expected $SRC/disnuts)." >&2
    exit 1
fi

echo "== Disnuts: checking Python"
if ! command -v python3 >/dev/null || ! python3 -c 'import venv, ensurepip' 2>/dev/null; then
    apt-get update -qq
    apt-get install -y -qq python3 python3-venv
fi
if ! python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)'; then
    echo "Disnuts needs Python 3.11 or newer (Debian 12+). Found: $(python3 --version)" >&2
    exit 1
fi

echo "== Disnuts: creating user and folders"
if ! id "$SVC_USER" >/dev/null 2>&1; then
    useradd --system --home-dir "$DATA_DIR" --shell /usr/sbin/nologin "$SVC_USER"
fi
install -d -m 0750 -o "$SVC_USER" -g "$SVC_USER" "$DATA_DIR"
install -d -m 0755 "$APP_DIR"

echo "== Disnuts: copying app to $APP_DIR"
rm -rf "$APP_DIR/disnuts"
cp -r "$SRC/disnuts" "$APP_DIR/disnuts"
cp "$SRC/run_disnuts.py" "$SRC/requirements.txt" "$APP_DIR/"
find "$APP_DIR/disnuts" -name '__pycache__' -prune -exec rm -rf {} +

echo "== Disnuts: setting up venv"
if [[ ! -x "$APP_DIR/venv/bin/python" ]]; then
    python3 -m venv "$APP_DIR/venv"
fi
"$APP_DIR/venv/bin/pip" install --quiet --disable-pip-version-check -r "$APP_DIR/requirements.txt"

if [[ ! -f "$DATA_DIR/server.toml" ]]; then
    (cd "$APP_DIR" && sudo -u "$SVC_USER" env DISNUTS_HOME="$DATA_DIR" "$APP_DIR/venv/bin/python" -c \
        'from disnuts.config import load_server_config; load_server_config()')
    sed -i "s/^port = .*/port = $PORT/" "$DATA_DIR/server.toml"
    # systemd's Nice=10 already lowers priority
    sed -i "s/^low_priority = .*/low_priority = false/" "$DATA_DIR/server.toml"
fi
PORT="$(sed -n 's/^port *= *\([0-9]*\).*/\1/p' "$DATA_DIR/server.toml")"

echo "== Disnuts: installing commands"
cat > /usr/local/bin/disnuts <<EOF
#!/bin/sh
# Disnuts client (chat, send, get ...). Settings live in ~/.local/share/disnuts.
exec "$APP_DIR/venv/bin/python" "$APP_DIR/run_disnuts.py" "\$@"
EOF
cat > /usr/local/bin/disnuts-admin <<EOF
#!/bin/sh
# Host commands for the Disnuts service: invite, users, kick.
cd "$APP_DIR" || exit 1
exec sudo -u "$SVC_USER" env DISNUTS_HOME="$DATA_DIR" "$APP_DIR/venv/bin/python" "$APP_DIR/run_disnuts.py" "\$@"
EOF
chmod 0755 /usr/local/bin/disnuts /usr/local/bin/disnuts-admin

echo "== Disnuts: installing systemd service"
cat > "$UNIT" <<EOF
[Unit]
Description=Disnuts chat server
After=network-online.target tailscaled.service
Wants=network-online.target

[Service]
User=$SVC_USER
Group=$SVC_USER
Environment=DISNUTS_HOME=$DATA_DIR
Environment=PYTHONUNBUFFERED=1
WorkingDirectory=$APP_DIR
ExecStart=$APP_DIR/venv/bin/python $APP_DIR/run_disnuts.py serve
Restart=always
RestartSec=3
# Stay out of the way of the streaming server
Nice=10
CPUQuota=50%
MemoryMax=512M
IOSchedulingClass=best-effort
IOSchedulingPriority=7
# Hardening
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
ReadWritePaths=$DATA_DIR

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable --quiet disnuts.service
systemctl restart disnuts.service

echo "== Disnuts: waiting for the server"
ok=""
for _ in $(seq 1 20); do
    if "$APP_DIR/venv/bin/python" -c "import urllib.request,sys; urllib.request.urlopen('http://127.0.0.1:$PORT/api/health', timeout=2)" 2>/dev/null; then
        ok=1; break
    fi
    sleep 1
done
if [[ -z "$ok" ]]; then
    echo "The service did not come up. Look at: journalctl -u disnuts -n 50" >&2
    exit 1
fi

TS_IP=""
if command -v tailscale >/dev/null; then
    TS_IP="$(tailscale ip -4 2>/dev/null | head -n1 || true)"
fi
echo
echo "Disnuts is running on port $PORT (data in $DATA_DIR)."
if [[ -n "$TS_IP" ]]; then
    echo "Tailscale address: http://$TS_IP:$PORT"
else
    echo "Tailscale isn't set up yet. Run:  curl -fsSL https://tailscale.com/install.sh | sh && sudo tailscale up"
fi
echo
echo "First invite:"
disnuts-admin invite
echo
echo "Manage it with: systemctl status|restart|stop disnuts   logs: journalctl -u disnuts -f"
echo "More invites:   disnuts-admin invite     users: disnuts-admin users     remove: disnuts-admin kick <name>"
