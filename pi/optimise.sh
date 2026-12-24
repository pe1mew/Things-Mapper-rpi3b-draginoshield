#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-only
# Additional permission: see license.md (GPLv3 section 7)
# Stage 1 minimisation for the Things Mapper Pi (3B, DSI touch, Dragino LoRa/GPS HAT).
# Keeps Ethernet, Wi-Fi and Bluetooth LE. Removes no packages or files.
# Takes effect after a reboot.
#   sudo ./optimise.sh apply | rollback | status
set -euo pipefail

STATE=/var/lib/things-mapper-optimise
CONFIG=/boot/firmware/config.txt
CMDLINE=/boot/firmware/cmdline.txt
MARK='# things-mapper: GPS on the PL011 UART (ttyAMA0), Bluetooth on the mini UART'
CONSOLE='console=serial0,115200'

UNITS=(
  cups.service cups.socket cups.path cups-browsed.service    # no printers
  ModemManager.service                                       # no modem; also probes serial ports
  rpcbind.service rpcbind.socket nfs-blkmap.service nfs-client.target  # no NFS mounts
  NetworkManager-wait-online.service                         # do not hold boot for Wi-Fi
  rpi-eeprom-update.service                                  # Pi 4 and later only
  e2scrub_reap.service e2scrub_all.timer                     # LVM only
  apt-daily.timer apt-daily-upgrade.timer man-db.timer       # background CPU and SD-card load
)

[ "${1:-}" = status ] || [ "$(id -u)" = 0 ] || { echo "run with sudo" >&2; exit 1; }

case "${1:-}" in
apply)
  mkdir -p "$STATE"
  [ -e "$STATE/config.txt" ]  || cp "$CONFIG"  "$STATE/config.txt"
  [ -e "$STATE/cmdline.txt" ] || cp "$CMDLINE" "$STATE/cmdline.txt"
  # Remember only what was enabled, so rollback restores exactly that.
  if [ ! -e "$STATE/units" ]; then
    for u in "${UNITS[@]}"; do
      if [ "$(systemctl is-enabled "$u" 2>/dev/null)" = enabled ]; then echo "$u"; fi
    done > "$STATE/units.tmp"
    mv "$STATE/units.tmp" "$STATE/units"
  fi
  mapfile -t on < "$STATE/units"
  if [ "${#on[@]}" -gt 0 ]; then systemctl disable "${on[@]}"; fi
  touch /etc/cloud/cloud-init.disabled
  grep -qF "$MARK" "$CONFIG" || printf '\n[all]\n%s\ndtoverlay=miniuart-bt\n' "$MARK" >> "$CONFIG"
  sed -i "s/$CONSOLE *//" "$CMDLINE"
  sync
  echo "Applied. Reboot to activate."
  ;;
rollback)
  [ -e "$STATE/units" ] || { echo "nothing to roll back" >&2; exit 1; }
  mapfile -t on < "$STATE/units"
  if [ "${#on[@]}" -gt 0 ]; then systemctl enable "${on[@]}"; fi
  rm -f /etc/cloud/cloud-init.disabled
  # Undo only our own edits, keeping any later changes to these files.
  sed -i "/^$(printf '%s' "$MARK" | sed 's/[/.*]/\\&/g')\$/,+1d" "$CONFIG"
  grep -qF "$CONSOLE" "$CMDLINE" || sed -i "1s/^/$CONSOLE /" "$CMDLINE"
  rm -f "$STATE/units"
  sync
  echo "Rolled back. Reboot to activate."
  ;;
status)
  for u in "${UNITS[@]}"; do
    printf '%-38s %-10s %s\n' "$u" "$(systemctl is-enabled "$u" 2>/dev/null || true)" "$(systemctl is-active "$u" 2>/dev/null || true)"
  done
  ;;
*) echo "usage: $0 apply|rollback|status" >&2; exit 2 ;;
esac
