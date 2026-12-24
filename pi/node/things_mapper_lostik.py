#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Additional permission: see license.md (GPLv3 section 7)
"""Node program: connects a LoStik (RN2483) to the Things Mapper node interface 0.3.

Listens on a Unix socket for the mapper and translates to the text commands of the RN2483.
Contract: document 11 of https://github.com/pe1mew/Things-Mapper
Commands: Microchip DS40001784G, for firmware 1.0.5. EU868, class A, LoRaWAN 1.0.2.

  things_mapper_lostik.py [--port DEV] [--socket PATH] [--state FILE] [--verbose]
"""
import argparse
import collections
import json
import logging
import math
import os
import random
import re
import select
import signal
import socket
import sys
import time

import serial
from serial.tools import list_ports

VERSION = "0.3"
USB_ID = (0x1A86, 0x7523)     # the CH340 in the LoStik, which many other devices have too
PROGRAM = "things-mapper-lostik 0.2"
REGION = "EU868"
DATA_RATES = ["SF12BW125", "SF11BW125", "SF10BW125", "SF9BW125", "SF8BW125", "SF7BW125"]
MAX_PAYLOAD = [51, 51, 51, 115, 222, 222]          # bytes, by data rate
POWERS = {14: 1, 11: 2, 8: 3, 5: 4, 2: 5}          # dBm: index for "mac set pwridx"
SUB_BANDS = [(863000000, 865000000, 0.1), (865000000, 868000000, 1), (868000000, 868600000, 1),
             (868700000, 869200000, 0.1), (869400000, 869650000, 10), (869700000, 870000000, 1)]
CAN = ["send", "data_rate", "power", "frequency", "confirmed", "commission", "join", "snr"]
SETTABLE = ["adr", "data_rate", "power_dbm", "duty_cycle"]
DEFAULTS = {"adr": False, "data_rate": "SF7BW125", "power_dbm": 14}

RED, BLUE = "GPIO11", "GPIO10"                      # LEDs: on air until the windows close; an answer came
BLUE_TIME = 1              # s

MAX_LINE = 1024            # bytes from the mapper, line feed included
MAPPER_GONE = 90           # s without a line
DAY = 86400
JOIN_FRAME = 23            # bytes on air
JOIN_BACKOFF = [(3600, 100), (11 * 3600, 1000), (math.inf, 10000)]  # LoRaWAN: 1 %, 0.1 %, 0.01 %
STATUS_JOINED, STATUS_POWER, STATUS_REPEATS = 0x10, 0x1000, 0x2000
HEX = re.compile(r"[0-9A-F]*")

log = logging.getLogger("lostik")
now = time.monotonic


def airtime(dr, length):
    """Seconds on air for a frame of `length` bytes: 125 kHz, coding rate 4/5, CRC, 8 symbols preamble."""
    sf = 12 - dr
    symbol = 2 ** sf / 125000
    low = 2 if sf >= 11 else 0
    n = 8 + max(math.ceil((8 * length - 4 * sf + 28 + 16) / (4 * (sf - low))) * 5, 0)
    return (12.25 + n) * symbol


def ms(seconds):
    return max(0, round(seconds * 1000))


class RadioError(Exception):
    """The LoStik does not answer or answers something unexpected."""


class Refuse(Exception):
    def __init__(self, reason, text=None, wait=None):
        super().__init__(reason)
        self.reason, self.text, self.wait = reason, text, wait


class Stick:
    """The serial line to the RN2483: one command, one answer; some answer again later."""

    def __init__(self, port):
        self.serial = serial.Serial(port, 57600, timeout=0, write_timeout=1, exclusive=True)
        self.buffer = b""
        self.lines = collections.deque()

    def close(self):
        self.serial.close()

    def fileno(self):
        return self.serial.fileno()

    def read(self):
        """Take in what has arrived, without waiting."""
        self.buffer += self.serial.read(4096)
        *lines, self.buffer = self.buffer.split(b"\n")
        for line in lines:
            line = line.decode("ascii", "replace").strip()
            if line:
                log.debug("< %s", line)
                self.lines.append((now(), line))

    def command(self, text, timeout=1.0):
        """Once in a few thousand commands the RN2483 does not answer. Reading and setting
        are then repeated; a join or uplink never is, because it might go on air."""
        if text.split()[1] not in ("get", "set"):
            return self.once(text, timeout)
        try:
            return self.once(text, 0.4)
        except RadioError as e:
            log.info("LoStik: %s; asking again", e)
        try:
            self.once("", 0.2)                 # it may still be waiting for the end of the line
        except RadioError:
            self.wake()
        return self.once(text, 0.4)

    def wake(self):
        """The line may be stuck: only opening the port anew helps then. A break and 'U' let the
        RN2483 measure the speed again."""
        self.serial.close()
        self.serial.open()
        self.serial.send_break(0.05)
        self.serial.write(b"U")
        time.sleep(0.1)

    def once(self, text, timeout):
        log.debug("> %s", re.sub(r"(key) .*", r"\1 (hidden)", text))
        self.read()
        self.lines.clear()
        self.serial.write(text.encode() + b"\r\n")
        end = now() + timeout
        while not self.lines:
            left = end - now()
            if left <= 0 or not select.select([self], [], [], left)[0]:
                raise RadioError("no answer to: " + " ".join(text.split()[:3]))
            self.read()
        return self.lines.popleft()[1]

    def set(self, text, timeout=1.0):
        answer = self.command(text, timeout)
        if answer != "ok":
            raise RadioError(f"{answer} to: " + " ".join(text.split()[:3]))

    def number(self, text):
        answer = self.command(text)
        try:
            return int(answer)
        except ValueError:
            raise RadioError(f"{answer!r} to: {text}") from None


class Node:
    def __init__(self, port, path, state_file):
        self.fixed_port, self.path, self.state_file = port, path, state_file
        self.port = port               # where the LoStik was last
        self.usb_ports = list_ports.comports
        self.strangers = {}            # port: until when it is left alone
        self.stick = None
        self.retry_stick = 0
        self.client = None
        self.client_buffer = b""
        self.client_skip = False       # inside a line that is too long
        self.client_seen = 0
        self.greeted = False
        self.reports = collections.deque(maxlen=500)   # waiting for a mapper

        self.dev_eui = self.radio = None
        self.supply = None
        self.joined = False
        self.dev_addr = None
        self.fcnt = self.fcnt_down = None
        self.duty_cycle = True
        self.duty_applied = None
        self.channels = {}             # id: Hz, those the network has switched on
        self.defined = {}              # id: Hz, all
        self.link_adr = False          # a LinkADRReq has come since the last look
        self.rx_delay = 1
        self.busy = None               # the uplink or join under way
        self.blue_until = None         # the blue LED is on
        self.started = now()
        self.downlinks = collections.deque()
        self.next_join = None
        self.join_since = None
        self.load()

    # --- what survives a restart: settings, session address, airtime. Never a key. ---

    def load(self):
        try:
            with open(self.state_file, encoding="utf-8") as f:
                saved = json.load(f)
        except FileNotFoundError:
            saved = {}
        except ValueError:
            log.warning("%s is damaged: starting with defaults", self.state_file)
            saved = {}
        self.settings = {k: saved.get(k, v) for k, v in DEFAULTS.items()}
        self.commissioned = saved.get("commissioned")  # {"dev_eui", "join_eui"}: which keys the stick holds
        self.session = saved.get("session")            # its device address
        self.choice = saved.get("choice")              # see choose()
        self.repeats = saved.get("repeats", False)     # the network has set a number of repeats
        same_boot = saved.get("boot") == self.boot()   # the clock below is only valid within one boot
        # (end, airtime, Hz or None when the stick picked the channel)
        self.frames = [(*f, None)[:3] for f in saved.get("frames", [])] if same_boot else []

    @staticmethod
    def boot():
        with open("/proc/sys/kernel/random/boot_id", encoding="ascii") as f:
            return f.read().strip()

    def save(self):
        data = dict(self.settings, commissioned=self.commissioned, session=self.session,
                    choice=self.choice, repeats=self.repeats, boot=self.boot(), frames=self.frames)
        temporary = self.state_file + ".new"
        with open(temporary, "w", encoding="utf-8") as f:
            json.dump(data, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temporary, self.state_file)

    # --- the stick ---

    def led(self, pin, on):
        """Never during an uplink or join: the answer could be taken for the result."""
        self.stick.command(f"sys set pindig {pin} {int(on)}")
        if pin == BLUE:
            self.blue_until = now() + BLUE_TIME if on else None

    def find_stick(self):
        """Opens the LoStik and returns its version. Opening a port can restart what is behind it, so
        one with something else is left alone for a minute."""
        if self.fixed_port:
            return self.recognise(self.fixed_port)
        ports = sorted(p.device for p in self.usb_ports() if (p.vid, p.pid) == USB_ID)
        if self.port not in ports:
            self.port = None           # taken out: what comes there next can be something else
        ports.sort(key=lambda p: p != self.port)
        self.strangers = {p: t for p, t in self.strangers.items() if p in ports and t > now()}
        problem = "not found on USB"
        for port in ports:
            if port in self.strangers:
                problem = "not found on USB; no RN2483 on " + ", ".join(sorted(self.strangers))
                continue
            try:
                answer = self.recognise(port)
                self.port = port
                return answer
            except OSError as error:   # in use, or only just plugged in
                problem = f"{port}: {error}"
            except RadioError as error:
                problem = f"{port}: {error}"
                if port != self.port:
                    self.strangers[port] = now() + 60
        raise RadioError(problem)

    def recognise(self, port):
        self.stick = Stick(port)
        try:
            return self.ask_version(port)
        except (RadioError, OSError):
            self.stick.close()
            self.stick = None
            raise

    def ask_version(self, port):
        self.stick.serial.reset_input_buffer()
        try:
            answer = self.stick.command("sys get ver")
        except RadioError:
            self.stick.wake()
            answer = self.stick.command("sys get ver")
        if not answer.startswith("RN2483"):
            # The first answer can be spoiled by what another program left behind
            answer = self.stick.command("sys get ver")
        if not answer.startswith("RN2483"):
            raise RadioError(f"no RN2483 on {port}: {answer!r}")
        return answer

    def open_stick(self):
        answer = self.find_stick()
        self.radio = " ".join(answer.split()[:2])
        if self.stick.command("mac get band") != "868":
            raise RadioError("the LoStik is not set to the 868 MHz band")
        eui = self.stick.command("mac get deveui").upper()
        if eui == "0" * 16:
            eui = self.stick.command("sys get hweui").upper()
            self.stick.set("mac set deveui " + eui)
        self.dev_eui = eui
        self.led(RED, False)
        self.led(BLUE, False)
        self.stick.set("mac set ar off")       # no uplinks on its own
        self.stick.set("mac set retx 0")       # a repeat would be sent from another place
        self.stick.set("mac set linkchk 0")
        self.duty_applied = None
        self.joined = False
        status = self.status()
        if self.has_keys and status & STATUS_JOINED \
                and self.stick.command("mac get devaddr").upper() == self.session:
            self.joined, self.dev_addr = True, self.session    # still running since before
        if self.choice:
            self.release(True)                 # stopped during an uplink on a named channel
        self.read_channels()
        self.apply_duty()
        self.read_counters()
        self.supply = self.stick.number("sys get vdd")
        self.busy = None
        self.next_join = None if self.joined or not self.has_keys else now()
        log.info("%s on %s, %s", answer, self.port,
                 "session goes on" if self.joined else "not joined" if self.has_keys else "no keys")

    def lose_stick(self, error):
        log.error("LoStik: %s", error)
        if self.stick:
            self.stick.close()
        self.stick = self.blue_until = None
        self.retry_stick = now() + 3
        self.joined = False
        self.next_join = None
        operation, self.busy = self.busy, None
        if operation:
            self.report_sent(operation)        # it had been accepted for sending
        if self.greeted:
            self.write_state()

    @property
    def has_keys(self):
        """Only keys that came through this program count: the stick does not tell which it holds."""
        return bool(self.commissioned) and self.commissioned["dev_eui"] == self.dev_eui

    def status(self):
        answer = self.stick.command("mac get status")
        try:
            status = int(answer, 16)
        except ValueError:
            raise RadioError(f"{answer!r} to: mac get status") from None
        # Reading clears these two
        self.link_adr |= bool(status & (STATUS_POWER | STATUS_REPEATS))
        self.repeats |= bool(status & STATUS_REPEATS)
        return status

    def read_counters(self):
        """The stick tells the counters of the next frames."""
        if not self.joined:
            self.fcnt = self.fcnt_down = None
            return
        self.rx_delay = self.stick.number("mac get rxdelay1") / 1000     # the network sets it at the join
        up, down = self.stick.number("mac get upctr"), self.stick.number("mac get dnctr")
        self.fcnt = up - 1 if up else None
        self.fcnt_down = down - 1 if down else None

    def read_channels(self, enable=False):
        """Work out a duty cycle that is the same for every channel and keeps each sub-band's limit."""
        used, before = {}, self.channels
        self.channels = {}
        self.defined = self.read_frequencies()
        for i, frequency in self.defined.items():
            if enable and i > 2:               # from the network at the join
                self.stick.set(f"mac set ch drrange {i} 0 5")
                self.stick.set(f"mac set ch dcycle {i} 65535")
                self.stick.set(f"mac set ch status {i} on")
            elif self.stick.command(f"mac get ch status {i}") != "on":
                continue
            band = next((b for b in SUB_BANDS if b[0] <= frequency < b[1]), None)
            if band is None:
                self.stick.set(f"mac set ch status {i} off")
                continue
            self.channels[i] = frequency
            used[band] = used.get(band, 0) + 1
        # A frame blocks its channel for its airtime times this
        self.pause_factor = max((math.ceil(n * 100 / band[2]) - 1 for band, n in used.items()), default=302)
        if enable or self.channels != before:
            self.duty_applied = None

    def read_frequencies(self):
        found = {i: self.stick.number(f"mac get ch freq {i}") for i in range(16)}
        return {i: frequency for i, frequency in found.items() if frequency}

    def choose(self, channel):
        """Only this channel for one uplink. The RN2483 has one switch per channel, which the network
        uses too; release() needs to know how they were, also after a restart of this program."""
        self.choice = {"channel": channel, "on": list(self.channels), "defined": list(self.defined.items())}
        self.save()
        self.link_adr = False
        for i in self.channels:
            if i != channel:
                self.stick.set(f"mac set ch status {i} off")

    def release(self, answered):
        """Switch the other channels on again, except where the answer was a command for the channels."""
        channel, defined = self.choice["channel"], dict(self.choice["defined"])
        masked = False
        present = defined
        if answered:
            present = self.read_frequencies()
            on = {i for i in present if self.stick.command(f"mac get ch status {i}") == "on"}
            same = {i for i in present if defined.get(i) == present[i]}   # the others: NewChannelReq
            # LinkADRReq sets all switches: another channel is on, the chosen one is off, or the stick says so
            masked = bool(on & same - {channel}) or channel in same - on or self.link_adr
        if not masked:
            for i in self.choice["on"]:
                if i != channel and present.get(i) == defined[i]:
                    self.stick.set(f"mac set ch status {i} on")
        self.choice = None
        self.save()

    def apply_duty(self):
        if self.duty_applied != self.duty_cycle:
            for i in self.channels:
                self.stick.set(f"mac set ch dcycle {i} {self.pause_factor if self.duty_cycle else 0}")
            self.duty_applied = self.duty_cycle

    def wait(self):
        """Seconds until a channel is free. Each frame blocks one channel, whichever that was."""
        if not self.duty_cycle:
            return 0
        t = now()
        blocked = sorted(e for end, air, _ in self.frames if (e := end + air * self.pause_factor) > t)
        n = max(len(self.channels), 1)
        return blocked[len(blocked) - n] - t if len(blocked) >= n else 0

    def wait_on(self, *frequencies):
        """The same for the frames on these frequencies only; None means those of which it is not known."""
        if not self.duty_cycle:
            return 0
        t = now()
        return max([end + air * self.pause_factor - t for end, air, f in self.frames if f in frequencies] + [0])

    # --- uplinks and joins ---

    def start_send(self, message, payload, port, dr, power, confirmed, frequency):
        adr = self.settings["adr"] and dr is None and power is None
        self.apply_duty()
        self.stick.set("mac set adr " + ("on" if adr else "off"))
        if adr:
            dr = self.stick.number("mac get dr")
            index = self.stick.number("mac get pwridx")
            power = next((p for p, i in POWERS.items() if i == index), None)
        else:
            dr = DATA_RATES.index(self.settings["data_rate"]) if dr is None else dr
            power = self.settings["power_dbm"] if power is None else power
            self.stick.set(f"mac set dr {dr}")
            self.stick.set(f"mac set pwridx {POWERS[power]}")
        if len(payload) // 2 > MAX_PAYLOAD[dr]:
            raise Refuse("not_possible", f"payload longer than {MAX_PAYLOAD[dr]} bytes")
        if frequency:
            channel = next(i for i, f in self.channels.items() if f == frequency)
            answer = self.stick.command(f"mac get ch drrange {channel}")
            if not re.fullmatch(r"\d+ \d+", answer):
                raise RadioError(f"{answer!r} to: mac get ch drrange")
            low, high = map(int, answer.split())
            if not low <= dr <= high:
                raise Refuse("not_possible", "the channel does not allow this data rate")
        self.supply = self.stick.number("sys get vdd")
        fcnt = self.stick.number("mac get upctr")
        down = self.stick.number("mac get dnctr")
        kind = "cnf" if confirmed else "uncnf"
        if frequency:
            self.choose(channel)
        try:
            self.begin("data", message["id"], f"mac tx {kind} {port} {payload}", dr, power, adr,
                       13 + len(payload) // 2, fcnt=fcnt, down=down, port=port, payload=payload,
                       confirmed=confirmed, frequency=frequency)
        except Refuse as r:
            if frequency:
                self.release(False)
                if r.reason == "limit":
                    r.wait = self.wait_on(frequency, None)
            raise

    def start_join(self, request=None):
        """Without a request: the node joins by itself, slower and slower."""
        t = now()
        if self.join_since is None:
            self.join_since, self.join_tries = t, 0
        dr = 5 - self.join_tries % 6
        self.joined, self.dev_addr, self.session = False, None, None
        self.fcnt = self.fcnt_down = None
        self.save()
        self.apply_duty()
        self.stick.set("mac set adr off")
        self.stick.set(f"mac set dr {dr}")
        self.stick.set("mac set pwridx 1")
        self.join_tries += 1
        factor = next(f for limit, f in JOIN_BACKOFF if t - self.join_since < limit)
        self.next_join = t + max(15, airtime(dr, JOIN_FRAME) * factor) * random.uniform(1, 1.2)
        self.begin("join", request, "mac join otaa", dr, 14, False, JOIN_FRAME)

    def begin(self, kind, request, command, dr, power, adr, length, **more):
        if self.blue_until:
            self.led(BLUE, False)
        self.led(RED, True)
        answer = self.stick.command(command)
        t = now()
        if answer != "ok":
            self.led(RED, False)
            reason, text = {
                "no_free_ch": ("limit", "no free channel"),
                "silent": ("limit", "silenced by the network"),
                "busy": ("busy", None),
                "not_joined": ("not_joined", None),
                "keys_not_init": ("no_keys", None),
                "invalid_data_len": ("not_possible", "payload too long"),
                "invalid_param": ("not_possible", "refused by the RN2483"),
                "frame_counter_err_rejoin_needed": ("not_joined", "frame counter used up, joining again"),
            }.get(answer, ("radio", answer[:60]))
            if reason == "not_joined" and self.joined:     # the stick has lost its session
                self.joined, self.next_join = False, t
            if reason == "no_keys":
                self.commissioned, self.next_join = None, None
                self.save()
            raise Refuse(reason, text)
        air = airtime(dr, length)
        self.frames = [f for f in self.frames if f[0] > t - DAY] + [(t + air, air, more.get("frequency"))]
        self.save()
        self.busy = dict(more, kind=kind, id=request, client=self.client, dr=dr, power=power, adr=adr,
                         air=air, end=t + air, deadline=t + air + 30, dev_addr=self.dev_addr)
        self.busy["state"] = self.radio_state(self.busy)

    def finish(self, t, line):
        """The second answer: the receive windows are closed."""
        operation = self.busy
        words = line.split()
        answered = line == "accepted"
        if operation["kind"] == "join":
            self.report_sent(operation)
            if words[0] == "accepted":
                self.joined = True
                self.dev_addr = self.session = self.stick.command("mac get devaddr").upper()
                self.next_join = self.join_since = None
                self.repeats = False
                self.read_channels(enable=True)
                self.apply_duty()
                self.read_counters()
                self.save()
                self.downlinks.append(t)
                self.report(t, dict(type="received", kind="join", dev_addr=self.dev_addr,
                                    data_rate=None, **self.signal()))
            log.info("join: %s", line)
        else:
            up, down = self.stick.number("mac get upctr"), self.stick.number("mac get dnctr")
            confirmed = operation["confirmed"]
            if words[0] in ("mac_rx", "mac_tx_ok") or up > operation["fcnt"] or confirmed:
                self.fcnt = operation["fcnt"]
                self.report_sent(operation)
            else:
                self.answer_refused(operation, "radio", line[:100])
            # Without application data the counter shows that something came; so does an acknowledgement
            answered = words[0] == "mac_rx" or down > operation["down"] \
                or (confirmed and words[0] == "mac_tx_ok")
            if answered:
                self.fcnt_down = down - 1 if down else None
                self.downlinks.append(t)
                message = dict(type="received", kind="data", fcnt=self.fcnt_down,
                               fcnt_up=operation["fcnt"], **self.signal())
                if confirmed and words[0] != "mac_err":
                    message["ack"] = True
                if words[0] == "mac_rx" and len(words) > 2 and words[1].isdigit() and int(words[1]):
                    message.update(port=int(words[1]), payload=words[2].upper())
                self.report(t, message)
                self.status()
            if self.choice:
                self.release(answered)
            if answered:                               # the network may have changed the channels
                self.read_channels()
            log.info("uplink %s: %s", operation["fcnt"], words[0])
        self.led(RED, False)
        if answered:
            self.led(BLUE, True)
        self.busy = None
        self.apply_duty()
        self.write_state()

    def signal(self):
        """Strength of the last frame received; -128 means none."""
        found = {}
        for name, command in ("rssi_dbm", "radio get rssi"), ("snr_db", "radio get snr"):
            value = self.stick.number(command)
            if value != -128:
                found[name] = value
        return found

    # --- messages to the mapper ---

    def write(self, message):
        """Send now, or not at all."""
        if not self.client:
            return
        data = json.dumps({k: v for k, v in message.items() if v is not None},
                          separators=(",", ":")).encode() + b"\n"
        try:
            self.client.sendall(data)
        except OSError as error:
            self.drop_client(f"cannot write: {error}")

    def report(self, t, message):
        """An event at time t; kept with its time until a mapper has said hello."""
        message = dict(message, state=message.get("state") or self.radio_state())
        self.reports.append((t, message))
        self.flush_reports()

    def flush_reports(self):
        while self.client and self.greeted and self.reports:
            t, message = self.reports[0]
            self.write(dict(message, age_ms=ms(now() - t)))
            if self.client:
                self.reports.popleft()

    def report_sent(self, operation):
        o = operation
        self.report(o["end"], dict(
            type="sent", id=o["id"] if o["client"] is self.client else None, kind=o["kind"],
            dev_addr=o["dev_addr"], fcnt=o.get("fcnt"), data_rate=DATA_RATES[o["dr"]],
            airtime_ms=ms(o["air"]), frequency_hz=o.get("frequency"), power_dbm=o["power"], confirmed=o.get("confirmed"),
            port=o.get("port"), payload=o.get("payload"), state=o["state"]))

    def answer_refused(self, operation, reason, text=None):
        if operation["id"] and operation["client"] is self.client:
            self.write(dict(type="refused", id=operation["id"], reason=reason, text=text))

    def radio_state(self, operation=None):
        t = now()
        over = min(DAY, t - self.started)
        while self.downlinks and self.downlinks[0] < t - DAY:
            self.downlinks.popleft()
        o = operation or {}
        state = dict(
            join="joined" if self.joined else
                 "joining" if (operation or self.busy or {}).get("kind") == "join" else "not_joined",
            fcnt=o.get("fcnt", self.fcnt), fcnt_down=self.fcnt_down,
            adr=o.get("adr", self.settings["adr"]),
            data_rate=DATA_RATES[o["dr"]] if o else None if self.settings["adr"] else self.settings["data_rate"],
            power_dbm=o["power"] if o else None if self.settings["adr"] else self.settings["power_dbm"],
            duty_cycle=self.duty_cycle,
            airtime_ms=ms(sum(air for end, air, _ in self.frames if end > t - over)),
            downlinks=len(self.downlinks), over_s=int(over), supply_mv=self.supply)
        if self.joined:
            state["dev_addr"] = self.dev_addr
        return {k: v for k, v in state.items() if v is not None}

    def write_hello(self):
        self.write(dict(type="hello", version=VERSION, dev_eui=self.dev_eui, region=REGION, can=CAN,
                        settable=SETTABLE, data_rates=DATA_RATES, power_min_dbm=min(POWERS),
                        power_max_dbm=max(POWERS), program=PROGRAM, stack=self.radio,
                        radio="LoStik (RN2483)"))
        self.write_state()
        self.write_settings()

    def write_state(self):
        if self.greeted:
            wait = None if self.busy else ms(self.wait())
            channels = list(dict.fromkeys(self.channels.values())) if self.joined else None
            self.write(dict(self.radio_state(), type="state", busy=bool(self.busy), wait_ms=wait,
                            frequencies_hz=channels))

    def write_settings(self, request=None):
        self.write(dict(self.settings, type="settings", id=request, keys=self.has_keys, region=REGION,
                        join_eui=self.commissioned["join_eui"] if self.has_keys else None,
                        duty_cycle=self.duty_cycle))

    # --- messages from the mapper ---

    def handle(self, line):
        request = None
        try:
            try:
                message = json.loads(line.decode("utf-8"))
            except (ValueError, RecursionError):
                raise Refuse("unreadable", "no JSON") from None
            if not isinstance(message, dict) or not isinstance(message.get("type"), str):
                raise Refuse("unreadable", "no object with a type")
            kind = message["type"]
            if kind == "hello":                # whatever version it names
                self.greeted = True
                self.write_hello()
                self.flush_reports()
                return
            handler = {"send": self.on_send, "commission": self.on_commission,
                       "configure": self.on_configure, "join": self.on_join}.get(kind)
            if handler is None:
                return
            number = message.get("id")
            if type(number) is not int or number < 1:
                raise Refuse("unreadable", "id is missing or wrong")
            request = number
            self.greeted = True
            handler(message)
        except Refuse as r:
            log.info("refused: %s %s", r.reason, r.text or "")
            self.write(dict(type="refused", id=request, reason=r.reason, text=r.text,
                            wait_ms=ms(r.wait) if r.wait else None))
        except RadioError as error:
            self.write(dict(type="refused", id=request, reason="radio", text=str(error)[:100]))
            self.lose_stick(error)

    @staticmethod
    def field(message, name, kind, default=None):
        """An optional member of the right type. A boolean is no number here."""
        if name not in message:
            return default
        value = message[name]
        kinds = (int, float) if kind is float else (kind,)
        if type(value) not in kinds:
            raise Refuse("not_possible", f"{name} has the wrong type")
        return value

    def options(self, message):
        rate = self.field(message, "data_rate", str)
        if rate is not None and rate not in DATA_RATES:
            raise Refuse("not_possible", "unknown data_rate")
        power = self.field(message, "power_dbm", float)
        if power is not None:
            if not min(POWERS) <= power <= max(POWERS):
                raise Refuse("not_possible", "power_dbm out of range")
            power = max(p for p in POWERS if p <= power)
        return rate, power

    def ready(self):
        if not self.stick:
            raise Refuse("radio", "the LoStik is not connected")
        if self.busy:
            windows = 7 if self.busy["kind"] == "join" else self.rx_delay + 2
            left = self.busy["end"] + windows - now()
            raise Refuse("busy", wait=max(left, 1))

    @staticmethod
    def hexadecimal(message, name, digits):
        value = message[name]
        if not isinstance(value, str) or len(value) != digits or not HEX.fullmatch(value):
            raise Refuse("not_possible", f"{name} is not {digits} hexadecimal digits")
        return value

    def on_send(self, message):
        own = self.field(message, "own_position", bool, False)
        if own == ("payload" in message):
            raise Refuse("unreadable", "either payload or own_position")
        if own:
            raise Refuse("not_possible", "no GNSS receiver")
        if "port" not in message:
            raise Refuse("unreadable", "port is missing")
        payload, port = self.field(message, "payload", str), self.field(message, "port", int)
        if len(payload) % 2 or not HEX.fullmatch(payload):
            raise Refuse("not_possible", "payload is not hexadecimal")
        if not 1 <= port <= 223:
            raise Refuse("not_possible", "port is not 1 to 223")
        rate, power = self.options(message)
        confirmed = self.field(message, "confirmed", bool, False)
        frequency = self.field(message, "frequency_hz", int)
        if self.field(message, "link_check", bool, False):
            raise Refuse("not_possible", "no link check per uplink")
        dr = None if rate is None else DATA_RATES.index(rate)
        if dr is not None and len(payload) // 2 > MAX_PAYLOAD[dr] or len(payload) // 2 > max(MAX_PAYLOAD):
            raise Refuse("not_possible", "payload too long for the data rate")
        self.ready()
        if not self.joined:
            raise Refuse("not_joined")
        if frequency is not None:
            if frequency not in self.channels.values():
                raise Refuse("not_possible", "the network does not allow this channel now")
            if self.repeats and not confirmed:         # the RN2483 has no command to prevent them
                raise Refuse("not_possible", "the network has asked for repeats; possible after a new join")
        wait = self.wait() if frequency is None else self.wait_on(frequency)
        if wait > 0:
            raise Refuse("limit", "duty cycle", wait)
        self.start_send(message, payload, port, dr, power, confirmed, frequency)

    def on_join(self, message):
        self.ready()
        if not self.has_keys:
            raise Refuse("no_keys")
        t = now()
        if self.next_join and self.join_since is not None and self.next_join > t:
            raise Refuse("limit", "waiting time between joins", self.next_join - t)
        if self.wait() > 0:
            raise Refuse("limit", "duty cycle", self.wait())
        self.start_join(message["id"])
        self.write_state()

    def on_configure(self, message):
        rate, power = self.options(message)
        adr = self.field(message, "adr", bool)
        duty = self.field(message, "duty_cycle", bool)
        for name in ("region", "sub_band"):
            if name in message:
                raise Refuse("not_possible", f"{name} cannot be changed")
        new = {"adr": adr, "data_rate": rate, "power_dbm": power}
        self.settings.update({k: v for k, v in new.items() if v is not None})
        self.save()
        if duty is not None:
            self.set_duty(duty)
        self.write_settings(message["id"])

    def on_commission(self, message):
        for name in ("join_eui", "app_key"):
            if name not in message:
                raise Refuse("unreadable", f"{name} is missing")
        join_eui = self.hexadecimal(message, "join_eui", 16)
        app_key = self.hexadecimal(message, "app_key", 32)
        dev_eui = self.hexadecimal(message, "dev_eui", 16) if "dev_eui" in message else self.dev_eui
        if "nwk_key" in message:
            raise Refuse("not_possible", "LoRaWAN 1.1 is not possible; register as 1.0.2")
        self.ready()
        # Until all of it is stored, the stick counts as having no keys
        self.commissioned = self.session = self.dev_addr = None
        self.joined, self.next_join, self.join_since = False, None, None
        self.save()
        for name, value in ("deveui", dev_eui), ("appeui", join_eui), ("appkey", app_key):
            self.stick.set(f"mac set {name} {value}")
        self.stick.set("mac save", timeout=5)
        self.dev_eui = dev_eui
        self.commissioned = {"dev_eui": dev_eui, "join_eui": join_eui}
        self.save()
        self.read_counters()
        self.next_join = now()
        log.info("commissioned")
        self.write_settings(message["id"])

    def set_duty(self, on):
        self.duty_cycle = on
        if self.stick and not self.busy:
            self.apply_duty()

    # --- connections and the main loop ---

    def drop_client(self, why):
        log.info("mapper gone: %s", why)
        self.client.close()
        self.client = None
        self.greeted = False
        try:
            self.set_duty(True)
        except (RadioError, OSError) as error:
            self.lose_stick(error)

    def accept(self):
        client, _ = self.listener.accept()
        if self.client:
            client.close()
            log.info("a second mapper was turned away")
            return
        client.settimeout(2)
        self.client, self.client_buffer, self.client_skip = client, b"", False
        self.client_seen = now()
        log.info("mapper connected")

    def read_client(self):
        try:
            data = self.client.recv(4096)
        except OSError as error:
            return self.drop_client(str(error))
        if not data:
            return self.drop_client("closed")
        client = self.client
        self.client_buffer += data
        while b"\n" in self.client_buffer and self.client is client:
            line, self.client_buffer = self.client_buffer.split(b"\n", 1)
            self.client_seen = now()
            if self.client_skip or len(line) + 1 > MAX_LINE:
                self.client_skip = False
                log.info("a line that is too long was dropped")
            elif line.strip():
                self.handle(line)
        if len(self.client_buffer) >= MAX_LINE:
            self.client_buffer, self.client_skip = b"", True

    def read_stick(self):
        self.stick.read()
        while self.stick and self.stick.lines:
            t, line = self.stick.lines.popleft()
            if line.startswith("RN2483"):
                raise RadioError("restarted")
            if self.busy:
                self.finish(t, line)
            else:
                log.warning("unexpected from the LoStik: %s", line)

    def step(self):
        """Wait for something to do, at most a second, and do it."""
        t = now()
        if not self.stick and t >= self.retry_stick:
            try:
                self.open_stick()
                if self.greeted:
                    self.write_hello()         # the node has restarted
            except (RadioError, OSError) as error:
                self.lose_stick(error)
        try:
            if self.busy and t > self.busy["deadline"]:
                raise RadioError("no result of the transmission")
            if self.stick and not self.busy and self.blue_until and t >= self.blue_until:
                self.led(BLUE, False)
            if self.stick and not self.busy and self.next_join and t >= self.next_join \
                    and not self.joined and self.wait() <= 0:
                try:
                    self.start_join()
                    self.write_state()
                except Refuse as r:
                    log.info("join not possible now: %s", r.text or r.reason)
                    if self.next_join:
                        self.next_join = max(self.next_join, now() + 15)
        except (RadioError, OSError) as error:
            self.lose_stick(error)
        if self.client and t - self.client_seen > MAPPER_GONE:
            self.drop_client("silent")

        wait = min(1, max(0, self.blue_until - now())) if self.blue_until and not self.busy else 1
        ready = select.select([s for s in (self.listener, self.client, self.stick) if s], [], [], wait)[0]
        if self.stick in ready:
            try:
                self.read_stick()
            except (RadioError, OSError) as error:
                self.lose_stick(error)
        if self.client and self.client in ready:
            try:
                self.read_client()
            except OSError as error:
                self.lose_stick(error)
        if self.listener in ready:
            self.accept()

    def listen(self):
        if os.path.exists(self.path):
            with socket.socket(socket.AF_UNIX) as probe:
                try:
                    probe.connect(self.path)
                except ConnectionRefusedError:
                    os.unlink(self.path)       # left behind
                else:
                    raise SystemExit(f"{self.path} is in use: a node program is running already")
        self.listener = socket.socket(socket.AF_UNIX)
        old = os.umask(0o117)                  # the socket gets mode 0660
        self.listener.bind(self.path)
        os.umask(old)
        self.listener.listen(4)

    def run(self):
        self.listen()
        try:
            while True:
                self.step()
        finally:
            os.unlink(self.path)


def main():
    parser = argparse.ArgumentParser(description="Node program for a LoStik (RN2483)")
    parser.add_argument("--port", default=os.environ.get("LOSTIK_PORT"),
                        help="such as /dev/ttyUSB0; default: look for the LoStik on USB")
    parser.add_argument("--socket", default="/run/things-mapper-node/node.sock")
    parser.add_argument("--state", default="/var/lib/things-mapper-node/state.json")
    parser.add_argument("--verbose", action="store_true", help="also log the commands to the LoStik, never keys")
    options = parser.parse_args()
    logging.basicConfig(level=logging.DEBUG if options.verbose else logging.INFO, format="%(message)s")
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        Node(options.port, options.socket, options.state).run()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
