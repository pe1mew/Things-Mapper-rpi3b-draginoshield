# SPDX-License-Identifier: GPL-3.0-only
# Additional permission: see license.md (GPLv3 section 7)
"""One radio behind the node interface, without a screen: used by radio_gui.py.

Never blocks for long: the owner watches `socket` and calls readable(), and calls tick() about
twice a second.
"""
import collections
import json
import socket
import time

import contract

VERSION = "0.3"
RETRY = 3                       # seconds between attempts to connect
HELLO = 25                      # the node drops a mapper that says nothing for 90 s
REASONS = {
    "busy": "the radio is busy", "not_joined": "not joined to the network", "no_keys": "no keys yet",
    "no_position": "no valid position", "limit": "duty cycle", "not_possible": "not possible",
    "radio": "the radio does not answer", "unreadable": "the node could not read the request",
}
now = time.monotonic


def mhz(hz):
    return f"{hz / 1e6:.4f}".rstrip("0").rstrip(".") + " MHz"


class Radio:
    def __init__(self, name, path):
        self.name, self.path = name, path
        self.wanted = True              # False after disconnect()
        self.socket = None
        self.problem = ""               # why there is no connection
        self.lines = collections.deque(maxlen=400)      # the log, for people
        self.changed = lambda: None
        self.retry_at = 0
        self.forget()

    def forget(self):
        self.hello = self.state = self.settings = None
        self.buffer, self.number, self.said = b"", 0, 0
        self.asked = {}                 # number of a request: its type
        self.on_air = False             # from send until the receive windows are closed
        self.wait_until = 0
        self.uplink = self.answer = self.check = None    # of the last uplink
        self.note = ""                  # outcome of the last request

    # --- connection

    def connect(self):
        self.wanted, self.retry_at = True, 0
        self.tick()

    def disconnect(self):
        self.wanted = False
        self.drop("disconnected")

    def drop(self, why):
        if self.socket:
            self.socket.close()
            self.log(f"connection closed: {why}")
        self.socket = None
        self.forget()
        self.problem, self.retry_at = why, now() + RETRY
        self.changed()

    def tick(self):
        if self.socket:
            if now() - self.said > HELLO:
                self.tell("hello")
        elif self.wanted and now() >= self.retry_at:
            self.open()

    def open(self):
        s = socket.socket(socket.AF_UNIX)
        s.settimeout(1)
        try:
            s.connect(self.path)
        except OSError as e:
            s.close()
            self.retry_at = now() + RETRY
            why = {FileNotFoundError: "the node program is not running",
                   ConnectionRefusedError: "the node program is not running",
                   PermissionError: "no access: is this user in the group things-mapper?"}.get(type(e), str(e))
            if why != self.problem:
                self.problem = why
                self.changed()
            return
        self.forget()
        self.socket = s
        self.tell("hello")

    def tell(self, kind, **members):
        """Returns the number of the request, or None without a connection."""
        if not self.socket:
            return None
        message = {"type": kind}
        if kind == "hello":
            message["version"] = VERSION
        else:
            self.number += 1
            message["id"] = self.number
            self.asked[self.number] = kind
        message.update(members)
        self.said = now()
        try:
            self.socket.sendall(json.dumps(message, separators=(",", ":")).encode() + b"\n")
        except OSError:
            self.closed()
            return None
        return message.get("id")

    def closed(self):
        # The node allows one mapper and closes a second one at once
        self.drop("lost" if self.hello else "in use by another program")

    def readable(self):
        try:
            data = self.socket.recv(65536)
        except socket.timeout:
            return
        except OSError:
            data = b""
        if not data:
            self.closed()
            return
        *lines, self.buffer = (self.buffer + data).split(b"\n")
        for line in lines:
            if self.socket and line.startswith(b"{"):
                try:
                    self.take(json.loads(line))
                except ValueError:
                    self.log("a line that is no JSON")
        self.changed()

    # --- requests

    def send(self, **members):
        if not self.socket:
            return
        self.on_air, self.note = True, "sending ..."
        self.uplink = self.answer = self.check = None
        self.tell("send", **members)
        self.changed()

    def configure(self, **members):
        self.tell("configure", **members)

    def join(self):
        self.tell("join")

    def commission(self, **members):
        self.tell("commission", **members)

    # --- what the node reports

    def can(self, ability):
        return bool(self.hello) and ability in self.hello["can"]

    def settable(self, setting):
        return bool(self.hello) and setting in self.hello.get("settable", [])

    @property
    def ready(self):
        return bool(self.hello and self.state and self.settings)

    @property
    def joined(self):
        return self.ready and self.state["join"] == "joined"

    @property
    def busy(self):
        return self.on_air or bool(self.state and self.state["busy"])

    @property
    def wait(self):
        """Seconds until the radio rules allow an uplink."""
        return max(0.0, self.wait_until - now())

    def log(self, text, age_ms=0):
        self.lines.append(time.strftime("%H:%M:%S ", time.localtime(time.time() - age_ms / 1000)) + text)

    def take(self, m):
        kind = m.get("type")
        faults = contract.check(m, "node")
        for fault in faults:
            self.log(f"does not fit the contract: {kind}: {fault}")
        if faults:
            return
        handler = getattr(self, "on_" + str(kind), None)
        if handler:
            handler(m)

    def on_hello(self, m):
        if m["version"] != VERSION:
            self.wanted = False
            self.drop(f"the node speaks version {m['version']}, this program {VERSION}")
            return
        if not self.hello:
            self.problem = ""
            self.log("connected: " + ", ".join(m[k] for k in ("program", "stack", "radio") if k in m))
        self.hello = m

    def on_state(self, m):
        if not self.state or self.state["join"] != m["join"]:
            self.log(m["join"].replace("_", " ") + (f" as {m['dev_addr']}" if "dev_addr" in m else ""))
        self.state = m
        if "wait_ms" in m:
            self.wait_until = now() + m["wait_ms"] / 1000
        if not m["busy"] and "send" not in self.asked.values():
            if self.on_air and self.uplink and not self.answer:
                self.note = "sent, no answer"
                self.log(f"uplink {self.uplink.get('fcnt')}: no answer")
            self.on_air = False

    def on_settings(self, m):
        kind = self.asked.pop(m.get("id"), None)
        self.settings = m
        if kind:
            self.note = "keys stored, joining" if kind == "commission" else "setting stored"
            shown = [f"{k} {m[k]}" for k in ("region", "sub_band", "adr", "data_rate", "power_dbm", "duty_cycle") if k in m]
            self.log("keys stored" if kind == "commission" else "settings: " + ", ".join(shown))
        if kind == "commission":
            self.tell("hello")          # the DevEUI is only in the node's hello

    def on_refused(self, m):
        kind = self.asked.pop(m.get("id"), None)
        if kind == "send":
            self.on_air = False
        if "wait_ms" in m and m["reason"] == "limit":
            self.wait_until = now() + m["wait_ms"] / 1000
        why = REASONS.get(m["reason"], m["reason"])
        if m.get("text") and m["text"] != why:
            why += f" ({m['text']})"
        self.note = "refused: " + why
        self.log(f"{kind or 'request'} refused: {why}")

    def on_sent(self, m):
        self.asked.pop(m.get("id"), None)
        if m["kind"] == "join":
            self.note = "join request sent"
            self.log(f"join request, {m['data_rate']}", m["age_ms"])
            return
        self.uplink, self.answer, self.check, self.on_air = m, None, None, True
        self.note = "sent"
        self.log(self.describe(m), m["age_ms"])

    @staticmethod
    def describe(m):
        parts = [f"uplink {m['fcnt']}", m["data_rate"]]
        if "frequency_hz" in m:
            parts.append(mhz(m["frequency_hz"]))
        if "power_dbm" in m:
            parts.append(f"{m['power_dbm']:g} dBm")
        parts.append(f"{m['airtime_ms']} ms")
        if m.get("transmissions", 1) > 1:
            parts.append(f"sent {m['transmissions']} times")
        if "payload" in m:
            parts.append(f"port {m.get('port')}: {m['payload'] or 'empty'}")
        return ", ".join(parts)

    def on_received(self, m):
        parts = []
        if "window" in m:
            parts.append(f"window {m['window']}")
        if "rssi_dbm" in m:
            parts.append(f"RSSI {m['rssi_dbm']:g} dBm")
        if "snr_db" in m:
            parts.append(f"SNR {m['snr_db']:g} dB")
        if m["kind"] == "join":
            self.note = "joined"
            self.log(", ".join(["join accepted"] + parts), m["age_ms"])
            return
        self.answer = m
        self.note = "acknowledged" if m.get("ack") else "answered"
        if "payload" in m:
            parts.append(f"port {m.get('port')}: {m['payload'] or 'empty'}")
        if m.get("pending"):
            parts.append("more is waiting")
        self.log(", ".join([f"uplink {m['fcnt_up']} {self.note}"] + parts), m["age_ms"])

    def on_link_check(self, m):
        self.check = m
        self.log(f"link check of uplink {m['fcnt_up']}: margin {m['margin_db']} dB, {m['gateways']} gateway(s)")
