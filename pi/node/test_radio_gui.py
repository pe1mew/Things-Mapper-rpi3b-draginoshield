#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Additional permission: see license.md (GPLv3 section 7)
"""Presses the buttons of radio_gui.py, with two simulated nodes behind it.

Runs on Linux, also without a screen:
  make -C dragino fake && WLR_BACKENDS=headless WLR_RENDERER=pixman labwc -S "python3 test_radio_gui.py"
With SHOTS=folder it stores a picture of each page there (needs grim).
"""
import os
import subprocess
import sys
import tempfile
import time
import unittest

import node_mapper
import radio_gui
from radio import Radio
from radio_gui import Gtk

HERE = os.path.dirname(os.path.abspath(__file__))
PROGRAM = os.path.join(HERE, "dragino", "things-mapper-fake")
KEY, NWK_KEY = "00112233445566778899AABBCCDDEEFF", "FFEEDDCCBBAA99887766554433221100"
DEV_EUI, JOIN_EUI = "70B3D57ED0001234", "8899AABBCCDDEEFF"


def spin(until, timeout=8):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        while Gtk.events_pending():
            Gtk.main_iteration()
        if until():
            return True
        time.sleep(0.01)
    return False


def pause(seconds):
    spin(lambda: False, seconds)


class GuiTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.nodes, self.app = {}, None

    def tearDown(self):
        if self.app:
            for view in self.app.views:
                shown = "\n".join(view.radio.lines)
                self.assertNotIn(KEY, shown)
                self.assertNotIn(NWK_KEY, shown)
                self.assertNotIn("does not fit", shown)
            self.app.close()
        for node in self.nodes.values():
            node.terminate()
            node.wait(5)
        self.folder.cleanup()

    def path(self, name):
        return os.path.join(self.folder.name, name + ".sock")

    def node(self, name, *results):
        self.nodes[name] = subprocess.Popen(
            [PROGRAM, "--socket", self.path(name), "--state", self.path(name) + ".json"],
            stderr=subprocess.DEVNULL, env={"FAKE_RESULTS": ",".join(results)})

    def open(self):
        self.app = radio_gui.App([Radio(n, self.path(n)) for n in ("LoStik", "Dragino")], False)
        self.questions, self.yes = [], True
        self.app.confirm = lambda question, _: self.questions.append(question) or self.yes
        return self.app.views

    def shot(self, name):
        if os.environ.get("SHOTS"):
            pause(0.5)
            subprocess.run(["grim", os.path.join(os.environ["SHOTS"], name + ".png")])

    def page(self, view, name):
        view.pages.set_visible_child_name(name)
        pause(0.3)

    def type(self, view, entry, text):
        """On the keypad, as a finger does."""
        entry.grab_focus()
        self.assertTrue(spin(lambda: view.entry is entry, 2))
        keys = {b.get_label(): b for b in view.side.get_child_by_name("keypad").get_children() if isinstance(b, Gtk.Button)}
        keys["Clear"].clicked()
        for digit in text:
            keys[digit].clicked()
        self.assertEqual(entry.get_text(), text)

    def commission(self, view, *more):
        self.page(view, "keys")
        self.assertFalse(view.store_button.get_sensitive())
        self.type(view, view.dev_eui, DEV_EUI)
        self.type(view, view.join_eui, JOIN_EUI)
        self.type(view, view.app_key, KEY)
        self.assertFalse(view.app_key.get_visibility())
        self.shot("keys")
        self.assertTrue(view.store_button.get_sensitive())
        view.store_button.clicked()
        self.assertEqual(view.app_key.get_text(), "")
        self.assertTrue(spin(lambda: view.radio.joined and not view.radio.busy and "dev_eui" in view.radio.hello))
        self.assertEqual((view.dev_eui.get_text(), view.join_eui.get_text()), (DEV_EUI, JOIN_EUI))
        self.assertFalse(view.dev_eui.get_sensitive())
        self.assertIn("stored", view.app_key.get_placeholder_text())

    def free(self, view):
        view.duty_cycle.buttons[False].clicked()
        self.assertTrue(spin(lambda: not view.radio.settings["duty_cycle"] and view.can_send))
        pause(0.6)

    def ready(self, *results):
        self.node("LoStik", "accepted", *results)
        self.node("Dragino", "accepted", *results)
        views = self.open()
        self.assertTrue(spin(lambda: all(v.radio.ready for v in views)))
        for view in views:
            self.app.tabs.buttons[view.radio.name].clicked()
            self.commission(view)
            self.free(view)
        self.app.tabs.buttons["LoStik"].clicked()
        return views

    def send(self, view):
        view.send_button.clicked()
        self.assertTrue(view.radio.on_air)
        self.assertFalse(view.send_button.get_sensitive())
        self.assertTrue(spin(lambda: not view.radio.on_air))
        return view.radio

    def test_everything_on_send(self):
        one, other = self.ready("ack", "data", "none")
        self.page(one, "send")
        one.rate.buttons["SF9BW125"].clicked()
        one.channel.buttons[867500000].clicked()
        minus, _, plus = one.power.get_children()
        minus.clicked()                                  # Auto, then the highest
        self.assertEqual(one.power.value, 14)
        for _ in range(4):
            minus.clicked()
        one.port.get_children()[2].clicked()
        self.type(one, one.payload, "0A0B0C")
        one.close_keypad()
        one.confirmed.set_active(True)
        one.link_check.set_active(True)
        r = self.send(one)
        self.assertEqual([r.uplink[k] for k in ("data_rate", "frequency_hz", "power_dbm", "port", "payload", "confirmed")],
                         ["SF9BW125", 867500000, 10, 2, "0A0B0C", True])
        self.assertEqual((r.note, r.check["gateways"]), ("acknowledged", 3))
        self.assertIn("3 gateway(s), margin 12 dB", one.last.get_text())
        self.shot("send")
        self.assertIsNone(other.radio.uplink)            # only the radio on the screen

        for view in (one, other):
            pause(0.6)
        self.assertTrue(one.both_button.get_sensitive())
        one.both_button.clicked()
        self.assertTrue(spin(lambda: not one.radio.on_air and not other.radio.on_air))
        for r in (one.radio, other.radio):
            self.assertEqual((r.uplink["frequency_hz"], r.uplink["payload"]), (867500000, "0A0B0C"))
        self.assertIn("port 10: 0164", one.last.get_text())
        self.page(one, "log")
        self.shot("log")

        one.confirmed.set_active(False)
        one.link_check.set_active(False)
        for choice in (one.rate, one.channel):
            choice.buttons[None].clicked()
        self.assertEqual(one.message(), {"payload": "0A0B0C", "port": 2, "power_dbm": 10})
        r = self.send(one)
        self.assertEqual(r.note, "sent, no answer")
        self.type(one, one.payload, "0A0")               # half a byte is not sent
        one.send_button.clicked()
        self.assertFalse(one.radio.on_air)
        self.assertIn("half a byte", one.note.get_text())

    def test_settings(self):
        one, _ = self.ready("none")
        self.page(one, "settings")
        self.shot("settings")
        self.assertIn("duty cycle", self.questions[0])
        self.assertTrue(one.warning.get_visible())
        self.assertFalse(one.region.get_visible())       # this node cannot change it
        one.adr.buttons[False].clicked()
        self.assertTrue(spin(lambda: one.radio.settings["adr"] is False))
        one.default_rate.buttons["SF10BW125"].clicked()
        self.assertTrue(spin(lambda: one.radio.settings.get("data_rate") == "SF10BW125"))
        one.default_power.get_children()[0].clicked()
        one.default_power.get_children()[0].clicked()
        wanted = one.default_power.value
        self.assertTrue(spin(lambda: one.radio.settings.get("power_dbm") in (wanted, wanted - 1)))
        r = self.send(one)
        self.assertEqual(r.uplink["data_rate"], "SF10BW125")
        one.join_button.clicked()
        self.assertTrue(spin(lambda: one.radio.note == "joined" and not one.radio.busy))
        self.assertIn("Join again", self.questions[-1])
        self.yes = False
        one.duty_cycle.buttons[True].clicked()           # on needs no question
        self.assertTrue(spin(lambda: one.radio.settings["duty_cycle"]))
        one.duty_cycle.buttons[False].clicked()
        pause(0.3)
        self.assertTrue(one.radio.settings["duty_cycle"])
        self.assertTrue(one.duty_cycle.buttons[True].get_active())

    def test_duty_cycle_waits(self):
        one, _ = self.ready("none")
        one.duty_cycle.buttons[True].clicked()
        self.assertTrue(spin(lambda: one.radio.settings["duty_cycle"]))
        if one.radio.wait:
            pause(one.radio.wait + 0.6)
        self.send(one)
        pause(0.6)
        self.assertGreater(one.radio.wait, 1)
        self.assertFalse(one.send_button.get_sensitive())
        self.assertIn("Wait", one.send_button.get_label())
        self.assertFalse(one.both_button.get_sensitive())

    def test_connection(self):
        self.node("LoStik")
        one, other = self.open()
        self.assertTrue(spin(lambda: one.radio.ready))
        self.assertIn("not running", other.headline.get_text())
        self.assertFalse(other.send_button.get_sensitive())
        self.shot("no-connection")
        one.link_button.clicked()                        # makes room for another program
        self.assertEqual(one.link_button.get_label(), "Connect")
        pause(0.3)
        link = node_mapper.Link(self.path("LoStik"))
        self.assertIsNotNone(link.greet())
        one.link_button.clicked()
        self.assertTrue(spin(lambda: "in use" in one.headline.get_text()))
        link.close()
        self.assertTrue(spin(lambda: one.radio.ready))   # by itself
        self.nodes["LoStik"].terminate()
        self.assertTrue(spin(lambda: one.radio.socket is None))
        self.nodes["LoStik"].wait(5)
        self.node("LoStik")
        self.node("Dragino")                             # and after a start of the node
        self.assertTrue(spin(lambda: one.radio.ready and other.radio.ready))

    def test_shows_the_euis_of_a_node_with_keys(self):
        one, _ = self.ready()
        self.app.close()
        one, _ = self.open()                             # as after a new start of the program
        self.assertTrue(spin(lambda: one.radio.ready))
        self.page(one, "keys")
        self.assertEqual((one.dev_eui.get_text(), one.join_eui.get_text()), (DEV_EUI, JOIN_EUI))
        self.assertFalse(one.store_button.get_sensitive())       # without a new AppKey
        self.shot("euis")


if __name__ == "__main__":
    unittest.main(verbosity=2)
