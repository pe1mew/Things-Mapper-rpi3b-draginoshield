#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-only
# Additional permission: see license.md (GPLv3 section 7)
# PiUPS+ service for the Things Mapper Pi.
#   sudo ./ups.sh install | remove
#   ./ups.sh status
set -euo pipefail
cd "$(dirname "$0")"
CONFIG=/boot/firmware/config.txt
MARK='# things-mapper: I2C for the PiUPS+'
LIB=/usr/local/lib/things-mapper
HOOK=/usr/lib/systemd/system-shutdown/things-mapper-ups
UNIT=/etc/systemd/system/things-mapper-ups.service

[ "${1:-}" = status ] || [ "$(id -u)" = 0 ] || { echo "run with sudo" >&2; exit 1; }

case "${1:-}" in
install)
  install -Dm755 -t "$LIB" ups/things_mapper_ups.py
  install -Dm644 ups/things-mapper-ups.service "$UNIT"
  install -Dm755 ups/things-mapper-ups.shutdown "$HOOK"
  [ -e /etc/things-mapper/ups.conf ] || install -Dm644 ups/ups.conf /etc/things-mapper/ups.conf
  echo i2c-dev > /etc/modules-load.d/things-mapper-ups.conf
  grep -qF "$MARK" "$CONFIG" || printf '\n[all]\n%s\ndtparam=i2c_arm=on\n' "$MARK" >> "$CONFIG"
  # Also switch I2C on now, so that no reboot is needed
  [ -e /dev/i2c-1 ] || dtparam i2c_arm=on
  modprobe i2c-dev
  systemctl daemon-reload
  systemctl enable things-mapper-ups
  systemctl restart things-mapper-ups
  sync
  echo "Installed and started."
  ;;
remove)
  systemctl disable --now things-mapper-ups || true
  rm -f "$UNIT" "$HOOK" "$LIB/things_mapper_ups.py" /etc/modules-load.d/things-mapper-ups.conf
  sed -i "/^$(printf '%s' "$MARK" | sed 's/[/.*]/\\&/g')\$/,+1d" "$CONFIG"
  systemctl daemon-reload
  sync
  echo "Removed. Settings stay in /etc/things-mapper/ups.conf. I2C is off after a reboot."
  ;;
status)
  systemctl --no-pager --lines=5 status things-mapper-ups || true
  cat /run/things-mapper/ups.json
  ;;
*) echo "usage: $0 install|remove|status" >&2; exit 2 ;;
esac
