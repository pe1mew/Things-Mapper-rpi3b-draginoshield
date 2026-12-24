#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Additional permission: see license.md (GPLv3 section 7)
"""Tests without a radio: the node program of the Dragino HAT with a simulated stack.

Runs on Linux:  make -C dragino fake && python3 test_dragino.py
"""
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor

import node_mapper

HERE = os.path.dirname(os.path.abspath(__file__))
PROGRAM = os.path.join(HERE, "dragino", "things-mapper-fake")
KEY = "00112233445566778899AABBCCDDEEFF"
NWK_KEY = "FFEEDDCCBBAA99887766554433221100"
DEV_EUI, JOIN_EUI = "70B3D57ED0001234", "8899AABBCCDDEEFF"


class DraginoTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.folder.name, "node.sock")
        self.state = os.path.join(self.folder.name, "state.json")
        self.log = open(os.path.join(self.folder.name, "log"), "w+")
        self.process = None
        self.links = []

    def tearDown(self):
        self.end()
        for link in self.links:
            self.assertEqual(link.faults, [])          # the schema holds, no key on the socket
            link.close()
        for key in KEY, NWK_KEY:
            self.assertNotIn(key, self.logged())
        self.log.close()
        self.folder.cleanup()

    def logged(self):
        with open(self.log.name) as f:
            return f.read()

    def end(self, how=signal.SIGTERM):
        if self.process:
            self.process.send_signal(how)
            self.assertEqual(self.process.wait(5), 0 if how == signal.SIGTERM else -how)
            self.process = None

    def start(self, *results, **environment):
        self.process = subprocess.Popen([PROGRAM, "--socket", self.path, "--state", self.state], stderr=self.log,
                                        env={"FAKE_RESULTS": ",".join(results), **environment})
        for _ in range(100):
            try:
                return self.link()
            except OSError:
                time.sleep(0.05)
        self.fail("does not start: " + self.logged())

    def link(self):
        link = node_mapper.Link(self.path)
        self.links.append(link)
        return link

    def commission(self, link, **more):
        return link.answer(link.tell("commission", **{"dev_eui": DEV_EUI, "join_eui": JOIN_EUI, "app_key": KEY, **more}),
                           ("settings", "refused"))

    def joined(self, *results):
        link = self.start("accepted", *results)
        self.assertFalse(link.greet()[2]["keys"])
        self.assertEqual(self.commission(link)["type"], "settings")
        seen = link.until(lambda m: m["type"] == "state" and m["join"] == "joined", 5)
        self.assertEqual([m["type"] for m in seen], ["state", "sent", "received", "state"])
        return link

    def free(self, link):
        link.answer(link.tell("configure", duty_cycle=False), ("settings",))

    def send(self, link, **members):
        number = link.tell("send", **{"port": 1, "payload": "00", **members})
        reply = link.answer(number, ("sent", "refused"), 5)
        if reply["type"] == "refused":
            return reply, [], None
        rest = link.until(lambda m: m["type"] == "state", 5)
        return reply, rest[:-1], rest[-1]

    def test_commission(self):
        link = self.start("accepted")
        hello, state, settings = link.greet()
        self.assertNotIn("dev_eui", hello)
        self.assertEqual((state["join"], settings["keys"]), ("not_joined", False))
        self.assertEqual(link.answer(link.tell("join"), ("refused",))["reason"], "no_keys")
        self.assertEqual(self.send(link)[0]["reason"], "not_joined")
        reply = link.answer(link.tell("commission", join_eui=JOIN_EUI, app_key=KEY), ("refused", "settings"))
        self.assertEqual(reply["reason"], "not_possible")
        self.assertIn("dev_eui", reply["text"])
        self.assertNotIn("ON AIR", self.logged())
        reply = self.commission(link, nwk_key=NWK_KEY)
        self.assertEqual((reply["keys"], reply["join_eui"]), (True, JOIN_EUI))
        self.assertIsNotNone(link.until(lambda m: m["type"] == "state" and m["join"] == "joined", 5)[-1])
        self.assertEqual(link.greet()[0]["dev_eui"], DEV_EUI)
        self.assertEqual(os.stat(self.state).st_mode & 0o777, 0o600)
        self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o660)

    def test_uplink(self):
        link = self.joined()
        self.free(link)
        asked = time.monotonic()
        sent, rest, state = self.send(link, payload="0A0B", port=7, data_rate="SF9BW125", power_dbm=11)
        self.assertEqual((sent["fcnt"], sent["port"], sent["payload"], sent["data_rate"], sent["power_dbm"]),
                         (0, 7, "0A0B", "SF9BW125", 10))               # the next lower step
        self.assertEqual((sent["airtime_ms"], sent["frequency_hz"], rest), (165, 868300000, []))
        end = sent["_arrived"] - sent["age_ms"] / 1000
        self.assertAlmostEqual(end - asked, 0.165, delta=0.08)
        self.assertTrue(300 <= sent["age_ms"] < 400, sent["age_ms"])
        self.assertEqual((state["busy"], state["fcnt"], state["data_rate"]), (False, 0, "SF7BW125"))
        self.assertEqual(self.send(link)[0]["data_rate"], "SF7BW125")  # back to the setting

    def test_downlinks(self):
        link = self.joined("data", "mac", "ack", "none", "mac", "tx-error")
        self.free(link)
        _, (got,), _ = self.send(link)
        self.assertEqual((got["port"], got["payload"], got["fcnt_up"], got["fcnt"], got["rssi_dbm"], got["snr_db"],
                          got["window"], got["frequency_hz"]), (10, "0164", 0, 0, -97, 7.5, 1, 868300000))
        self.assertNotIn("ack", got)
        _, (got,), _ = self.send(link)
        self.assertNotIn("payload", got)
        sent, (got,), state = self.send(link, confirmed=True)
        self.assertTrue(got["ack"])
        self.assertEqual((sent["state"]["fcnt_down"], got["state"]["fcnt_down"], state["fcnt_down"]), (1, 2, 2))
        self.assertEqual(self.send(link, confirmed=True)[1], [])
        sent, (got, checked), _ = self.send(link, link_check=True)
        self.assertEqual((got["type"], checked["type"], checked["margin_db"], checked["gateways"], checked["fcnt_up"]),
                         ("received", "link_check", 12, 3, sent["fcnt"]))
        self.assertEqual(self.send(link)[0]["reason"], "radio")
        self.assertIsNotNone(link.until(lambda m: m["type"] == "settings", 12)[-1])   # the radio was started anew
        self.assertEqual(self.send(link)[0]["type"], "sent")

    def test_channel_choice(self):
        link = self.joined("none", "mask")
        self.free(link)
        channels = link.greet()[1]["frequencies_hz"]
        self.assertEqual((len(channels), channels[0], channels[-1]), (8, 868100000, 867900000))
        sent, _, state = self.send(link, frequency_hz=867100000)
        self.assertEqual((sent["frequency_hz"], state["frequencies_hz"]), (867100000, channels))
        self.assertNotIn("frequencies_hz", sent["state"])
        for wrong in 868000000, 0, -1, "867100000", True, 867100000.5, 2 ** 32 + 867100000:
            self.assertEqual(self.send(link, frequency_hz=wrong)[0]["reason"], "not_possible", wrong)
        self.assertEqual(self.send(link, frequency_hz=868300000, data_rate="SF12BW125")[0]["reason"], "not_possible")
        _, _, state = self.send(link)                                   # the network switches the last one off
        self.assertEqual(state["frequencies_hz"], channels[:-1])
        self.assertEqual(self.send(link, frequency_hz=channels[-1])[0]["reason"], "not_possible")
        self.assertEqual(self.send(link, frequency_hz=channels[-2])[0]["fcnt"], 2)   # refusals use no counter

    def test_busy_and_limit(self):
        link = self.joined()
        reply = self.send(link)[0]                                      # the join takes its share
        self.assertEqual(reply["reason"], "limit")
        self.assertTrue(4000 < reply["wait_ms"] <= 6200, reply["wait_ms"])
        self.free(link)
        first, second = (link.tell("send", port=1, payload="00", data_rate="SF12BW125") for _ in range(2))
        self.assertEqual(link.answer(second, ("refused", "sent"))["reason"], "busy")
        started = time.monotonic()
        hello, state, _ = link.greet()                                  # answers while it sends
        self.assertLess(time.monotonic() - started, 0.5)
        self.assertTrue(state["busy"])
        self.assertIsNotNone(hello)
        seen = link.until(lambda m: m["type"] == "state" and not m["busy"], 5)
        self.assertEqual([m["type"] for m in seen], ["sent", "state"])
        self.assertEqual(seen[0]["id"], first)
        link.close()                                                    # the limit comes back
        time.sleep(0.3)
        link = self.link()
        self.assertTrue(link.greet()[2]["duty_cycle"])
        reply = self.send(link)[0]
        self.assertEqual(reply["reason"], "limit")
        self.assertTrue(110000 < reply["wait_ms"] < 125000, reply["wait_ms"])
        self.end()                                                      # also after a restart
        link = self.start()
        self.assertEqual(self.send(link)[0]["reason"], "limit")

    def test_restart_keeps_session_and_settings(self):
        link = self.joined()
        self.free(link)
        self.send(link)
        link.answer(link.tell("configure", data_rate="SF10BW125", adr=True), ("settings",))
        self.end()
        link = self.start()
        _, state, settings = link.greet()
        self.assertEqual((state["join"], state["fcnt"], settings["data_rate"], settings["adr"], settings["duty_cycle"]),
                         ("joined", 0, "SF10BW125", True, True))
        self.free(link)
        self.assertEqual(self.send(link)[0]["fcnt"], 1)
        self.assertEqual(self.logged().count("ON AIR join"), 1)

    def test_counters_survive_a_loss_of_power(self):
        """Killed while it sends: the counter on air is not used again."""
        link = self.joined()
        self.free(link)
        link.tell("send", port=1, payload="00")
        time.sleep(0.15)
        self.end(signal.SIGKILL)
        link = self.start()
        self.free(link)
        self.assertEqual(self.send(link)[0]["fcnt"], 1)
        self.commission(link)                                           # the same keys: the join counter goes on
        time.sleep(0.1)
        self.end(signal.SIGKILL)
        link = self.start()
        self.free(link)
        self.assertIsNotNone(link.until(lambda m: m["type"] == "state" and m["join"] == "joined", 5)[-1])
        self.assertEqual(re.findall(r"join nonce (\d+)", self.logged()), ["1", "2", "3"])

    def test_join_denied_waits(self):
        link = self.start("denied")
        self.commission(link)
        seen = link.until(lambda m: m["type"] == "state" and not m["busy"], 5)
        self.assertEqual([m["type"] for m in seen], ["state", "sent", "state"])
        self.assertEqual(seen[-1]["join"], "not_joined")
        reply = link.answer(link.tell("join"), ("refused", "sent"))
        self.assertEqual(reply["reason"], "limit")
        self.assertTrue(10000 < reply["wait_ms"] < 18000, reply["wait_ms"])

    def test_reports_wait_for_a_mapper(self):
        link = self.joined()
        self.free(link)
        link.tell("send", port=3, payload="AA")
        time.sleep(0.1)
        link.close()
        time.sleep(1)
        link = self.link()
        self.assertIsNotNone(link.greet())
        kept = link.next(2)
        self.assertEqual((kept["type"], kept["payload"], "id" in kept), ("sent", "AA", False))
        self.assertTrue(700 < kept["age_ms"] < 1500, kept["age_ms"])

    def test_no_radio(self):
        link = self.start(FAKE_BROKEN="1")
        self.assertIsNotNone(link.greet())
        self.assertEqual(self.send(link)[0]["reason"], "radio")

    def test_damaged_state_is_not_overwritten(self):
        with open(self.state, "w") as f:
            f.write('{"nonces": "0')
        process = subprocess.run([PROGRAM, "--socket", self.path, "--state", self.state],
                                 capture_output=True, text=True, timeout=5)
        self.assertEqual(process.returncode, 1)
        self.assertIn("damaged", process.stderr)

    def test_check(self):
        """The check of the test mapper, on a node that has joined."""
        self.joined("none", "none", "none", "ack", "mac").close()
        time.sleep(0.3)
        run = subprocess.run([sys.executable, os.path.join(HERE, "node_mapper.py"), "--socket", self.path, "check",
                              "--transmit"], capture_output=True, text=True, timeout=100)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertIn(" 0 failed, 0 skipped", run.stdout)


def one(name):
    result = unittest.TestResult()
    DraginoTest(name).run(result)
    return name, result


if __name__ == "__main__":
    bad = 0
    with ThreadPoolExecutor(6) as pool:          # they mostly wait
        for name, result in pool.map(one, sys.argv[1:] or unittest.defaultTestLoader.getTestCaseNames(DraginoTest)):
            problems = result.failures + result.errors
            bad += bool(problems)
            print("FAIL" if problems else "ok  ", name)
            for _, text in problems:
                print(text)
    sys.exit(bool(bad))
