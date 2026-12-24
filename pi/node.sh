#!/bin/bash
# Node program for a LoStik (RN2483) on USB.
#   sudo ./node.sh install [user] | remove
#   ./node.sh status
# The user (default: who runs sudo) may connect to the node.
set -euo pipefail
cd "$(dirname "$0")"
LIB=/usr/local/lib/things-mapper-node
UNIT=/etc/systemd/system/things-mapper-node.service

[ "${1:-}" = status ] || [ "$(id -u)" = 0 ] || { echo "run with sudo" >&2; exit 1; }

case "${1:-}" in
install)
  python3 -c 'import serial' || { echo "python3-serial is missing: apt install python3-serial" >&2; exit 1; }
  user=${2:-${SUDO_USER:-}}
  getent group things-mapper > /dev/null || groupadd --system things-mapper
  if [ -n "$user" ] && ! id -nG "$user" | grep -qw things-mapper; then
    usermod -aG things-mapper "$user"
    echo "$user is now in the group things-mapper: log in again before connecting to the node."
  fi
  install -Dm644 -t "$LIB" node/things_mapper_lostik.py
  install -Dm644 node/things-mapper-node.service "$UNIT"
  systemctl daemon-reload
  systemctl enable things-mapper-node
  systemctl restart things-mapper-node
  sync
  echo "Installed and started."
  ;;
remove)
  systemctl disable --now things-mapper-node || true
  rm -f "$UNIT" "$LIB/things_mapper_lostik.py"
  rmdir "$LIB" 2>/dev/null || true
  systemctl daemon-reload
  sync
  echo "Removed. The group things-mapper, the settings in /var/lib/private/things-mapper-node and the keys in the LoStik stay."
  ;;
status)
  systemctl --no-pager --lines=8 status things-mapper-node
  ;;
*) echo "usage: $0 install [user]|remove|status" >&2; exit 2 ;;
esac
