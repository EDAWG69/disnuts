#!/usr/bin/env bash
# Remove the Disnuts service from Debian/Ubuntu.
#
#   sudo ./deploy/uninstall-debian.sh           # keeps messages/clips/users in /var/lib/disnuts
#   sudo ./deploy/uninstall-debian.sh --purge   # also deletes /var/lib/disnuts, /etc/disnuts and the disnuts user
#
# The private network interface ("disnuts") is taken down either way. Its keys stay in
# /var/lib/disnuts/wireguard and /etc/disnuts unless --purge, so a reinstall keeps every invite.
set -euo pipefail

PURGE=""
[[ "${1:-}" == "--purge" ]] && PURGE=1

if [[ $EUID -ne 0 ]]; then
    echo "Run this with sudo:  sudo $0 $*" >&2
    exit 1
fi

for unit in disnuts.service disnuts-wg-apply.path disnuts-wg-apply.service disnuts-wg.service; do
    systemctl disable --now "$unit" 2>/dev/null || true
    rm -f "/etc/systemd/system/$unit"
done
ip link del dev disnuts 2>/dev/null || true
systemctl daemon-reload
rm -f /usr/local/bin/disnuts /usr/local/bin/disnuts-admin
rm -rf /opt/disnuts

if [[ -n "$PURGE" ]]; then
    rm -rf /var/lib/disnuts /etc/disnuts
    if id disnuts >/dev/null 2>&1; then
        userdel disnuts
    fi
    echo "Disnuts removed, including all messages, clips and users."
else
    echo "Disnuts removed. Your data is still in /var/lib/disnuts (use --purge to delete it)."
fi
