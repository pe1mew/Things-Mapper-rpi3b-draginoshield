#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Additional permission: see license.md (GPLv3 section 7)
"""Tests with simulated readings; needs no UPS:  python3 test_ups.py"""
import sys
import types
import unittest
from unittest import mock

try:
    import fcntl  # noqa: F401
except ImportError:  # not on Windows
    sys.modules["fcntl"] = types.ModuleType("fcntl")
import things_mapper_ups as ups

INPUT = (0x09, (3900, 600, 5100, 5000, 0))
BATTERY = (0x00, (3900, 600, 5100, 0, 0))
LOW = (0x04, (3300, 600, 5100, 0, 0))


def play(*steps):
    """Each step is (reading, seconds). Returns the last state and [(time, reason)]."""
    monitor, now, stops, state = ups.Monitor(), 0, [], None
    for (status, values), seconds in steps:
        for _ in range(0, seconds, 2):
            wobble = (values[0], values[1] + now % 7) + values[2:]
            state, reason = monitor.update(status, wobble, now)
            if reason:
                stops.append((now, reason))
            now += 2
    return state, stops


class Tests(unittest.TestCase):
    def test_input_power(self):
        state, stops = play((INPUT, 600))
        self.assertEqual((state["power"], state["charging"], stops), ("input", True, []))

    def test_external_input(self):
        self.assertEqual(ups.decode(0x02, (3900, 600, 5100, 0, 12000))["power"], "input")

    def test_good_battery_keeps_running(self):
        state, stops = play((INPUT, 10), (BATTERY, 7200))
        self.assertEqual((state["power"], stops), ("battery", []))

    def test_low_battery_shuts_down_after_delay(self):
        stops = play((BATTERY, 100), (LOW, 60))[1]
        self.assertEqual(stops[0], (100 + ups.LOW_SECONDS, "battery low (3300 mV)"))

    def test_short_dip_is_ignored(self):
        self.assertEqual(play((BATTERY, 10), (LOW, 10), (BATTERY, 10), (LOW, 10))[1], [])

    def test_low_battery_on_input_power_keeps_running(self):
        self.assertEqual(play(((0x0D, (3000, 600, 5100, 5000, 0)), 600))[1], [])

    def test_no_battery_never_shuts_down(self):
        # Seen on the real board on 23 December 2026
        state, stops = play(((0x06, (67, 113, 5187, 0, 0)), 600))
        self.assertEqual((state["power"], state["battery_ok"], stops), ("unused", False, []))
        self.assertFalse(state["frozen"])

    def test_button_press(self):
        pressed = (0x29, INPUT[1])
        self.assertEqual(play((INPUT, 10), (pressed, 2))[1], [(10, "button pressed")])

    def test_button_bit_set_at_start_is_ignored(self):
        self.assertEqual(play(((0x29, INPUT[1]), 600))[1], [])

    def test_time_limit(self):
        ups.MAX_BATTERY_MINUTES = 10
        try:
            self.assertEqual(play((BATTERY, 700))[1][0][0], 600)
        finally:
            ups.MAX_BATTERY_MINUTES = 0

    def test_frozen(self):
        monitor = ups.Monitor()
        self.assertFalse(monitor.update(*BATTERY, 0)[0]["frozen"])
        self.assertTrue(monitor.update(*BATTERY, 60)[0]["frozen"])
        self.assertFalse(monitor.update(*LOW, 62)[0]["frozen"])

    def test_service_shuts_down_once_and_reports(self):
        calls, states, clock = [], [], iter(range(0, 1000, 2))

        class Stop(Exception):
            pass

        class Fake:
            fd = -1
            version = staticmethod(lambda: "test")
            read = staticmethod(lambda: LOW)

        def poweroff(command, check):
            calls.append(command)
            raise Stop

        with mock.patch.multiple(ups, Ups=Fake, publish=states.append), \
                mock.patch.object(ups.time, "monotonic", lambda: next(clock)), \
                mock.patch.object(ups.time, "sleep", lambda s: None), \
                mock.patch.object(ups.subprocess, "run", poweroff), \
                mock.patch("builtins.print"), self.assertRaises(Stop):
            ups.run()
        self.assertEqual(calls, [["systemctl", "poweroff"]])
        self.assertEqual(states[-1]["shutdown"], "battery low (3300 mV)")
        self.assertIsNone(states[0]["shutdown"])


if __name__ == "__main__":
    unittest.main()
