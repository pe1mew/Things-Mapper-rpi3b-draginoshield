#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Additional permission: see license.md (GPLv3 section 7)
"""Tests without a radio: the node program against a simulated RN2483 on a pseudo terminal.

Runs on Linux:  python3 test_node.py
"""
import json
import os
import pty
import re
import select
import subprocess
import sys
import tempfile
import threading
import time
import tty
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

import contract
import node_mapper
import things_mapper_lostik as lostik

HERE = os.path.dirname(os.path.abspath(__file__))
KEY = "00112233445566778899AABBCCDDEEFF"
JOIN_EUI = "8899AABBCCDDEEFF"


class FakeRN2483:
    """Answers like the command reference DS40001784G; the windows close after 0.3 s."""

    def __init__(self):
        self.master, slave = pty.openpty()
        tty.setraw(slave)
        self.slave = slave
        self.name = os.ttyname(slave)
        self.commands = []
        self.transmitted = []
        self.results = []           # second answers to come, else accepted / mac_tx_ok
        self.lost = None            # a command of which the line ending is lost once
        self.first = {}             # first answers to override, by command
        self.key = None
        self.reset()
        self.stop = False
        self.thread = threading.Thread(target=self.serve, daemon=True)
        self.thread.start()

    def unplug(self):
        self.stop = True
        self.thread.join()
        os.close(self.slave)
        os.close(self.master)

    def reset(self):
        self.joined, self.up, self.down, self.addr = False, 0, 0, "00000000"
        self.values = {"adr": "on", "dr": "0", "pwridx": "1", "ar": "off", "retx": "7", "linkchk": "0",
                       "deveui": "0004A30B00112233", "appeui": "0" * 16, "band": "868", "rxdelay1": "1000"}
        self.channels = {i: [868100000 + 200000 * i, 302, "on"] for i in range(3)}
        self.flags, self.on_air, self.rates = 0, [], "0 5"
        self.leds, self.early, self.answering = [], [], False      # early: while a result was still to come

    def say(self, text):
        os.write(self.master, text.encode() + b"\r\n")

    def serve(self):
        buffer = b""
        while not self.stop:
            if not select.select([self.master], [], [], 0.05)[0]:
                continue
            buffer += os.read(self.master, 1024)
            while b"\r\n" in buffer:
                line, buffer = buffer.split(b"\r\n", 1)
                if self.lost and line.startswith(self.lost):
                    self.lost, buffer = None, line + buffer
                    break
                self.command(line.decode())

    def command(self, line):
        self.commands.append(line)
        w = line.split()
        if line == "sys get ver":
            return self.say("RN2483 1.0.5 Oct 31 2018 15:06:52")
        if line == "sys get vdd":
            return self.say("3263")
        if line == "mac get status":
            flags, self.flags = self.flags, 0
            return self.say(f"{flags | (0x10 if self.joined else 0):08X}")
        if line == "mac get upctr":
            return self.say(str(self.up))
        if line == "mac get dnctr":
            return self.say(str(self.down))
        if line == "mac get devaddr":
            return self.say(self.addr)
        if line == "radio get rssi":
            return self.say("-97")
        if line == "radio get snr":
            return self.say("7")
        if w[:3] == ["mac", "get", "ch"]:
            if w[3] == "drrange":
                return self.say(self.rates)
            c = self.channels.get(int(w[4]), [0, 65535, "off"])
            return self.say(str(c[{"freq": 0, "dcycle": 1, "status": 2}[w[3]]]))
        if w[:3] == ["mac", "set", "ch"]:
            c = self.channels[int(w[4])]
            if w[3] == "dcycle":
                c[1] = int(w[5])
            elif w[3] == "status":
                c[2] = w[5]
            return self.say("ok")
        if w[:3] == ["mac", "set", "appkey"]:
            self.key = w[3]
            return self.say("ok")
        if w[:2] == ["mac", "get"]:
            return self.say(self.values[w[2]])
        if w[:2] == ["mac", "set"]:
            self.values[w[2]] = w[3]
            return self.say("ok")
        if line.startswith("sys set pindig "):
            self.leds.append(("red " if w[3] == "GPIO11" else "blue ") + w[4])
            if self.answering:
                self.early.append(line)
            return self.say("ok")
        if line == "mac save":
            return self.say("ok")
        if line == "mac join otaa":
            if "join" in self.first or not self.key:
                return self.say(self.first.get("join", "keys_not_init"))
            self.say("ok")
            self.transmitted.append((line, dict(self.values)))
            self.leds.append(w[1])
            self.answering = True
            return threading.Timer(0.3, self.end_join).start()
        if w[:2] == ["mac", "tx"]:
            if "tx" in self.first or not self.joined:
                return self.say(self.first.get("tx", "not_joined"))
            self.say("ok")
            self.on_air.append([c[0] for c in self.channels.values() if c[2] == "on"])
            self.transmitted.append((line, dict(self.values)))
            self.leds.append(w[1])
            self.answering = True
            return threading.Timer(0.3, self.end_tx).start()
        self.say("invalid_param")

    def end_join(self):
        self.answering = False
        result = self.results.pop(0) if self.results else "accepted"
        if result == "accepted":
            self.joined, self.addr, self.up, self.down = True, "260B1A2C", 0, 0
            for i in range(3, 8):
                self.channels[i] = [867100000 + 200000 * (i - 3), 65535, "off"]
        self.say(result)

    def end_tx(self):
        self.answering = False
        result = self.results.pop(0) if self.results else "mac_tx_ok"
        self.up += 1
        if callable(result):                       # a command of the network for the channels
            result(self)
            result = "mac-only"
        if result == "mac-only":
            self.down, result = self.down + 1, "mac_tx_ok"
        elif result.startswith("mac_rx"):
            self.down += 1
        self.say(result)


class ExampleLines(unittest.TestCase):
    """The checker accepts every line of the contract, and sees faults."""

    def test_examples(self):
        count = 0
        with open(os.path.join(HERE, "node-interface.examples.txt"), encoding="utf-8") as f:
            for line in f:
                if line[:2] in ("> ", "< "):
                    count += 1
                    sender = "mapper" if line[0] == ">" else "node"
                    self.assertEqual(contract.check(json.loads(line[2:]), sender), [], line)
        self.assertGreater(count, 25)

    def test_faults(self):
        good = {"type": "sent", "kind": "data", "age_ms": 5, "dev_addr": "260B1A2C", "fcnt": 1,
                "data_rate": "SF7BW125", "airtime_ms": 46, "state": {}}
        self.assertEqual(contract.check(good, "node"), [])
        for change in ({"fcnt": True}, {"fcnt": -1}, {"dev_addr": "260b1a2c"}, {"kind": "x"}, {"app_key": KEY},
                       {"state": {"join": "no"}}, {"payload": "0"}, {"data_rate": "DR5"}):
            self.assertNotEqual(contract.check({**good, **change}, "node"), [], change)
        del good["fcnt"]
        self.assertNotEqual(contract.check(good, "node"), [])
        self.assertNotEqual(contract.check({"type": "state", "join": "joined", "busy": False}, "node"), [])
        self.assertNotEqual(contract.check(
            {"type": "send", "id": 1, "port": 1, "payload": "00", "own_position": True}, "mapper"), [])


class Airtime(unittest.TestCase):
    def test_contract_values(self):
        """Figures of the contract, sections 5.3 and 10."""
        for dr, length, expected in (5, 14, 46), (0, 14, 1155), (5, 24, 62), (0, 24, 1483), (3, 23, 206):
            self.assertAlmostEqual(lostik.airtime(dr, length) * 1000, expected, delta=0.6)


class FindStick(unittest.TestCase):
    """The search for the LoStik among devices with the same USB chip."""

    def setUp(self):
        self.stick = FakeRN2483()
        self.other, slave = pty.openpty()              # says nothing
        tty.setraw(slave)
        self.addCleanup(os.close, self.other)
        self.addCleanup(os.close, slave)
        self.silent = os.ttyname(slave)
        self.ports = []
        self.node = lostik.Node(None, "/nonexistent", "/nonexistent")
        self.node.usb_ports = lambda: [mock.Mock(device=d, vid=v, pid=0x7523) for d, v in self.ports]

    def tearDown(self):
        if self.node.stick:
            self.node.stick.close()
        self.stick.stop = True

    def heard(self):
        return os.read(self.other, 1000) if select.select([self.other], [], [], 0)[0] else b""

    def test_found_among_others(self):
        self.ports = [(self.silent, 0x1A86), (self.stick.name, 0x1A86)]
        self.node.open_stick()
        self.assertEqual((self.node.port, self.node.radio), (self.stick.name, "RN2483 1.0.5"))
        self.node.lose_stick("test")
        moved = FakeRN2483()                           # now on another port
        self.stick.stop, self.stick = True, moved
        self.ports = [(moved.name, 0x1A86)]
        self.node.open_stick()
        self.assertEqual(self.node.port, moved.name)

    def test_strangers_are_left_alone(self):
        self.ports = [(self.silent, 0x0403)]           # another chip is never opened
        self.assertRaisesRegex(lostik.RadioError, "not found", self.node.open_stick)
        self.assertEqual(self.heard(), b"")
        self.ports = [(self.silent, 0x1A86)]
        self.assertRaises(lostik.RadioError, self.node.open_stick)
        self.assertIn(b"sys get ver", self.heard())
        self.assertIsNone(self.node.stick)
        self.assertRaisesRegex(lostik.RadioError, "not found", self.node.open_stick)
        self.assertEqual(self.heard(), b"")            # asked once
        self.ports = []
        self.assertRaises(lostik.RadioError, self.node.open_stick)
        self.assertEqual(self.node.strangers, {})      # taken out: asked again when it is back


class NodeTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.folder.name, "node.sock")
        self.state = os.path.join(self.folder.name, "state.json")
        self.log = open(os.path.join(self.folder.name, "log"), "w+b")
        self.stick = FakeRN2483()
        self.process = None
        self.links = []

    def tearDown(self):
        self.end()
        self.stick.stop = True
        for link in self.links:
            link.close()
        self.log.close()
        self.folder.cleanup()

    def end(self):
        if self.process:
            self.process.terminate()
            self.process.wait(5)

    def start(self):
        self.process = subprocess.Popen(
            [sys.executable, os.path.join(HERE, "things_mapper_lostik.py"), "--port", self.stick.name,
             "--socket", self.path, "--state", self.state, "--verbose"], stderr=self.log)
        for _ in range(200):
            if os.path.exists(self.path):
                break
            time.sleep(0.05)

    def link(self):
        link = node_mapper.Link(self.path)
        self.links.append(link)
        return link

    def joined(self):
        """A node that has been set up and has joined."""
        self.start()
        link = self.link()
        self.assertFalse(link.greet(5)[2]["keys"])
        reply = link.answer(link.tell("commission", join_eui=JOIN_EUI, app_key=KEY), ("settings", "refused"))
        self.assertEqual((reply["type"], reply["keys"], reply["join_eui"]), ("settings", True, JOIN_EUI))
        seen = link.until(lambda m: m["type"] == "state" and m["join"] == "joined", 5)
        self.assertIsNotNone(seen[-1])
        self.assertEqual([m["type"] for m in seen if m["type"] != "state"], ["sent", "received"])
        return link

    def send(self, link, **members):
        number = link.tell("send", **{"port": 1, "payload": "00", **members})
        reply = link.answer(number, ("sent", "refused"), 5)
        if reply["type"] == "refused":
            return reply, [], None
        rest = link.until(lambda m: m["type"] == "state", 5)
        return reply, rest[:-1], rest[-1]

    def faults(self, link):
        self.assertEqual(link.faults, [])

    def test_no_keys_no_transmission(self):
        self.stick.key = KEY                          # left in the stick by somebody else
        self.start()
        link = self.link()
        hello, state, settings = link.greet(5)
        self.assertEqual((state["join"], settings["keys"], settings["adr"]), ("not_joined", False, False))
        self.assertEqual(link.answer(link.tell("join"), ("refused",))["reason"], "no_keys")
        self.assertEqual(self.send(link)[0]["reason"], "not_joined")
        time.sleep(1.5)
        self.assertEqual(self.stick.transmitted, [])
        self.faults(link)

    def test_join_and_uplink(self):
        link = self.joined()
        channels = self.stick.channels
        self.assertEqual([c[2] for c in channels.values()], ["on"] * 8)
        self.assertEqual({c[1] for c in channels.values()}, {499})     # five channels share 1 %
        sent, rest, state = self.send(link, payload="0A0B", port=7, data_rate="SF9BW125", power_dbm=12)
        self.assertEqual((sent["fcnt"], sent["port"], sent["payload"], sent["data_rate"], sent["power_dbm"]),
                         (0, 7, "0A0B", "SF9BW125", 11))               # the next lower step
        self.assertTrue(250 <= sent["age_ms"] + sent["airtime_ms"] <= 700, sent["age_ms"])
        self.assertEqual((rest, state["busy"], state["fcnt"]), ([], False, 0))
        line, values = self.stick.transmitted[-1]
        self.assertEqual((line, values["dr"], values["pwridx"], values["adr"], values["retx"]),
                         ("mac tx uncnf 7 0A0B", "3", "2", "off", "0"))
        self.assertEqual(self.send(link)[0]["data_rate"], "SF7BW125")  # back to the setting
        self.faults(link)

    def test_downlinks(self):
        link = self.joined()
        self.stick.results = ["mac_rx 10 0164", "mac-only", "mac_tx_ok", "mac_err"]
        _, (got,), _ = self.send(link)
        self.assertEqual((got["port"], got["payload"], got["fcnt_up"], got["fcnt"], got["rssi_dbm"], got["snr_db"]),
                         (10, "0164", 0, 0, -97, 7))
        self.assertNotIn("ack", got)
        _, (got,), _ = self.send(link)
        self.assertNotIn("payload", got)
        _, (got,), _ = self.send(link, confirmed=True)
        self.assertTrue(got["ack"])
        sent, rest, _ = self.send(link, confirmed=True)                # no acknowledgement
        self.assertEqual((sent["type"], sent["confirmed"], rest), ("sent", True, []))
        self.assertIn("mac tx cnf 1 00", self.stick.commands)
        self.faults(link)

    ALL = [868100000, 868300000, 868500000, 867100000, 867300000, 867500000, 867700000, 867900000]

    def on(self):
        return [c[0] for c in self.stick.channels.values() if c[2] == "on"]

    def test_leds(self):
        """Red from before the uplink until the windows have closed; blue for a second after an answer."""
        link = self.joined()
        time.sleep(1.5)
        self.assertEqual(self.stick.leds, ["red 0", "blue 0", "red 1", "join", "red 0", "blue 1", "blue 0"])
        self.stick.results = ["mac_tx_ok", "mac-only", "mac_tx_ok"]
        for expected in (["red 1", "tx", "red 0"], ["red 1", "tx", "red 0", "blue 1"],
                         ["blue 0", "red 1", "tx", "red 0"]):          # the last one within the second
            self.stick.leds.clear()
            self.send(link)
            self.assertEqual(self.stick.leds, expected)
        self.stick.leds.clear()
        self.stick.first["tx"] = "no_free_ch"
        self.assertEqual(self.send(link)[0]["reason"], "limit")
        self.assertEqual(self.stick.leds, ["red 1", "red 0"])
        self.assertEqual(self.stick.early, [])
        self.faults(link)

    def test_channel_choice(self):
        link = self.joined()
        self.assertEqual(link.greet()[1]["frequencies_hz"], self.ALL)
        sent, _, state = self.send(link, frequency_hz=867300000)
        self.assertEqual((sent["frequency_hz"], state["frequencies_hz"]), (867300000, self.ALL))
        self.assertNotIn("frequencies_hz", sent["state"])
        self.assertEqual((self.stick.on_air[-1], self.on()), ([867300000], self.ALL))
        sent, _, _ = self.send(link)
        self.assertNotIn("frequency_hz", sent)
        self.assertEqual(self.stick.on_air[-1], self.ALL)
        reply = self.send(link, frequency_hz=867300000)[0]             # this channel is not free yet
        self.assertEqual(reply["reason"], "limit")
        self.assertTrue(15000 < reply["wait_ms"] < 24000, reply["wait_ms"])
        self.assertEqual(self.send(link, frequency_hz=867100000)[0]["type"], "sent")
        count = len(self.stick.transmitted)
        for wrong in 868000000, 0, "867100000", True:
            self.assertEqual(self.send(link, frequency_hz=wrong)[0]["reason"], "not_possible", wrong)
        self.stick.rates = "0 2"
        self.assertEqual(self.send(link, frequency_hz=868100000)[0]["reason"], "not_possible")
        self.stick.rates = "0 5"
        self.stick.first["tx"] = "no_free_ch"                          # the join may have been on this one
        reply = self.send(link, frequency_hz=868100000)[0]
        self.assertEqual((reply["reason"], reply["wait_ms"] > 5000), ("limit", True))
        self.assertEqual((len(self.stick.transmitted), self.on()), (count, self.ALL))
        self.faults(link)

    def test_network_changes_channels_during_a_choice(self):
        def mask(*wanted):                                             # LinkADRReq sets every switch
            def change(stick):
                for i, c in stick.channels.items():
                    c[2] = "on" if i in wanted else "off"
                stick.flags |= 0x1000
            return change

        def add(stick):                                                # NewChannelReq: one new channel
            stick.channels[8] = [868800000, 302, "on"]
            stick.flags |= 0x800

        def remove(stick):                                             # and one that takes the chosen one away
            stick.channels[8] = [0, 302, "off"]

        link = self.joined()
        link.answer(link.tell("configure", duty_cycle=False), ("settings",))
        for change, chosen, expected in (
                (None, 0, self.ALL),
                (add, 0, self.ALL + [868800000]),
                (remove, 8, self.ALL),
                (mask(0, 1, 2, 3), 7, self.ALL[:4]),                   # the chosen one is switched off
                (mask(0, 1), 1, self.ALL[:2]),
                (mask(*range(8)), 1, self.ALL),
                (mask(2), 2, self.ALL[2:3])):                          # only the chosen one is left
            self.stick.results = [change or "mac_rx 10 0164"]
            _, got, state = self.send(link, frequency_hz=(self.ALL + [868800000])[chosen])
            self.assertEqual([m["type"] for m in got], ["received"])
            self.assertEqual((state["frequencies_hz"], self.on()), (expected, expected))
        self.stick.results = [mask(*range(8))]                         # also without a choice
        self.assertEqual(self.send(link)[2]["frequencies_hz"], self.ALL)
        self.faults(link)

    def test_channels_come_back_after_a_crash(self):
        link = self.joined()
        link.tell("send", port=1, payload="00", frequency_hz=867700000)
        while not self.stick.on_air:
            time.sleep(0.01)
        time.sleep(0.1)                                                # the airtime is stored right after the start
        self.process.kill()
        self.process.wait(5)
        self.assertEqual(self.on(), [867700000])
        time.sleep(0.5)
        self.start_again()
        link = self.link()
        state = link.greet(5)[1]
        self.assertEqual((state["join"], state["frequencies_hz"], self.on()), ("joined", self.ALL, self.ALL))
        self.assertEqual(self.send(link, frequency_hz=867700000)[0]["reason"], "limit")
        self.faults(link)

    def start_again(self):
        os.unlink(self.path)
        self.start()

    def test_repeats_exclude_a_choice(self):
        """The RN2483 cannot leave out the repeats that the network asks for."""
        link = self.joined()
        link.answer(link.tell("configure", duty_cycle=False), ("settings",))
        self.stick.results = [lambda stick: setattr(stick, "flags", 0x2000)]
        self.send(link)
        reply = self.send(link, frequency_hz=868100000)[0]
        self.assertEqual(reply["reason"], "not_possible")
        self.assertIn("repeats", reply["text"])
        self.assertEqual(self.send(link, frequency_hz=868100000, confirmed=True)[0]["type"], "sent")
        self.assertEqual(self.send(link)[0]["type"], "sent")
        self.faults(link)

    def test_lost_command_is_repeated(self):
        link = self.joined()
        self.stick.lost = b"mac set dr"
        self.assertEqual(self.send(link)[0]["type"], "sent")
        self.assertIsNone(self.stick.lost)
        self.stick.lost = b"mac tx"                   # this one might be on air: never twice
        count = len(self.stick.transmitted)
        self.assertEqual(self.send(link)[0]["reason"], "radio")
        time.sleep(1.5)
        self.assertEqual(len(self.stick.transmitted), count)
        self.faults(link)

    def test_busy_and_limit(self):
        link = self.joined()
        first, second = (link.tell("send", port=1, payload="00") for _ in range(2))
        seen = link.until(lambda m: m["type"] == "state", 5)
        by_id = {m.get("id"): m for m in seen}
        self.assertEqual((by_id[second]["reason"], by_id[first]["type"]), ("busy", "sent"))
        # The join and seven uplinks fill eight channels; each SF7 uplink blocks one for 23 s
        for _ in range(6):
            self.assertEqual(self.send(link)[0]["type"], "sent")
        reply = self.send(link)[0]
        self.assertEqual(reply["reason"], "limit")
        self.assertTrue(10000 < reply["wait_ms"] < 24000, reply["wait_ms"])
        count = len(self.stick.transmitted)
        link.answer(link.tell("configure", duty_cycle=False), ("settings",))
        self.assertEqual(self.send(link)[0]["type"], "sent")
        self.assertEqual(self.stick.channels[4][1], 0)
        self.assertEqual(len(self.stick.transmitted), count + 1)
        link.close()                                                   # the limit comes back
        time.sleep(0.3)
        link = self.link()
        self.assertTrue(link.greet()[2]["duty_cycle"])
        self.assertEqual(self.send(link)[0]["reason"], "limit")
        self.assertEqual(self.stick.channels[4][1], 499)
        self.faults(link)

    def test_restart_keeps_session_settings_and_limit(self):
        link = self.joined()
        self.send(link)
        link.answer(link.tell("configure", data_rate="SF10BW125"), ("settings",))
        self.end()
        self.start()
        link = self.link()
        _, state, settings = link.greet(5)
        self.assertEqual((state["join"], state["dev_addr"], state["fcnt"], settings["data_rate"], settings["keys"]),
                         ("joined", "260B1A2C", 0, "SF10BW125", True))
        self.assertEqual(sum(t[0] == "mac join otaa" for t in self.stick.transmitted), 1)
        for _ in range(6):
            self.assertEqual(self.send(link, data_rate="SF7BW125")[0]["type"], "sent")
        self.assertEqual(self.send(link)[0]["reason"], "limit")
        self.faults(link)

    def test_power_loss_joins_anew(self):
        self.joined().close()
        self.end()
        self.stick.reset()
        self.start()
        link = self.link()
        state = link.greet(5)[1]
        if state["join"] != "joined":
            self.assertIsNotNone(link.until(lambda m: m["type"] == "state" and m["join"] == "joined", 5)[-1])
        self.assertEqual(sum(t[0] == "mac join otaa" for t in self.stick.transmitted), 2)
        self.faults(link)

    def test_denied_join_waits(self):
        self.stick.results = ["denied"]
        self.start()
        link = self.link()
        link.greet(5)
        link.answer(link.tell("commission", join_eui=JOIN_EUI, app_key=KEY), ("settings",))
        seen = link.until(lambda m: m["type"] == "state" and not m["busy"], 5)
        self.assertEqual((seen[-1]["join"], [m["type"] for m in seen if m["type"] != "state"]), ("not_joined", ["sent"]))
        reply = link.answer(link.tell("join"), ("refused", "sent"))
        self.assertEqual(reply["reason"], "limit")
        self.assertGreater(reply["wait_ms"], 10000)
        self.faults(link)

    def test_reports_are_kept(self):
        link = self.joined()
        link.tell("send", port=1, payload="00")
        time.sleep(0.1)
        link.close()
        time.sleep(1)
        link = self.link()
        link.greet()
        sent = link.next(2)
        self.assertEqual((sent["type"], sent["fcnt"], "id" in sent), ("sent", 0, False))
        self.assertGreater(sent["age_ms"], 900)
        self.faults(link)

    def test_answers_of_the_stick(self):
        link = self.joined()
        for answer, reason in ("no_free_ch", "limit"), ("silent", "limit"), ("mac_paused", "radio"), \
                ("invalid_data_len", "not_possible"):
            self.stick.first["tx"] = answer
            self.assertEqual(self.send(link)[0]["reason"], reason, answer)
        self.assertEqual(self.send(link, payload="00" * 52, data_rate="SF12BW125")[0]["reason"], "not_possible")
        self.stick.first.clear()
        self.assertEqual(self.send(link)[0]["fcnt"], 0)                # a refusal used no counter
        self.faults(link)

    def test_stick_unplugged(self):
        link = self.joined()
        self.stick.unplug()
        state = link.until(lambda m: m["type"] == "state", 5)[-1]
        self.assertEqual(state["join"], "not_joined")
        self.assertEqual(self.send(link)[0]["reason"], "radio")
        self.assertIsNotNone(link.greet())
        self.faults(link)

    def test_key_is_nowhere(self):
        link = self.joined()
        self.assertEqual(self.stick.key, KEY)
        self.assertIn("mac save", self.stick.commands)
        self.send(link)
        self.log.flush()
        with open(self.state, encoding="utf-8") as f, open(self.log.name, encoding="utf-8") as g:
            text = f.read() + g.read()
        self.assertIn("mac set appkey (hidden)", text)
        self.assertIsNone(re.search(KEY, text, re.IGNORECASE))
        self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o660)

    def test_demo(self):
        self.joined().close()
        self.stick.results = ["mac_tx_ok", "mac_rx 10 0164"]
        time.sleep(0.2)
        result = subprocess.run([sys.executable, os.path.join(HERE, "node_mapper.py"), "--socket", self.path,
                                 "demo", "-n", "2", "-i", "1"], capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("heard: answered, -97 dBm, SNR 7 dB, port 10: 0164", result.stdout)
        self.assertIn("1 no answer, 1 heard", result.stdout)

    def test_the_check_itself(self):
        self.joined().close()
        time.sleep(0.2)
        result = subprocess.run([sys.executable, os.path.join(HERE, "node_mapper.py"), "--socket", self.path,
                                 "check", "--transmit"], capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("FAIL", result.stdout)


def one(test):
    result = unittest.TestResult()
    test.run(result)
    return test.id().split(".")[-1], result


if __name__ == "__main__":
    bad = 0
    names = ["__main__." + name for name in sys.argv[1:]]      # such as NodeTest.test_demo
    loader = unittest.defaultTestLoader
    suite = loader.loadTestsFromNames(names) if names else loader.loadTestsFromModule(sys.modules["__main__"])
    tests = [t for group in suite for t in (group if isinstance(group, unittest.TestSuite) else [group])]
    with ThreadPoolExecutor(5) as pool:          # they mostly wait
        for name, result in pool.map(one, tests):
            problems = result.failures + result.errors
            bad += bool(problems)
            print("FAIL" if problems else "ok  ", name)
            for _, text in problems:
                print(text)
    sys.exit(bool(bad))
