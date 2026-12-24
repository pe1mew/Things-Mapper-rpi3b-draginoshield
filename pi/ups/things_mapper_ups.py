#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Additional permission: see license.md (GPLv3 section 7)
"""PiUPS+ service: share the UPS state and shut the Pi down before the battery is empty.

  things_mapper_ups.py show       print one reading (safe, read-only)
  things_mapper_ups.py run        the service: write STATUS_FILE, shut down when needed
  things_mapper_ups.py cut-power  tell the UPS to switch off after POWEROFF_DELAY seconds
"""
import errno
import fcntl
import json
import os
import struct
import subprocess
import sys
import time

BUS = "/dev/i2c-1"
ADDRESS = 0x18
I2C_SLAVE = 0x0703
CMD_STATUS, CMD_VERSION, CMD_VALUES, CMD_CUT_POWER = 0x00, 0x01, 0x02, 0x10
STATUS_FILE = "/run/things-mapper/ups.json"

INTERVAL = 2             # seconds between readings
INPUT_MIN_MV = 4000      # an input above this is connected
BATTERY_MIN_MV = 2500    # below this there is no usable battery reading
BATTERY_MAX_MV = 4500
FROZEN_SECONDS = 60      # live measurements always vary a little

LOW_MV = int(os.environ.get("UPS_LOW_MV", 3400))
LOW_SECONDS = int(os.environ.get("UPS_LOW_SECONDS", 20))
MAX_BATTERY_MINUTES = int(os.environ.get("UPS_MAX_BATTERY_MINUTES", 0))  # 0: no limit
POWEROFF_DELAY = int(os.environ.get("UPS_POWEROFF_DELAY", 15))


class Ups:
    """The board needs separate write and read transfers; it rejects a repeated start."""

    def __init__(self):
        self.fd = os.open(BUS, os.O_RDWR)
        fcntl.ioctl(self.fd, I2C_SLAVE, ADDRESS)

    def _read(self, command, length):
        for attempt in range(3):
            try:
                os.write(self.fd, bytes([command]))
                time.sleep(0.01)
                return os.read(self.fd, length)
            except OSError:
                if attempt == 2:
                    raise
                time.sleep(0.1)

    def version(self):
        return " ".join(self._read(CMD_VERSION, 12).decode("ascii", "replace").split())

    def read(self):
        status = self._read(CMD_STATUS, 1)[0]
        if status & 0xC0:  # unused bits; 0xff is a failed read
            raise OSError(errno.EIO, f"implausible status 0x{status:02x}")
        return status, struct.unpack(">5h", self._read(CMD_VALUES, 10))

    def cut_power(self, delay):
        os.write(self.fd, bytes([CMD_CUT_POWER, max(1, min(255, delay))]))


def decode(status, values):
    battery, current, pi, usb, external = values
    battery_ok = BATTERY_MIN_MV <= battery <= BATTERY_MAX_MV
    # Voltages decide, not status bits 0 and 1: their meaning differs between firmwares.
    if max(usb, external) >= INPUT_MIN_MV:
        power = "input"
    elif battery_ok:
        power = "battery"
    else:
        power = "unused"  # no input and no battery: the Pi is powered some other way
    return {
        "power": power,
        "battery_ok": battery_ok,
        "battery_mv": battery,
        "pi_ma": current,
        "pi_mv": pi,
        "usb_mv": usb,
        "external_mv": external,
        "charging": bool(status & 0x08),
        "full": bool(status & 0x10),
        "button": bool(status & 0x20),
        "status": status,
    }


class Monitor:
    """Turns readings into the shared state and a reason to shut down, or None."""

    def __init__(self):
        self.last = None
        self.changed = None
        self.battery_since = None
        self.low_since = None
        self.button_was_up = False

    def update(self, status, values, now):
        state = decode(status, values)
        if (status, values) != self.last:
            self.last, self.changed = (status, values), now
        # Without input or battery the board repeats its last measurement; that is normal
        state["frozen"] = state["power"] != "unused" and now - self.changed >= FROZEN_SECONDS

        on_battery = state["power"] == "battery"
        if not on_battery:
            self.battery_since = None
        elif self.battery_since is None:
            self.battery_since = now
        if not (on_battery and state["battery_mv"] < LOW_MV):
            self.low_since = None
        elif self.low_since is None:
            self.low_since = now
        state["battery_seconds"] = int(now - self.battery_since) if on_battery else 0

        reason = None
        if state["button"] and self.button_was_up:  # a press, not a bit that is always set
            reason = "button pressed"
        elif self.low_since is not None and now - self.low_since >= LOW_SECONDS:
            reason = f"battery low ({state['battery_mv']} mV)"
        elif MAX_BATTERY_MINUTES and state["battery_seconds"] >= MAX_BATTERY_MINUTES * 60:
            reason = f"on battery for {MAX_BATTERY_MINUTES} minutes"
        self.button_was_up = not state["button"]
        return state, reason


def publish(state):
    temporary = STATUS_FILE + ".new"
    with open(temporary, "w") as f:
        json.dump(state, f)
        f.write("\n")
    os.replace(temporary, STATUS_FILE)


def describe(state):
    if state["power"] == "unused":
        return "UPS not in use: no input power and no battery"
    text = f"power: {state['power']}, battery {state['battery_mv']} mV"
    if not state["battery_ok"]:
        text += " (no usable battery)"
    if state["frozen"]:
        text += ", measurements do not change: check the UPS"
    return text


def run():
    ups, monitor, shown, version = None, Monitor(), None, None
    while True:
        try:
            if ups is None:
                ups = Ups()
                version = ups.version()
            state, reason = monitor.update(*ups.read(), time.monotonic())
            state.update(ok=True, version=version, time=int(time.time()))
            summary = (state["power"], state["battery_ok"], state["frozen"])
            line = describe(state)
        except OSError as e:
            if ups is not None:
                os.close(ups.fd)
            ups, reason = None, None
            state = {"ok": False, "power": "unknown", "error": str(e), "time": int(time.time())}
            summary = line = f"no contact with the UPS: {e}"
        if summary != shown:
            print(line, flush=True)
            shown = summary
        state["shutdown"] = reason
        publish(state)
        if reason:
            print(f"shutting down: {reason}", flush=True)
            subprocess.run(["systemctl", "poweroff"], check=False)
            time.sleep(60)  # normally stopped by systemd long before this
        time.sleep(INTERVAL)


def main():
    command = sys.argv[1] if len(sys.argv) == 2 else ""
    if command == "run":
        run()
    elif command == "show":
        ups = Ups()
        state = decode(*ups.read())
        print(json.dumps({"version": ups.version(), **state}, indent=2))
    elif command == "cut-power":
        Ups().cut_power(POWEROFF_DELAY)
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
