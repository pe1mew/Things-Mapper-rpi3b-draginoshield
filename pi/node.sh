#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-only
# Additional permission: see license.md (GPLv3 section 7)
# Node programs: lostik (RN2483 on USB) and dragino (the LoRa/GPS HAT). They can run side by side.
#   sudo ./node.sh install lostik|dragino [user]
#   sudo ./node.sh remove lostik|dragino
#   ./node.sh status lostik|dragino
# The user (default: who runs sudo) may connect to the node.
set -euo pipefail
cd "$(dirname "$0")"

usage() { echo "usage: $0 install|remove|status lostik|dragino [user]" >&2; exit 2; }
case "${2:-}" in
lostik)  NAME=things-mapper-node         FILE=node/things_mapper_lostik.py           MODE=644 ;;
dragino) NAME=things-mapper-node-dragino FILE=node/dragino/things-mapper-dragino     MODE=755 ;;
*) usage ;;
esac

[ "$1" = status ] || [ "$(id -u)" = 0 ] || { echo "run with sudo" >&2; exit 1; }

case "$1" in
install)
  if [ "$2" = lostik ]; then
    python3 -c 'import serial' || { echo "python3-serial is missing: apt install python3-serial" >&2; exit 1; }
  elif [ ! -x "$FILE" ]; then
    echo "Build it first, without sudo: make -C node/dragino" >&2; exit 1
  elif [ ! -e /dev/spidev0.0 ]; then
    echo "SPI is off: raspi-config nonint do_spi 0" >&2; exit 1
  fi
  user=${3:-${SUDO_USER:-}}
  getent group things-mapper > /dev/null || groupadd --system things-mapper
  if [ -n "$user" ] && ! id -nG "$user" | grep -qw things-mapper; then
    usermod -aG things-mapper "$user"
    echo "$user is now in the group things-mapper: log in again before connecting to the node."
  fi
  install -Dm$MODE -t "/usr/local/lib/$NAME" "$FILE"
  install -Dm644 "node/$NAME.service" "/etc/systemd/system/$NAME.service"
  systemctl daemon-reload
  systemctl enable "$NAME"
  systemctl restart "$NAME"
  sync
  echo "Installed and started."
  ;;
remove)
  systemctl disable --now "$NAME" || true
  if [ "$2" = lostik ]; then
    rm -f /etc/systemd/system/things-mapper-node.service /usr/local/lib/things-mapper-node/things_mapper_lostik.py
  else
    rm -f /etc/systemd/system/things-mapper-node-dragino.service /usr/local/lib/things-mapper-node-dragino/things-mapper-dragino
  fi
  systemctl daemon-reload
  sync
  echo "Removed. The group things-mapper and what is in /var/lib/private/$NAME stay; so do keys in the LoStik."
  ;;
status)
  systemctl --no-pager --lines=8 status "$NAME"
  ;;
*) usage ;;
esac
