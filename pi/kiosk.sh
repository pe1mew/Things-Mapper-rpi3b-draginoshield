#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-only
# Additional permission: see license.md (GPLv3 section 7)
# Kiosk session for the Things Mapper Pi. The normal desktop stays installed.
#   sudo ./kiosk.sh install [demo-binary]   copy the session files (does not enable it)
#   sudo ./kiosk.sh on | off                choose kiosk or desktop from the next boot
set -euo pipefail
cd "$(dirname "$0")"
CONF=/etc/lightdm/lightdm.conf
[ "$(id -u)" = 0 ] || { echo "run with sudo" >&2; exit 1; }

choose() {
  grep -q '^autologin-session=' "$CONF" || { echo "no autologin-session in $CONF" >&2; exit 1; }
  sed -i "s/^autologin-session=.*/autologin-session=$1/" "$CONF"
  sync
  echo "Next boot: $1"
}

case "${1:-}" in
install)
  install -Dm755 -t /usr/local/bin kiosk/things-mapper-session kiosk/things-mapper-run
  install -Dm644 -t /etc/things-mapper/labwc kiosk/rc.xml kiosk/environment
  install -Dm644 -t /usr/share/wayland-sessions kiosk/things-mapper.desktop
  if [ -n "${2:-}" ]; then install -Dm755 "$2" /opt/things-mapper/demo; fi
  echo "Installed."
  ;;
on)
  [ -x /opt/things-mapper/app ] || [ -x /opt/things-mapper/demo ] || { echo "no app or demo in /opt/things-mapper" >&2; exit 1; }
  [ -e /usr/share/wayland-sessions/things-mapper.desktop ] || { echo "run install first" >&2; exit 1; }
  choose things-mapper
  ;;
off) choose rpd-labwc ;;
*) echo "usage: $0 install [demo-binary] | on | off" >&2; exit 2 ;;
esac
