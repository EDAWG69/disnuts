#!/usr/bin/env bash
# Install (or upgrade) the Disnuts server on Debian/Ubuntu as a systemd service, with its own
# private network (WireGuard, run by this machine itself: no outside service, no account).
#
#   sudo ./deploy/install-debian.sh                                  # default ports 7787 + UDP 51820
#   sudo DISNUTS_ENDPOINT=203.0.113.7 ./deploy/install-debian.sh     # also set the public address
#   sudo DISNUTS_PORT=7790 DISNUTS_WG_PORT=51821 ./deploy/install-debian.sh
#
# What it does:
#   - installs python3, python3-venv and wireguard-tools from Debian's own repos if missing
#   - copies the app to /opt/disnuts and makes a venv there (exact package versions + hashes
#     from requirements.lock)
#   - creates the `disnuts` system user; data lives in /var/lib/disnuts
#   - makes the private network once: a WireGuard key, a free 10.x.y.0/24 range and the
#     "disnuts" interface (disnuts-wg.service). Only WireGuard keys are loaded: no DNS change,
#     nothing on port 53, no routes outside that range, so it sits fine next to Pi-hole.
#   - Disnuts listens only on 127.0.0.1 and its private-network address (not the LAN), and its
#     HTTPS certificate covers that address
#   - installs disnuts.service (Restart=always, Nice=10, CPUQuota=50%, MemoryMax=512M)
#   - adds two commands: `disnuts` (client) and `disnuts-admin` (invite/users/kick)
# Re-running it upgrades the app and keeps all messages, clips, users, keys and invites.
set -euo pipefail

APP_DIR=/opt/disnuts
DATA_DIR=/var/lib/disnuts
SVC_USER=disnuts
UNIT_DIR=/etc/systemd/system
ETC_DIR=/etc/disnuts
WG_ENV=$ETC_DIR/wg.env
WG_IF=disnuts
WG_DIR=$DATA_DIR/wireguard
WG_CONF=$WG_DIR/disnuts.conf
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

echo "== Disnuts: checking Python and WireGuard tools"
need=()
command -v python3 >/dev/null && python3 -c 'import venv, ensurepip' 2>/dev/null || need+=(python3 python3-venv)
command -v wg >/dev/null || need+=(wireguard-tools)
command -v ip >/dev/null || need+=(iproute2)
if ((${#need[@]})); then
    apt-get update -qq
    DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends "${need[@]}"
fi
if ! python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)'; then
    echo "Disnuts needs Python 3.11 or newer (Debian 12+). Found: $(python3 --version)" >&2
    exit 1
fi
if ! ip link show dev "$WG_IF" >/dev/null 2>&1; then
    if ! { modprobe wireguard 2>/dev/null || true; ip link add dev disnuts-test type wireguard 2>/dev/null; }; then
        echo "This kernel has no WireGuard support (it's built into Linux 5.6+, Debian 11+)." >&2
        exit 1
    fi
    ip link del dev disnuts-test 2>/dev/null || true
fi

echo "== Disnuts: creating user and folders"
if ! id "$SVC_USER" >/dev/null 2>&1; then
    useradd --system --home-dir "$DATA_DIR" --shell /usr/sbin/nologin "$SVC_USER"
fi
install -d -m 0750 -o "$SVC_USER" -g "$SVC_USER" "$DATA_DIR"
install -d -m 0700 -o "$SVC_USER" -g "$SVC_USER" "$WG_DIR"
install -d -m 0755 "$APP_DIR" "$ETC_DIR"

echo "== Disnuts: copying app to $APP_DIR"
rm -rf "$APP_DIR/disnuts" "$APP_DIR/deploy"
cp -r "$SRC/disnuts" "$APP_DIR/disnuts"
install -d -m 0755 "$APP_DIR/deploy"
install -m 0755 "$SRC/deploy/disnuts-wg.py" "$APP_DIR/deploy/disnuts-wg.py"
cp "$SRC/run_disnuts.py" "$SRC/requirements.txt" "$APP_DIR/"
[[ -f "$SRC/requirements.lock" ]] && cp "$SRC/requirements.lock" "$APP_DIR/"
find "$APP_DIR/disnuts" -name '__pycache__' -prune -exec rm -rf {} +
chown -R root:root "$APP_DIR"

echo "== Disnuts: setting up venv"
if [[ ! -x "$APP_DIR/venv/bin/python" ]]; then
    python3 -m venv "$APP_DIR/venv"
fi
if [[ -f "$APP_DIR/requirements.lock" ]]; then
    "$APP_DIR/venv/bin/pip" install --quiet --disable-pip-version-check --require-hashes -r "$APP_DIR/requirements.lock"
else
    "$APP_DIR/venv/bin/pip" install --quiet --disable-pip-version-check -r "$APP_DIR/requirements.txt"
fi

as_disnuts() {
    (cd "$APP_DIR" && sudo -u "$SVC_USER" env DISNUTS_HOME="$DATA_DIR" "$APP_DIR/venv/bin/python" "$@")
}

# ---- the private network (made once, then kept) -----------------------------------------------
echo "== Disnuts: private network"
if [[ -f "$WG_ENV" ]]; then
    # shellcheck disable=SC1090
    source "$WG_ENV"
    WG_PORT="${WG_PORT:-51820}"
    echo "   already set up: $WG_ADDRESS, UDP port $WG_PORT"
else
    WG_PORT="${DISNUTS_WG_PORT:-}"
    if [[ -z "$WG_PORT" ]]; then
        # 51820 is WireGuard's usual port; skip it if something here (e.g. PiVPN) already uses it
        for p in $(seq 51820 51840); do
            if ! ss -Hlun "sport = :$p" 2>/dev/null | grep -q .; then WG_PORT=$p; break; fi
        done
    fi
    # a 10.x.y.0/24 range nothing on this machine routes yet
    WG_ADDRESS=""
    for _ in $(seq 1 50); do
        a=$((RANDOM % 200 + 20)); b=$((RANDOM % 254 + 1))
        if ! ip -4 route show | grep -q "^10\.$a\.$b\."; then WG_ADDRESS="10.$a.$b.1/24"; break; fi
    done
    [[ -n "$WG_ADDRESS" && -n "$WG_PORT" ]] || { echo "Couldn't find a free network range or port." >&2; exit 1; }
    umask 022
    cat > "$WG_ENV" <<EOF
# Disnuts private network (read by /opt/disnuts/deploy/disnuts-wg.py, root only).
# Made by install-debian.sh. Changing the address breaks every invite already sent.
WG_IF=$WG_IF
WG_ADDRESS=$WG_ADDRESS
WG_PORT=$WG_PORT
WG_MTU=1420
WG_CONF=$WG_CONF
WG_OWNER=$SVC_USER
EOF
    chmod 0644 "$WG_ENV"
    echo "   made $WG_ADDRESS, UDP port $WG_PORT"
fi
WG_IP="${WG_ADDRESS%/*}"
if [[ ! -f "$WG_CONF" ]]; then
    key="$(wg genkey)"
    sudo -u "$SVC_USER" sh -c "umask 077; cat > '$WG_CONF'" <<EOF
# Disnuts private network: this machine's key and the people on it. Disnuts adds and
# removes [Peer] blocks itself (disnuts-admin invite / remove-device / add-slots).
[Interface]
PrivateKey = $key
Address = $WG_ADDRESS
ListenPort = $WG_PORT
EOF
    unset key
fi
chown "$SVC_USER:$SVC_USER" "$WG_CONF"
chmod 0600 "$WG_CONF"

echo "== Disnuts: settings"
if [[ ! -f "$DATA_DIR/server.toml" ]]; then
    as_disnuts -c 'from disnuts.config import load_server_config; load_server_config()'
    sed -i "s/^port = .*/port = $PORT/" "$DATA_DIR/server.toml"
    # systemd's Nice=10 already lowers priority
    sed -i "s/^low_priority = .*/low_priority = false/" "$DATA_DIR/server.toml"
fi
PORT="$(sed -n 's/^port *= *\([0-9]*\).*/\1/p' "$DATA_DIR/server.toml")"
# Listen on loopback + the private-network address only, and put that address in the certificate.
sed -i 's/^host = .*/host = "auto"/' "$DATA_DIR/server.toml"
grep -q '^tls = false' "$DATA_DIR/server.toml" && sed -i 's/^tls = false/tls = true/' "$DATA_DIR/server.toml"
as_disnuts - "$WG_IP" "$PORT" <<'EOF'
import re, sys
from disnuts.config import server_config_path
ip, port = sys.argv[1], sys.argv[2]
p = server_config_path()
t = p.read_text(encoding="utf-8")
m = re.search(r"^tls_hosts\s*=\s*\[(.*?)\]", t, re.M)
hosts = re.findall(r'"([^"]+)"', m.group(1)) if m else []
if ip not in hosts:
    hosts.append(ip)
line = "tls_hosts = [" + ", ".join(f'"{h}"' for h in hosts) + "]"
t = re.sub(r"^tls_hosts\s*=.*$", line, t, flags=re.M) if m else t + "\n" + line + "\n"
url = f'public_url = "https://{ip}:{port}"'
t = re.sub(r"^public_url\s*=.*$", url, t, flags=re.M) if re.search(r"^public_url\s*=", t, re.M) else t + url + "\n"
p.write_text(t, encoding="utf-8")
EOF
# What invites carry: the interface name and the address inside the network (and the public
# address, when given). `disnuts-admin devices --endpoint ...` changes the public address later.
ep_args=()
if [[ -n "${DISNUTS_ENDPOINT:-}" ]]; then
    ep="$DISNUTS_ENDPOINT"; [[ "$ep" == *:* ]] || ep="$ep:$WG_PORT"
    ep_args=(--endpoint "$ep")
fi
as_disnuts "$APP_DIR/run_disnuts.py" devices --interface "$WG_IF" --server-url "https://$WG_IP:$PORT" "${ep_args[@]}" >/dev/null

echo "== Disnuts: installing commands"
cat > /usr/local/bin/disnuts <<EOF
#!/bin/sh
# Disnuts client (chat, send, get ...). Settings live in ~/.local/share/disnuts.
exec "$APP_DIR/venv/bin/python" "$APP_DIR/run_disnuts.py" "\$@"
EOF
cat > /usr/local/bin/disnuts-admin <<EOF
#!/bin/sh
# Host commands for the Disnuts service: invite, users, kick, devices, add-slots.
cd "$APP_DIR" || exit 1
exec sudo -u "$SVC_USER" env DISNUTS_HOME="$DATA_DIR" "$APP_DIR/venv/bin/python" "$APP_DIR/run_disnuts.py" "\$@"
EOF
chmod 0755 /usr/local/bin/disnuts /usr/local/bin/disnuts-admin

echo "== Disnuts: installing systemd services"
cat > "$UNIT_DIR/disnuts-wg.service" <<EOF
[Unit]
Description=Disnuts private network (WireGuard interface "$WG_IF")
After=systemd-modules-load.service
Before=disnuts.service

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/bin/python3 -I $APP_DIR/deploy/disnuts-wg.py up
ExecReload=/usr/bin/python3 -I $APP_DIR/deploy/disnuts-wg.py sync
ExecStop=/usr/bin/python3 -I $APP_DIR/deploy/disnuts-wg.py down

[Install]
WantedBy=multi-user.target
EOF
cat > "$UNIT_DIR/disnuts-wg-apply.service" <<EOF
[Unit]
Description=Apply Disnuts network changes (people added or removed)
After=disnuts-wg.service
Requisite=disnuts-wg.service

[Service]
Type=oneshot
ExecStart=/usr/bin/python3 -I $APP_DIR/deploy/disnuts-wg.py sync
EOF
cat > "$UNIT_DIR/disnuts-wg-apply.path" <<EOF
[Unit]
Description=Watch the Disnuts network settings for changes

[Path]
PathChanged=$WG_CONF
Unit=disnuts-wg-apply.service

[Install]
WantedBy=multi-user.target
EOF
cat > "$UNIT_DIR/disnuts.service" <<EOF
[Unit]
Description=Disnuts chat server
After=network-online.target disnuts-wg.service
Wants=network-online.target disnuts-wg.service

[Service]
User=$SVC_USER
Group=$SVC_USER
Environment=DISNUTS_HOME=$DATA_DIR
Environment=PYTHONUNBUFFERED=1
WorkingDirectory=$APP_DIR
ExecStart=$APP_DIR/venv/bin/python $APP_DIR/run_disnuts.py serve
Restart=always
RestartSec=3
# Stay out of the way of the streaming server and Pi-hole
Nice=10
CPUQuota=50%
MemoryMax=512M
IOSchedulingClass=best-effort
IOSchedulingPriority=7
# Hardening: an ordinary user that can only write its own data folder
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
PrivateDevices=yes
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectControlGroups=yes
RestrictSUIDSGID=yes
RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX AF_NETLINK
ReadWritePaths=$DATA_DIR

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable --quiet disnuts-wg.service disnuts-wg-apply.path disnuts.service
systemctl restart disnuts-wg.service
systemctl restart disnuts-wg-apply.path
systemctl restart disnuts.service

# If this machine runs ufw, let the private network's UDP port in (nothing else is opened).
if command -v ufw >/dev/null && ufw status 2>/dev/null | grep -q "Status: active"; then
    ufw allow "$WG_PORT/udp" comment "Disnuts private network" >/dev/null
    echo "   ufw: allowed UDP $WG_PORT"
fi

echo "== Disnuts: waiting for the server"
ok=""
for _ in $(seq 1 20); do
    if "$APP_DIR/venv/bin/python" -c "import ssl,urllib.request; urllib.request.urlopen('https://127.0.0.1:$PORT/api/health', timeout=2, context=ssl._create_unverified_context())" 2>/dev/null; then
        ok=1; break
    fi
    sleep 1
done
if [[ -z "$ok" ]]; then
    echo "The service did not come up. Look at: journalctl -u disnuts -n 50" >&2
    exit 1
fi

echo
echo "Disnuts is running on port $PORT (data in $DATA_DIR)."
echo "Private network: this box is $WG_IP; friends connect to UDP port $WG_PORT."
if [[ -z "${DISNUTS_ENDPOINT:-}" ]] && ! grep -q '"endpoint"' "$WG_DIR/devices.json" 2>/dev/null; then
    echo "Before inviting anyone, set this box's public address (your home internet address):"
    echo "    sudo disnuts-admin devices --endpoint YOUR.PUBLIC.IP:$WG_PORT"
fi
echo
echo "Manage it with: systemctl status|restart|stop disnuts   logs: journalctl -u disnuts -f"
echo "Invite someone: sudo disnuts-admin invite NAME     users: sudo disnuts-admin users"
echo "Remove someone: sudo disnuts-admin remove-device NAME && sudo disnuts-admin kick NAME"
