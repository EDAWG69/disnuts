#!/usr/bin/env bash
# Disnuts guided setup for a Debian/Ubuntu box (the box that will host it).
#
#   cd disnuts-server && sudo bash setup.sh
#
# Walks through: the Disnuts server with its own private network -> this box's public
# address -> invites for you and a friend. No outside service or account is involved.
# Safe to run again: it skips what's already done and keeps all data, keys and invites.
#
# No questions (e.g. over SSH scripts):
#   sudo DISNUTS_ENDPOINT=203.0.113.7 DISNUTS_NAMES="ethan cody" bash setup.sh
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

bold() { printf '\n\033[1m%s\033[0m\n' "$*"; }
ask() {   # ask VAR "question" [default]
    local reply=""
    if [[ -t 0 || -e /dev/tty ]]; then read -r -p "$2${3:+ [$3]}: " reply </dev/tty || true; fi
    printf -v "$1" '%s' "${reply:-${3:-}}"
}
pause() { [[ -n "${DISNUTS_NAMES:-}" ]] || read -r -p "Press Enter to continue (Ctrl+C to stop)... " _ </dev/tty; }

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
  1. The Disnuts server and its own private network (WireGuard, run by this
     box itself: no outside service, no account). It runs in the background,
     starts on boot, and is capped at half a CPU and 512 MB so it stays out
     of the way. It doesn't touch DNS or port 53, so Pi-hole keeps working.
  2. This box's public address, so friends' apps can find it
  3. Invites for you and a friend

No chats are logged anywhere. Messages and clips stay on this box.
EOF
pause

# ---- 1. Server + private network ---------------------------------------------
bold "STEP 1 of 3: installing the Disnuts server and its private network"
if ! bash "$HERE/deploy/install-debian.sh" >/tmp/disnuts-install.log 2>&1; then
    echo "The install hit a problem. The last lines of the log:"
    tail -n 25 /tmp/disnuts-install.log
    echo "Keep the full log for troubleshooting: /tmp/disnuts-install.log"
    exit 1
fi
# shellcheck disable=SC1091
source /etc/disnuts/wg.env
WG_IP="${WG_ADDRESS%/*}"
PORT="$(sed -n 's/^port *= *\([0-9]*\).*/\1/p' /var/lib/disnuts/server.toml)"
echo "Disnuts is running and will start on its own when this machine boots."
echo "Private network address of this box: $WG_IP (UDP port $WG_PORT)"

# ---- 2. Public address ---------------------------------------------------------
bold "STEP 2 of 3: this box's public address"
current="$(sed -n 's/.*"endpoint": *"\([^"]*\)".*/\1/p' /var/lib/disnuts/wireguard/devices.json 2>/dev/null | head -n1)"
EP="${DISNUTS_ENDPOINT:-}"
if [[ -z "$EP" ]]; then
    cat <<EOF
Friends' apps connect to your home internet address. To find it, look in your
router's status page, or search "what is my IP" on a phone that's on this
home Wi-Fi (not mobile data). A name that always points at your home works too.
EOF
    ask EP "Public address" "${current%:*}"
fi
if [[ -z "$EP" ]]; then
    echo "No address given. Set it later with:  sudo disnuts-admin devices --endpoint ADDRESS:$WG_PORT"
else
    [[ "$EP" == *:* ]] || EP="$EP:$WG_PORT"
    disnuts-admin devices --endpoint "$EP" >/dev/null
    echo "Saved: friends connect to $EP"
fi

# ---- 3. Invites -----------------------------------------------------------------
bold "STEP 3 of 3: invites (each is for one person; send it privately)"
names="${DISNUTS_NAMES:-}"
if [[ -z "$names" ]]; then
    ask n1 "Your name in Disnuts (letters, digits, _ . -)" ""
    ask n2 "Your friend's name" ""
    names="$n1 $n2"
fi
# Spare invite slots, so people already on Disnuts can invite friends from the app later.
c="$(disnuts-admin slots 2>/dev/null | sed -n 's/^invite slots: \([0-9]*\) free.*/\1/p')"
if [[ -n "$EP" && "${c:-0}" -lt 4 ]]; then
    disnuts-admin add-slots 6 >/dev/null && echo "(Added 6 spare invite slots for in-app invite links.)"
fi
if [[ -z "$EP" ]]; then
    echo "Skipped: invites need the public address from step 2."
else
    for name in $names; do
        echo
        echo "---------- FOR $name ----------"
        disnuts-admin invite "$name" --no-clipboard | grep -E '^(One-click link|DN1-)' || {
            echo "Couldn't make an invite for $name (names: letters, digits, _ . -)."; }
    done
fi

cat <<EOF

==============================================
  DONE. Last steps:
==============================================
A) On your router, forward one port to this box: UDP $WG_PORT. Nothing else.
   (Never forward TCP $PORT: Disnuts only answers inside its private network.)

B) Send each person their own link from above, privately (a text to that one
   person). It holds their key, so treat it like a password.

C) On each Windows PC: open the link, click "Get Disnuts", run DisnutsSetup.exe,
   and Disnuts opens by itself. If it asks, paste the invite. Click Yes if
   Windows asks, then pick a password. The first person to sign up is the host.

More invites later:  sudo disnuts-admin invite NAME
Remove someone:      sudo disnuts-admin remove-device NAME && sudo disnuts-admin kick NAME
Status / logs:       systemctl status disnuts   |   journalctl -u disnuts -n 50
EOF
