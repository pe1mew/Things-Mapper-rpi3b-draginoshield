#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Additional permission: see license.md (GPLv3 section 7)
"""Plays the mapper against a node on the Things Mapper node interface 0.3.

  node_mapper.py demo [-n COUNT] [-i SECONDS] [-r SF7BW125] [-p DBM] [-c] [--channels]
                                     send uplinks and show what the node reports
  node_mapper.py check [--transmit]  verify the node against the contract
  node_mapper.py commission          give the node its keys, wait for the join
  node_mapper.py watch               only show what the node reports

demo and check --transmit use the radio; check alone does not. Works with every node program
that offers the interface on a local socket: name it with --socket, or with --dragino.
"""
import argparse
import collections
import getpass
import json
import re
import socket
import sys
import time

import contract

VERSION = "0.3"
SECRET = re.compile(r"(?<![0-9A-Fa-f])[0-9A-Fa-f]{32}(?![0-9A-Fa-f])")
now = time.monotonic


class Gone(Exception):
    """The node closed the connection."""


class Link:
    """One connection. Every line from the node is checked against the schema."""

    def __init__(self, path, show=None):
        self.socket = socket.socket(socket.AF_UNIX)
        self.socket.connect(path)
        self.show = show
        self.buffer = b""
        self.number = 0
        self.queue = collections.deque()
        self.faults = []
        self.count = 0
        self.said = now()

    def close(self):
        self.socket.close()

    def raw(self, data):
        self.socket.sendall(data)
        self.said = now()

    def tell(self, kind, **members):
        """Returns the number of the request."""
        message = {"type": kind}
        if kind == "hello":
            message["version"] = VERSION
        else:
            self.number += 1
            message["id"] = self.number
        message.update(members)
        if self.show:
            shown = {k: "(hidden)" if k.endswith("_key") else v for k, v in message.items()}
            self.show(">", shown, None)
        self.raw(json.dumps(message, separators=(",", ":")).encode() + b"\n")
        return message.get("id")

    def next(self, timeout):
        """The next message, or None after the timeout. Says hello every 25 s meanwhile."""
        end = now() + timeout
        while not self.queue:
            if now() - self.said > 25:
                self.tell("hello")
            left = min(end, self.said + 25.1) - now()
            if end <= now():
                return None
            self.socket.settimeout(max(left, 0.01))
            try:
                data = self.socket.recv(65536)
            except socket.timeout:
                continue
            except ConnectionResetError:
                raise Gone from None
            if not data:
                raise Gone
            self.buffer += data
            *lines, self.buffer = self.buffer.split(b"\n")
            for line in lines:
                self.take(line)
        return self.queue.popleft()

    def take(self, line):
        arrived = now()
        if not line.startswith(b"{"):
            return
        self.count += 1
        if len(line) + 1 > 2048:
            self.faults.append("a line is longer than 2048 bytes")
        try:
            message = json.loads(line)
        except ValueError:
            self.faults.append("a line is no JSON")
            return
        self.faults += [f"{message.get('type')}: {e}" for e in contract.check(message, "node")]
        # A payload may look like a key, everything else may not
        rest = {k: v for k, v in message.items() if k != "payload"}
        if SECRET.search(json.dumps(rest)):
            self.faults.append(f"{message.get('type')} holds something that looks like a key")
        if self.show:
            self.show("<", message, arrived)
        message["_arrived"] = arrived
        self.queue.append(message)

    def until(self, wanted, timeout):
        """All messages up to the first for which wanted(message) is true; None as last when it did not come."""
        end, seen = now() + timeout, []
        while True:
            message = self.next(max(end - now(), 0))
            seen.append(message)
            if message is None or wanted(message):
                return seen

    def greet(self, timeout=2):
        """hello, state and settings, or None."""
        self.tell("hello")
        return self.triple(timeout)

    def triple(self, timeout=2):
        seen = self.until(lambda m: m["type"] == "settings", timeout)
        if seen[-1] is None:
            return None
        by_type = {m["type"]: m for m in seen}
        return tuple(by_type.get(t) for t in ("hello", "state", "settings"))

    def answer(self, number, kinds, timeout=2):
        """The answer to one request; what comes before it is dropped."""
        return self.until(lambda m: m.get("id") == number and m["type"] in kinds, timeout)[-1]


def show_line(direction, message, arrived):
    print(time.strftime("%H:%M:%S"), direction, json.dumps(message, separators=(",", ":")), flush=True)


# --- demo -------------------------------------------------------------------------------------------

def introduce(link):
    greeting = link.greet(10)
    if not greeting:
        sys.exit("The node does not answer.")
    hello, state, settings = greeting
    if hello["version"] != VERSION:
        sys.exit(f"The node speaks version {hello['version']}, this program {VERSION}.")
    print(f"Node      {hello.get('dev_eui', 'without a DevEUI')}, {hello.get('region', 'no region')}")
    print(f"Program   {hello.get('program', '?')}; {hello.get('stack', '?')}; {hello.get('radio', '?')}")
    print(f"Can       {', '.join(hello['can'])}")
    print(f"Session   {state['join']}, {'keys present' if settings['keys'] else 'no keys'}")
    return hello, state, settings


def wait_for_join(link, state, timeout):
    if state["join"] == "joined":
        return state
    print("Waiting for the join ...", flush=True)
    seen = link.until(lambda m: m["type"] == "state" and m["join"] == "joined", timeout)
    tries = sum(1 for m in seen if m and m["type"] == "sent" and m["kind"] == "join")
    if seen[-1] is None:
        sys.exit(f"Not joined after {timeout} s and {tries} join request(s). "
                 "Check the registration on the network server and the antenna.")
    print(f"Joined as {seen[-1]['dev_addr']}")
    return seen[-1]


def demo(link, options):
    hello, state, settings = introduce(link)
    if "send" not in hello["can"]:
        sys.exit("This node sends by itself: use watch.")
    if not settings["keys"]:
        sys.exit("The node has no keys yet: run  node_mapper.py commission  first.")
    if settings.get("adr"):                      # contract 5.3: off for a drive test
        link.answer(link.tell("configure", adr=False), ("settings", "refused"))
    state = wait_for_join(link, state, 180)
    members = {"port": 1, "payload": "00"}
    for name, value, ability in (("data_rate", options.rate, "data_rate"), ("power_dbm", options.power, "power"),
                                 ("confirmed", options.confirmed or None, "confirmed")):
        if value is not None:
            if ability not in hello["can"]:
                sys.exit(f"This node cannot do {ability}.")
            members[name] = value

    channels = state.get("frequencies_hz", []) if options.channels else []
    if options.channels and not channels:
        sys.exit("This node cannot do frequency.")
    count = len(channels) or options.count
    print("\nUplink  Time      Rate       MHz    dBm  Airtime  Outcome")
    results = collections.Counter()
    for i in range(count):
        started = now()
        if channels:
            members["frequency_hz"] = channels[i]
        outcome = uplink(link, members)
        results[outcome] += 1
        if i + 1 < count:
            link.until(lambda m: False, max(options.interval - (now() - started), 0))
    print("\n" + ", ".join(f"{n} {what}" for what, n in results.items()))
    if results["no answer"]:
        print("No answer does not mean not heard: only the network server can tell that.")


def uplink(link, members):
    """Send one, print it, return the outcome. Waits when the radio rules ask for that."""
    while True:
        number = link.tell("send", **members)
        reply = link.answer(number, ("sent", "refused"), 30)
        if reply is None:
            print("        no report within 30 s")
            return "unknown"
        if reply["type"] == "sent":
            break
        if reply["reason"] in ("limit", "busy") and reply.get("wait_ms", 1e9) < 900000:
            print(f"        {reply['reason']}: waiting {reply['wait_ms'] / 1000:.0f} s", flush=True)
            link.until(lambda m: False, reply["wait_ms"] / 1000 + 0.2)
            continue
        print(f"        refused: {reply['reason']} {reply.get('text', '')}")
        return "refused"
    sent = time.strftime("%H:%M:%S", time.localtime(time.time() - (now() - reply["_arrived"]) - reply["age_ms"] / 1000))
    print(f"{reply['fcnt']:6}  {sent}  {reply['data_rate']:9}  "
          f"{reply['frequency_hz'] / 1e6 if 'frequency_hz' in reply else '?':<5}  {reply.get('power_dbm', '?'):>3}  "
          f"{reply['airtime_ms']:4} ms  ", end="", flush=True)
    outcome = "no answer"
    for m in link.until(lambda m: m["type"] == "state" and not m["busy"], 30):
        if m and m["type"] == "received" and m.get("fcnt_up") == reply["fcnt"]:
            outcome = "heard"
            what = "acknowledged" if m.get("ack") else "answered"
            print(f"heard: {what}, {m.get('rssi_dbm', '?')} dBm, SNR {m.get('snr_db', '?')} dB"
                  + (f", port {m['port']}: {m['payload']}" if "payload" in m else ""), end="")
    print(outcome if outcome == "no answer" else "", flush=True)
    return outcome


def commission(link, options):
    hello, state, settings = introduce(link)
    if "commission" not in hello["can"]:
        sys.exit("This node is not set up through the mapper.")
    print("\nRegister the device on the network server first, for Europe 863-870 MHz"
          + (" and\nwith the DevEUI above. " if "dev_eui" in hello else ". ") + "The keys go to the node only.\n"
          "Keys that are in the node now cannot be read back and will be replaced.\n")
    if settings["keys"] and input("The node has keys already. Replace them? (yes/no) ") != "yes":
        return
    members = {}
    if "dev_eui" not in hello:
        members["dev_eui"] = input("DevEUI (16 digits): ")
    members["join_eui"] = input("JoinEUI (16 digits): ")
    members["app_key"] = getpass.getpass("AppKey (32 digits, not shown): ")
    if options.nwk_key:
        members["nwk_key"] = getpass.getpass("NwkKey (32 digits, not shown): ")
    number = link.tell("commission", **{k: "".join(v.split()).upper() for k, v in members.items()})
    del members
    reply = link.answer(number, ("settings", "refused"), 10)
    if reply is None or reply["type"] == "refused":
        sys.exit("Refused: " + (reply or {}).get("text", "no answer"))
    print("Stored.")
    wait_for_join(link, {"join": "not_joined"}, 180)


def watch(link, _):
    link.show = show_line
    link.tell("hello")
    while True:
        link.next(3600)


# --- check ------------------------------------------------------------------------------------------

class Checks:
    def __init__(self, path):
        self.path = path
        self.failed = self.passed = self.skipped = 0

    def result(self, name, ok, detail=""):
        self.passed += bool(ok)
        self.failed += not ok
        print(("PASS  " if ok else "FAIL  ") + name + (f"  ({detail})" if detail and not ok else ""), flush=True)
        return ok

    def skip(self, name, why):
        self.skipped += 1
        print(f"SKIP  {name}  ({why})", flush=True)

    def refused(self, link, name, reason, kind, **members):
        number = link.tell(kind, **members)
        reply = link.answer(number, ("refused", "settings", "sent"), 5)
        got = "no answer" if reply is None else reply.get("reason", reply["type"])
        self.result(name, got == reason, f"got {got}, expected {reason}")


def alive(link):
    return link.greet() is not None


def check(path, transmit):
    c = Checks(path)
    link = Link(path)
    started = now()
    greeting = link.greet()
    if not c.result("5.1  hello is answered with hello, state and settings within 2 s",
                    greeting and all(greeting), "no complete answer"):
        return 1
    hello, state, settings = greeting
    print(f"      {hello.get('program')}, {hello.get('stack')}, {hello.get('radio')}: {state['join']}, "
          f"{(now() - started) * 1000:.0f} ms")
    c.result("4    interface version is " + VERSION, hello["version"] == VERSION, hello["version"])
    can, settable = hello["can"], hello.get("settable", [])
    rates = hello.get("data_rates", [])

    # Lines, section 3
    ours = VERSION.encode()
    link.raw(b'{"type":"hello","version":"%s"}\r\n' % ours)
    c.result("3    a carriage return before the line feed is ignored", link.triple())
    for byte in b'{"version":"%s","type":"hello"}\n' % ours:
        link.raw(bytes([byte]))
        time.sleep(0.002)
    c.result("3    a line in single bytes, members in another order", link.triple())
    link.raw(b'{"type":"hello","version":"%s"}\n' % ours * 2)
    c.result("3    two lines at once are both answered", link.triple() and link.triple())
    link.raw(b'{"type":"x_unknown","id":1}\n{"type":"hello","version":"%s","x_more":[1,{"a":null}]}\n' % ours)
    seen = link.until(lambda m: m["type"] == "settings", 2)
    c.result("3    unknown types and members are ignored", seen[-1] and seen[0]["type"] == "hello")
    link.raw(b'{"type":"hello","version":"9.7"}\n')
    c.result("5.1  another version of the mapper is answered too", link.triple())
    link.raw(b'{"type":"hello","version":"%s","x":"' % ours + b"a" * 5000 + b'"}\n')
    link.tell("hello")
    seen = link.until(lambda m: False, 0.5)
    c.result("3    a line that is too long is dropped as a whole",
             sum(1 for m in seen if m and m["type"] == "hello") == 1)
    broken = {"text": b"hello?", "cut off": b'{"type":"hel', "a list": b"[1,2]", "no UTF-8": b'{"type":"\xff\xfe"}',
              "a number": b"12", "no type": b'{"id":5}', "deep nesting": b"[" * 1000,
              "send without id": b'{"type":"send","port":1,"payload":"00"}',
              "send without port": b'{"type":"send","id":3,"payload":"00"}',
              "send without content": b'{"type":"send","id":4,"port":1}'}
    for name, line in broken.items():
        link.raw(line + b"\n")
        seen = link.until(lambda m: m["type"] == "refused", 2)
        c.result(f"5.4  unreadable: {name}", seen[-1] and seen[-1]["reason"] == "unreadable",
                 seen[-1] and seen[-1]["reason"] or "no answer")
    c.result("8.9  the node has survived all of it", alive(link))

    # What the node does not have, section 5.4
    if "send" in can:
        plain = {"port": 1, "payload": "00"}
        for name, members in {
            "an unknown data rate": {"data_rate": "SF5BW125"}, "a data rate as a number": {"data_rate": 5},
            "a payload that is not hexadecimal": {"payload": "0G"}, "half a byte": {"payload": "000"},
            "port 0": {"port": 0}, "port 224": {"port": 224}, "a payload of 243 bytes": {"payload": "00" * 243},
        }.items():
            c.refused(link, f"5.4  not possible: {name}", "not_possible", "send", **{**plain, **members})
        if "power" in can:
            for power in hello["power_min_dbm"] - 1, hello["power_max_dbm"] + 1:
                c.refused(link, f"5.4  not possible: {power} dBm", "not_possible", "send", **plain, power_dbm=power)
        if "link_check" not in can:
            c.refused(link, "4    link check is not offered and refused", "not_possible", "send", **plain, link_check=True)
        if "own_position" not in can:
            c.refused(link, "4    own position is not offered and refused", "not_possible", "send", own_position=True)
        if "frequency" not in can:
            c.refused(link, "4    the channel choice is not offered and refused", "not_possible", "send", **plain,
                      frequency_hz=868100000)
        elif state["join"] == "joined":
            c.result("5.2  state lists the channels", state.get("frequencies_hz"), str(state))
            for name, value in {"outside the list": 868000000, "as text": "868100000", "beyond 32 bits": 2 ** 33}.items():
                c.refused(link, f"5.13 not possible: a channel {name}", "not_possible", "send", **plain, frequency_hz=value)
        if state["join"] == "not_joined":
            c.refused(link, "5.4  send without a session", "not_joined", "send", **plain)
    if "join" in can and not settings["keys"]:
        c.refused(link, "5.4  join without keys", "no_keys", "join")
    if "commission" in can:
        c.refused(link, "5.8  commission with a key that is too short", "not_possible", "commission",
                  join_eui="0" * 16, app_key="00")
        number = link.tell("commission", join_eui="0" * 16)
        reply = link.answer(number, ("refused", "settings"))
        c.result("5.8  commission without a key", reply and reply.get("reason") == "unreadable")

    # Settings, sections 5.9 to 5.12
    def configure(**members):
        return link.answer(link.tell("configure", **members), ("settings", "refused"))

    def values(s):
        return {k: s.get(k) for k in ("adr", "data_rate", "power_dbm", "duty_cycle")}

    changes = {"adr": lambda: not settings.get("adr"),
               "data_rate": lambda: next(r for r in rates if r != settings.get("data_rate")),
               "power_dbm": lambda: hello["power_min_dbm"] if settings.get("power_dbm") != hello["power_min_dbm"]
               else hello["power_max_dbm"]}
    try:
        for name, other in changes.items():
            if name not in settable:
                c.refused(link, f"5.9  {name} is not settable and refused", "not_possible", "configure",
                          **{name: other() if name != "data_rate" or rates else "SF7BW125"})
                continue
            value = other()
            reply = configure(**{name: value})
            wanted = {**values(settings), name: value}
            c.result(f"5.9  configure {name}: only that changes", reply and values(reply) == wanted, str(reply))
            configure(**{name: settings[name]})
        if "region" not in settable:
            c.refused(link, "5.9  region is not settable and refused", "not_possible", "configure", region="XX999")
        if "adr" in settable:
            reply = configure(adr=not settings["adr"], data_rate="SF5BW125")
            after = link.greet()
            c.result("5.9  one impossible setting: nothing changes",
                     reply and reply["type"] == "refused" and after and values(after[2]) == values(settings))
        if "duty_cycle" in settable:
            reply = configure(duty_cycle=False)
            after = link.greet()
            c.result("5.12 duty cycle limit off, and state says so",
                     reply and reply.get("duty_cycle") is False and after and after[1].get("duty_cycle") is False)
            link.close()
            time.sleep(0.3)
            faults, count = link.faults, link.count
            link = Link(path)
            link.faults, link.count = faults, count
            after = link.greet()
            c.result("5.12 limit on again when the mapper is gone", after and after[2].get("duty_cycle") is True)
    finally:
        restore = {k: settings[k] for k in ("adr", "data_rate", "power_dbm") if k in settable and k in settings}
        if restore:
            configure(**restore)
    after = link.greet()
    c.result("5.9  the settings are as before", after and values(after[2]) == {**values(settings), "duty_cycle": after[2].get("duty_cycle")})

    second = Link(path)
    try:
        second.tell("hello")
        message = second.next(2)
        closed = False
    except (Gone, BrokenPipeError):
        message, closed = None, True
    second.close()
    c.result("2    a second mapper is turned away at once", closed, "answered" if message else "left open")
    c.result("2    the first one stays connected", alive(link))

    if not transmit:
        c.skip("6    uplinks", "needs --transmit")
    elif "send" not in can or link.greet()[1]["join"] != "joined":
        c.result("6    uplinks: the node is joined", False, "not joined")
    else:
        check_uplinks(c, link, hello, rates)

    c.result(f"3    all {link.count} lines fit the schema and hold no key", not link.faults,
             "; ".join(sorted(set(link.faults))[:5]))
    link.close()
    print(f"\n{c.passed} passed, {c.failed} failed, {c.skipped} skipped")
    return 1 if c.failed else 0


def check_uplinks(c, link, hello, rates):
    def send(**members):
        """(sent, received, last state), after waiting for the radio rules."""
        while True:
            asked = now()
            number = link.tell("send", **members)
            reply = link.answer(number, ("sent", "refused"), 30)
            if reply and reply["type"] == "refused" and reply["reason"] in ("limit", "busy") and "wait_ms" in reply:
                link.until(lambda m: False, reply["wait_ms"] / 1000 + 0.2)
                continue
            if not reply or reply["type"] != "sent":
                return asked, reply, None, None
            seen = link.until(lambda m: m["type"] == "state" and not m["busy"], 30)
            got = next((m for m in seen if m and m["type"] == "received"), None)
            return asked, reply, got, seen[-1]

    fast = rates[-1] if "data_rate" in hello["can"] else None
    options = {"data_rate": fast} if fast else {}
    asked, sent, _, state = send(port=1, payload="00", **options)
    if not c.result("6    an uplink of one byte is sent and closed by state", sent and sent["type"] == "sent" and state,
                    str(sent)):
        return
    end = sent["_arrived"] - sent["age_ms"] / 1000
    start = end - sent["airtime_ms"] / 1000
    c.result("6    the transmission started within 1 s", -0.05 <= start - asked <= 1, f"{start - asked:.2f} s")
    c.result("5.5  sent repeats port and payload", (sent.get("port"), sent.get("payload")) == (1, "00"))
    if fast == "SF7BW125":
        c.result("5.5  airtime of one byte at SF7 is 46 ms", sent["airtime_ms"] == 46, f"{sent['airtime_ms']} ms")
        c.result("5.5  the data rate asked for was used", sent["data_rate"] == fast)
    first = sent["fcnt"]

    if "power" in hello["can"]:
        low = hello["power_min_dbm"]
        _, sent, _, _ = send(port=2, payload="0102030405060708090A0B", power_dbm=low, **options)
        c.result("5.5  power, port and 11 bytes as asked", sent and sent["type"] == "sent" and
                 (sent.get("power_dbm"), sent["port"], sent["payload"]) == (low, 2, "0102030405060708090A0B"), str(sent))
        c.result("5.5  the frame counter goes up by one", sent and sent.get("fcnt") == first + 1)

    if "frequency" in hello["can"]:
        channels = state.get("frequencies_hz") or [None]
        _, sent, got, after = send(port=1, payload="00", frequency_hz=channels[-1], **options)
        c.result("5.13 an uplink on a chosen channel, sent once", sent and sent["type"] == "sent" and
                 sent.get("frequency_hz") == channels[-1] and sent.get("transmissions", 1) == 1, str(sent))
        c.result("5.2  the channels are only in state itself", sent and "frequencies_hz" not in sent.get("state", {}))
        if got:
            c.skip("5.13 the channels are as before", "the network answered and may have changed them")
        else:
            c.result("5.13 the channels are as before", after and after.get("frequencies_hz") == channels, str(after))

    options["confirmed"] = "confirmed" in hello["can"]
    if options["confirmed"]:
        link.until(lambda m: False, link.greet()[1].get("wait_ms", 0) / 1000 + 0.2)
        number = link.tell("send", port=1, payload="00", **options)
        second = link.tell("send", port=1, payload="00", **options)
        seen = link.until(lambda m: m["type"] == "state" and not m["busy"] or m["type"] == "refused"
                          and m.get("id") == number, 40)
        busy = next((m for m in seen if m and m.get("id") == second), None)
        if any(m and m["type"] == "refused" and m.get("id") == number for m in seen):
            c.skip("5.4  a second request during an uplink", "the first was refused by the radio rules")
        else:
            c.result("5.4  a second request during an uplink is refused as busy",
                     busy and busy.get("reason") == "busy", str(busy))
            got = next((m for m in seen if m and m["type"] == "received"), None)
            if got:
                c.result("5.6  the acknowledgement is reported with ack and signal", got.get("ack") is True and
                         ("snr" not in hello["can"] or "snr_db" in got), str(got))
            else:
                c.skip("5.6  acknowledgement", "no answer from the network; not a fault of the node")

    if "link_check" in hello["can"]:
        options.pop("confirmed")
        for _ in range(2):                       # once more after waiting for the radio rules
            link.tell("send", port=1, payload="00", link_check=True, **options)
            seen = link.until(lambda m: m["type"] == "state" and not m["busy"] or m["type"] == "refused", 40)
            if not seen[-1] or seen[-1].get("reason") != "limit":
                break
            link.until(lambda m: False, seen[-1].get("wait_ms", 0) / 1000 + 0.2)
        kinds = [m and m["type"] for m in seen]
        if kinds == ["sent", "state"]:
            c.skip("5.7  link check", "no answer from the network; not a fault of the node")
        else:
            c.result("5.7  the answer to a link check follows received",
                     kinds == ["sent", "received", "link_check", "state"] and seen[2]["fcnt_up"] == seen[0]["fcnt"], str(kinds))


def main():
    parser = argparse.ArgumentParser(description="Plays the mapper against a node on the node interface " + VERSION)
    parser.add_argument("--socket", default="/run/things-mapper-node/node.sock", help="default: that of the LoStik")
    parser.add_argument("--dragino", dest="socket", action="store_const",
                        const="/run/things-mapper-node-dragino/node.sock", help="the node program of the Dragino HAT")
    commands = parser.add_subparsers(dest="command", required=True)
    p = commands.add_parser("demo", help="send uplinks and show the reports (uses the radio)")
    p.add_argument("-n", "--count", type=int, default=5)
    p.add_argument("-i", "--interval", type=float, default=20, help="seconds between uplinks")
    p.add_argument("-r", "--rate", help="such as SF7BW125")
    p.add_argument("-p", "--power", type=float, help="dBm")
    p.add_argument("-c", "--confirmed", action="store_true",
                   help="ask for an acknowledgement; The Things Network allows 10 downlinks a day")
    p.add_argument("--channels", action="store_true", help="one uplink on each channel, instead of -n")
    p = commands.add_parser("check", help="verify the node against the contract")
    p.add_argument("--transmit", action="store_true", help="also send four or five uplinks")
    p = commands.add_parser("commission", help="give the node its keys")
    p.add_argument("--nwk-key", action="store_true", help="ask for a NwkKey too, for a device registered as LoRaWAN 1.1")
    commands.add_parser("watch", help="only show what the node reports")
    options = parser.parse_args()
    try:
        if options.command == "check":
            return check(options.socket, options.transmit)
        link = Link(options.socket)
        return {"demo": demo, "commission": commission, "watch": watch}[options.command](link, options)
    except (FileNotFoundError, ConnectionRefusedError):
        sys.exit(f"No node on {options.socket}: is the node program running?")
    except PermissionError:
        sys.exit(f"No access to {options.socket}: is this user in the group things-mapper?")
    except Gone:
        sys.exit("The node closed the connection: is another mapper connected?")
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
