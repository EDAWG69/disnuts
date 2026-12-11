#!/usr/bin/env bash
# Remove the Disnuts service from Debian/Ubuntu.
#
#   sudo ./deploy/uninstall-debian.sh           # keeps messages/clips/users in /var/lib/disnuts
#   sudo ./deploy/uninstall-debian.sh --purge   # also deletes /var/lib/disnuts and the disnuts user
set -euo pipefail

PURGE=""
[[ "${1:-}" == "--purge" ]] && PURGE=1

if [[ $EUID -ne 0 ]]; then
    echo "Run this with sudo:  sudo $0 $*" >&2
    exit 1
fi

if systemctl list-unit-files disnuts.service >/dev/null 2>&1; then
    systemctl disable --now disnuts.service 2>/dev/null || true
fi
rm -f /etc/systemd/system/disnuts.service
systemctl daemon-reload
rm -f /usr/local/bin/disnuts /usr/local/bin/disnuts-admin
rm -rf /opt/disnuts

if [[ -n "$PURGE" ]]; then
    rm -rf /var/lib/disnuts
    if id disnuts >/dev/null 2>&1; then
        userdel disnuts
    fi
    echo "Disnuts removed, including all messages, clips and users."
else
    echo "Disnuts removed. Your data is still in /var/lib/disnuts (use --purge to delete it)."
fi
