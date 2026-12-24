#!/usr/bin/env python3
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
            return self.say(f"{0x10 if self.joined else 0:08X}")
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
        if line == "mac save":
            return self.say("ok")
        if line == "mac join otaa":
            if "join" in self.first or not self.key:
                return self.say(self.first.get("join", "keys_not_init"))
            self.say("ok")
            self.transmitted.append((line, dict(self.values)))
            return threading.Timer(0.3, self.end_join).start()
        if w[:2] == ["mac", "tx"]:
            if "tx" in self.first or not self.joined:
                return self.say(self.first.get("tx", "not_joined"))
            self.say("ok")
            self.transmitted.append((line, dict(self.values)))
            return threading.Timer(0.3, self.end_tx).start()
        self.say("invalid_param")

    def end_join(self):
        result = self.results.pop(0) if self.results else "accepted"
        if result == "accepted":
            self.joined, self.addr, self.up, self.down = True, "260B1A2C", 0, 0
            for i in range(3, 8):
                self.channels[i] = [867100000 + 200000 * (i - 3), 65535, "off"]
        self.say(result)

    def end_tx(self):
        result = self.results.pop(0) if self.results else "mac_tx_ok"
        self.up += 1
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
