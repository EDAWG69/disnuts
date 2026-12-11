#!/usr/bin/env bash
# Disnuts guided setup for a Debian/Ubuntu box (the box that will host it).
#
#   cd disnuts-server && sudo bash setup.sh
#
# Walks through: Tailscale -> Disnuts server -> invite codes for you and a friend.
# Safe to run again: it skips what's already done and keeps all data.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

bold() { printf '\n\033[1m%s\033[0m\n' "$*"; }
pause() { read -r -p "Press Enter to continue (Ctrl+C to stop)... " _ </dev/tty; }

if [[ $EUID -ne 0 ]]; then
    echo "Run it with sudo:   sudo bash setup.sh"
    exit 1
fi

clear || true
cat <<'EOF'
==============================================
  DISNUTS SETUP
==============================================
This sets up the Disnuts chat server on this machine:
  1. Tailscale (the private network between you and your friends)
  2. The Disnuts server (runs in the background, starts on boot,
     capped at half a CPU and 512 MB so it stays out of the way)
  3. Invite codes for you and a friend

Nothing here is opened to the internet, and no chats are logged
anywhere. Messages and clips stay on this box.
EOF
pause

# ---- 1. Tailscale -------------------------------------------------------
bold "STEP 1 of 3: Tailscale"
if ! command -v tailscale >/dev/null; then
    echo "Tailscale isn't installed. Installing it now (official installer from tailscale.com)..."
    if ! command -v curl >/dev/null; then apt-get update -qq && apt-get install -y -qq curl; fi
    curl -fsSL https://tailscale.com/install.sh | sh
else
    echo "Tailscale is already installed."
fi

if ! tailscale ip -4 >/dev/null 2>&1; then
    cat <<'EOF'

Now sign this machine in to Tailscale.
A link will appear below. Open it on your phone or PC and log in
(make a free account if you don't have one). Setup continues on its own
after you log in.
EOF
    tailscale up --hostname=disnuts
fi
TS_IP="$(tailscale ip -4 | head -n1)"
echo "Tailscale is connected. This machine's private address: $TS_IP"

# ---- 2. Disnuts server ----------------------------------------------------
bold "STEP 2 of 3: installing the Disnuts server"
bash "$HERE/deploy/install-debian.sh" >/tmp/disnuts-install.log 2>&1 || {
    echo "The install hit a problem. The last lines of the log:"
    tail -n 25 /tmp/disnuts-install.log
    echo "Keep the full log for troubleshooting: /tmp/disnuts-install.log"
    exit 1
}
PORT="$(sed -n 's/^port *= *\([0-9]*\).*/\1/p' /var/lib/disnuts/server.toml)"
echo "Disnuts is running and will start on its own when this machine boots."

# ---- 3. Invites -----------------------------------------------------------
bold "STEP 3 of 3: invite codes (each works once and lasts 24 hours)"
echo
echo "---------- FOR YOU ----------"
disnuts-admin invite --minutes 1440
echo
echo "---------- FOR YOUR FRIEND ----------"
disnuts-admin invite --minutes 1440

ADDR="$TS_IP"; [[ "$PORT" != "7787" ]] && ADDR="$TS_IP:$PORT"
cat <<EOF

==============================================
  DONE. Last steps:
==============================================
A) Let your friend reach this box: open https://login.tailscale.com/admin/machines
   and click the "..." next to "disnuts", choose "Share...", and share it
   with your friend's email. They only see this one machine, nothing else of yours.

B) Send your friend their invite line from above. The server address is:  $ADDR

C) On your Windows PC: install Tailscale (same login as here), double-click
   disnuts.exe, pick "2) Join a server", and enter the address, your
   code and your name.

Need more invites later?   sudo disnuts-admin invite --minutes 1440
Server status / logs:      systemctl status disnuts   |   journalctl -u disnuts -n 50
EOF
