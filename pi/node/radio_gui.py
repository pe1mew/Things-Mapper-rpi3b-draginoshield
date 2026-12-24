#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Additional permission: see license.md (GPLv3 section 7)
"""Touch screen control of the LoStik and the Dragino HAT, made for 800x480.

  radio_gui.py [--fullscreen] [NAME=SOCKET ...]

Offers what each node says it can do. Holds the only connection a node allows: press Disconnect
to let another program, such as the mapper or node_mapper.py, use that radio.
"""
import argparse
import signal

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk, Pango  # noqa: E402

from radio import Radio, mhz  # noqa: E402

RADIOS = ["LoStik=/run/things-mapper-node/node.sock", "Dragino=/run/things-mapper-node-dragino/node.sock"]
HEX = "0123456789ABCDEF"
CSS = b"""
* { font-size: 15px; }
window { background: #f4f5f7; color: #16202c; }
button { min-height: 34px; padding: 2px 8px; border-radius: 6px; border: 1px solid #b9c1cb;
         background: #ffffff; color: #16202c; box-shadow: none; text-shadow: none; }
button:checked { background: #1d5fbf; color: #ffffff; border-color: #1d5fbf; }
button:disabled { background: #e6e9ed; color: #8a939e; }
button.main { background: #1d5fbf; color: #ffffff; border-color: #1d5fbf; font-weight: bold; min-height: 44px; }
button.main:disabled { background: #c3ccd8; color: #ffffff; border-color: #c3ccd8; }
button.radio { min-height: 44px; font-weight: bold; }
button.key { min-height: 46px; font-size: 19px; }
entry { min-height: 34px; font-family: monospace; background: #ffffff; color: #16202c; }
textview, textview text { font-family: monospace; font-size: 12px; background: #ffffff; color: #16202c; }
.name { color: #56616e; }
.good { color: #14722f; font-weight: bold; }
.bad { color: #b3261e; font-weight: bold; }
.panel { background: #ffffff; border: 1px solid #d3d9e0; border-radius: 8px; padding: 8px; }
"""


def label(text="", css=None, **properties):
    w = Gtk.Label(label=text, xalign=0, **properties)
    if css:
        w.get_style_context().add_class(css)
    return w


def button(text, action, css=None):
    w = Gtk.Button(label=text)
    w.connect("clicked", lambda _: action())
    if css:
        w.get_style_context().add_class(css)
    return w


def box(vertical=False, spacing=6, *children):
    w = Gtk.Box(orientation=Gtk.Orientation.VERTICAL if vertical else Gtk.Orientation.HORIZONTAL, spacing=spacing)
    for child in children:
        w.pack_start(child, False, False, 0)
    return w


class Choice(Gtk.Grid):
    """Buttons of which one is chosen."""

    def __init__(self, columns, chosen=None):
        super().__init__(row_spacing=4, column_spacing=4, column_homogeneous=True)
        self.columns, self.chosen, self.options, self.value, self.quiet = columns, chosen, None, None, False

    def offer(self, options):
        """options: (value, text) pairs. The choice stays when it is still offered."""
        if options == self.options:
            return
        self.options = options
        for child in self.get_children():
            child.destroy()
        self.buttons = {}
        for i, (value, text) in enumerate(options):
            b = Gtk.ToggleButton(label=text)
            b.connect("clicked", self.click, value)
            self.buttons[value] = b
            self.attach(b, i % self.columns, i // self.columns, 1, 1)
        self.show_all()
        self.select(self.value if self.value in self.buttons else options[0][0] if options else None)

    def select(self, value):
        self.quiet, self.value = True, value
        for v, b in self.buttons.items():
            b.set_active(v == value)
        self.quiet = False

    def click(self, _, value):
        if self.quiet:
            return
        self.select(value)
        if self.chosen:
            self.chosen(value)


class Stepper(Gtk.Box):
    """A value between - and +."""

    def __init__(self, show, changed=None):
        super().__init__(spacing=4)
        self.show_value, self.changed, self.values, self.value = show, changed, [None], None
        self.text = Gtk.Label(width_chars=8)
        for w in (button("\N{MINUS SIGN}", lambda: self.step(-1)), self.text, button("+", lambda: self.step(1))):
            self.pack_start(w, False, False, 0)
        self.select(None)

    def select(self, value):
        self.value = value
        self.text.set_text(self.show_value(value))

    def step(self, by):
        if self.value in self.values:
            i = self.values.index(self.value) + by
            if not 0 <= i < len(self.values):
                return
        else:                                    # unknown, or between two steps
            i = -1
        self.select(self.values[i])
        if self.changed:
            self.changed(self.value)


class HexEntry(Gtk.Entry):
    """Hexadecimal digits only; the keypad opens on a touch."""

    def __init__(self, keypad, digits, secret=False):
        super().__init__(max_length=digits, visibility=not secret, hexpand=True)
        self.digits = digits
        self.connect("changed", self.clean)
        # not focus-in-event: without a keyboard the window itself may never have the focus
        self.connect("notify::is-focus", lambda *_: self.is_focus() and keypad(self))

    def clean(self, _):
        text = self.get_text()
        good = "".join(c for c in text.upper() if c in HEX)
        if good != text:
            self.set_text(good)
            self.set_position(-1)


class View(Gtk.Box):
    """Everything for one radio."""

    def __init__(self, radio, app):
        super().__init__(spacing=8)
        self.radio, self.app, self.filling, self.power_timer, self.shown_log = radio, app, False, 0, None
        self.entry = self.known_join_eui = None

        self.pages = Gtk.Stack(vhomogeneous=False)
        self.pages.add_titled(self.scrolled(self.send_page()), "send", "Send")
        self.pages.add_titled(self.scrolled(self.settings_page()), "settings", "Settings")
        self.pages.add_titled(self.scrolled(self.keys_page()), "keys", "Keys")
        self.log_view = Gtk.TextView(editable=False, cursor_visible=False, wrap_mode=Gtk.WrapMode.WORD_CHAR)
        self.pages.add_titled(self.scrolled(self.log_view), "log", "Log")
        switcher = Gtk.StackSwitcher(stack=self.pages, homogeneous=True)
        self.pages.connect("notify::visible-child", lambda *_: self.close_keypad())
        left = box(True, 6, switcher)
        left.pack_start(self.pages, True, True, 0)
        self.pack_start(left, True, True, 0)

        self.side = Gtk.Stack()
        self.side.add_named(self.status_panel(), "status")
        self.side.add_named(self.keypad(), "keypad")
        self.side.set_size_request(290, -1)
        self.pack_start(self.side, False, False, 0)

    @staticmethod
    def scrolled(child):
        w = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
        w.add(child)
        return w

    # --- pages

    def rows(self, *rows):
        grid = Gtk.Grid(row_spacing=8, column_spacing=8, margin_end=6)
        for i, (name, widget) in enumerate(rows):
            if name:
                widget.title = label(name, "name")
                grid.attach(widget.title, 0, i, 1, 1)
                grid.attach(widget, 1, i, 1, 1)
            else:
                grid.attach(widget, 0, i, 2, 1)
            widget.set_hexpand(True)
        return grid

    def send_page(self):
        self.rate = Choice(7)
        self.channel = Choice(5)
        self.power = Stepper(lambda v: "Auto" if v is None else f"{v:g} dBm")
        self.port = Stepper(str)
        self.port.values = list(range(1, 224))
        self.port.select(1)
        self.payload = HexEntry(self.open_keypad, 484)
        self.payload.set_text("00")
        self.confirmed = Gtk.ToggleButton(label="Confirmed")
        self.link_check = Gtk.ToggleButton(label="Link check")
        self.own_position = Gtk.ToggleButton(label="Own position")
        self.send_button = button("Send", lambda: self.app.send(self, [self]), "main")
        self.both_button = button("Send on both", lambda: self.app.send(self, self.app.views), "main")
        self.send_button.set_hexpand(True)
        self.both_button.set_hexpand(True)
        buttons = box(False, 8)
        buttons.set_homogeneous(True)
        buttons.pack_start(self.send_button, True, True, 0)
        buttons.pack_start(self.both_button, True, True, 0)
        port = box(False, 6, label("Port", "name"), self.port)
        power = box(False, 0, self.power)
        power.pack_end(port, False, False, 0)
        return self.rows(("Rate", self.rate), ("Channel", self.channel), ("Power", power),
                         ("Payload", self.payload),
                         ("Ask for", box(False, 6, self.confirmed, self.link_check, self.own_position)),
                         ("", buttons))

    def settings_page(self):
        self.region = Choice(4, lambda v: self.set(region=v))
        self.sub_band = Choice(8, lambda v: self.set(sub_band=v))
        self.adr = Choice(2, lambda v: self.set(adr=v))
        self.adr.offer([(True, "On"), (False, "Off")])
        self.default_rate = Choice(6, lambda v: self.set(data_rate=v))
        self.default_power = Stepper(lambda v: "?" if v is None else f"{v:g} dBm", self.set_power)
        self.duty_cycle = Choice(2, self.set_duty_cycle)
        self.duty_cycle.offer([(True, "On"), (False, "Off")])
        self.join_button = button("Join again", self.join)
        self.about = label("", wrap=True, selectable=False)
        self.about.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        self.setting_rows = {"region": self.region, "sub_band": self.sub_band, "adr": self.adr,
                             "data_rate": self.default_rate, "power_dbm": self.default_power,
                             "duty_cycle": self.duty_cycle}
        return self.rows(("Region", self.region), ("Sub-band", self.sub_band), ("ADR", self.adr),
                         ("Rate", self.default_rate), ("Power", self.default_power),
                         ("Duty cycle", self.duty_cycle), ("Session", self.join_button), ("", self.about))

    def keys_page(self):
        self.dev_eui = HexEntry(self.open_keypad, 16)
        self.join_eui = HexEntry(self.open_keypad, 16)
        self.app_key = HexEntry(self.open_keypad, 32, secret=True)
        self.nwk_key = HexEntry(self.open_keypad, 32, secret=True)
        self.store_button = button("Store the keys and join", self.store_keys, "main")
        self.keys_text = label("", wrap=True)
        self.nwk_key.set_placeholder_text("LoRaWAN 1.1 only")
        for entry in (self.dev_eui, self.join_eui, self.app_key, self.nwk_key):
            entry.connect("changed", lambda _: self.check_keys())
        return self.rows(("DevEUI", self.dev_eui), ("JoinEUI", self.join_eui), ("AppKey", self.app_key),
                         ("NwkKey", self.nwk_key), ("", self.store_button), ("", self.keys_text))

    def status_panel(self):
        self.headline = label("", wrap=True)
        self.values = {}
        grid = Gtk.Grid(column_spacing=10, row_spacing=3)
        for i, name in enumerate(("Address", "Uplink", "Downlink", "Next", "Airtime", "Answers", "Sensors")):
            self.values[name] = (label(name, "name"), label("", ellipsize=Pango.EllipsizeMode.END))
            grid.attach(self.values[name][0], 0, i, 1, 1)
            grid.attach(self.values[name][1], 1, i, 1, 1)
        self.warning = label("Duty cycle limit is off", "bad")
        self.note = label("", wrap=True)
        self.last = label("", wrap=True, yalign=0)
        self.last.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        self.note.set_max_width_chars(30)
        self.last.set_max_width_chars(30)
        self.headline.set_max_width_chars(30)
        self.link_button = button("", self.toggle_link)
        panel = box(True, 8, self.headline, self.warning, grid, Gtk.Separator(), self.note)
        panel.pack_start(self.last, True, True, 0)
        panel.pack_end(self.link_button, False, False, 0)
        panel.get_style_context().add_class("panel")
        return panel

    # --- keypad

    def keypad(self):
        grid = Gtk.Grid(row_spacing=5, column_spacing=5, column_homogeneous=True)
        self.keypad_text = label("")
        grid.attach(self.keypad_text, 0, 0, 4, 1)
        for i, digit in enumerate("789A456B123C0DEF"):
            grid.attach(self.key(digit, lambda d=digit: self.type(d)), i % 4, 1 + i // 4, 1, 1)
        grid.attach(self.key("\N{ERASE TO THE LEFT}", self.erase), 0, 5, 1, 1)
        grid.attach(self.key("Clear", lambda: self.entry.set_text("")), 1, 5, 1, 1)
        grid.attach(self.key("Done", self.close_keypad), 2, 5, 2, 1)
        grid.get_style_context().add_class("panel")
        return grid

    @staticmethod
    def key(text, action):
        b = button(text, action, "key")
        b.set_can_focus(False)                   # the entry keeps the cursor
        return b

    def open_keypad(self, entry):
        self.entry = entry
        self.count_digits()
        self.side.set_visible_child_name("keypad")

    def close_keypad(self):
        self.entry = None
        self.side.set_visible_child_name("status")
        window = self.get_toplevel()
        if isinstance(window, Gtk.Window):
            window.set_focus(None)

    def count_digits(self):
        n = len(self.entry.get_text())
        self.keypad_text.set_text(f"{n // 2} bytes" + (" and a half" if n % 2 else "") if self.entry is self.payload
                                  else f"{n} of {self.entry.digits} digits")

    def type(self, digit):
        position = self.entry.get_position()
        if self.entry.get_text_length() < self.entry.digits:
            self.entry.insert_text(digit, position)
            self.entry.set_position(position + 1)
        self.count_digits()

    def erase(self):
        position = self.entry.get_position()
        if position:
            self.entry.delete_text(position - 1, position)
        self.count_digits()

    # --- actions

    def message(self):
        """The members of send, or None with the reason in the note."""
        members = {}
        if self.own_position.get_active() and self.radio.can("own_position"):
            members["own_position"] = True
        else:
            members["payload"] = self.payload.get_text()
            if len(members["payload"]) % 2:
                self.radio.note = "the payload has half a byte: add or remove a digit"
                self.refresh()
                return None
        members["port"] = self.port.value
        for name, value in (("data_rate", self.rate.value), ("frequency_hz", self.channel.value),
                            ("power_dbm", self.power.value), ("confirmed", self.confirmed.get_active() or None),
                            ("link_check", self.link_check.get_active() or None)):
            if value is not None:
                members[name] = value
        return members

    def set(self, **members):
        if self.filling:
            return
        if "region" in members and not self.app.confirm("Change the region?", "The radio leaves the network and joins again."):
            self.refresh()
            return
        self.radio.configure(**members)

    def set_power(self, value):
        """Waits for the last of a few presses."""
        if self.power_timer:
            GLib.source_remove(self.power_timer)

        def store():
            self.power_timer = 0
            self.radio.configure(power_dbm=value)
            return False
        self.power_timer = GLib.timeout_add(700, store)

    def set_duty_cycle(self, on):
        if on or self.app.confirm(
                f"Switch off the duty cycle limit of the {self.radio.name}?",
                "In Europe the limit is part of the radio rules. Off is for a cable or a shielded room, and you "
                "answer for it. It is on again after Disconnect or a restart of the node."):
            self.set(duty_cycle=on)
        else:
            self.refresh()

    def join(self):
        if self.app.confirm(f"Join again with the {self.radio.name}?",
                            "The present session ends and the frame counters start at 0."):
            self.radio.join()

    def toggle_link(self):
        self.radio.disconnect() if self.radio.wanted else self.radio.connect()

    def check_keys(self):
        lengths = [len(e.get_text()) for e in (self.dev_eui, self.join_eui, self.app_key, self.nwk_key)]
        self.store_button.set_sensitive(
            self.radio.ready and self.radio.can("commission") and lengths[1:3] == [16, 32] and lengths[3] in (0, 32)
            and (lengths[0] == 16 or "dev_eui" in self.radio.hello))

    def store_keys(self):
        if self.radio.settings["keys"] and not self.app.confirm(
                f"Replace the keys of the {self.radio.name}?",
                "The present keys cannot be read back. The device must be registered on the network server first."):
            return
        members = {"join_eui": self.join_eui.get_text(), "app_key": self.app_key.get_text()}
        if "dev_eui" not in self.radio.hello:
            members["dev_eui"] = self.dev_eui.get_text()
        if self.nwk_key.get_text():
            members["nwk_key"] = self.nwk_key.get_text()
        self.radio.commission(**members)
        self.app_key.set_text("")
        self.nwk_key.set_text("")
        self.close_keypad()

    # --- show

    def refresh(self):
        r = self.radio
        hello, state, settings = r.hello or {}, r.state or {}, r.settings or {}
        self.filling = True

        # send
        rates = hello.get("data_rates", []) if r.can("data_rate") else []
        short = {x: x.removesuffix("BW125") for x in rates}
        self.rate.offer([(None, "Auto")] + [(x, short[x]) for x in reversed(rates)])
        channels = state.get("frequencies_hz", []) if r.can("frequency") else []
        self.channel.offer([(None, "Auto")] + [(f, mhz(f).removesuffix(" MHz")) for f in sorted(channels)])
        powers = []
        if r.can("power"):
            powers = list(range(int(hello["power_min_dbm"]), int(hello["power_max_dbm"]) + 1))
        self.power.values = powers + [None]
        self.default_power.values = powers or [None]
        if self.power.value not in self.power.values:
            self.power.select(None)
        self.confirmed.set_visible(r.can("confirmed"))
        self.link_check.set_visible(r.can("link_check"))
        self.own_position.set_visible(r.can("own_position"))
        self.refresh_wait()

        # settings
        self.region.offer([(x, x) for x in hello.get("regions", [])])
        self.sub_band.offer([(i, str(i)) for i in range(1, 9)] if r.settable("sub_band") else [])
        self.default_rate.offer([(x, short[x]) for x in reversed(rates)])
        for name, widget in self.setting_rows.items():
            if not (name == "power_dbm" and self.power_timer):
                widget.select(settings.get(name))
            widget.set_sensitive(r.ready and r.settable(name))
        for name in "region", "sub_band":
            for w in (self.setting_rows[name], self.setting_rows[name].title):
                w.set_visible(r.settable(name))
        self.join_button.set_sensitive(r.ready and r.can("join") and settings["keys"] and not r.busy)
        self.about.set_text("\n".join(f"{name}: {value}" for name, value in (
            ("DevEUI", hello.get("dev_eui")), ("JoinEUI", settings.get("join_eui")), ("Region", hello.get("region")),
            ("Radio", hello.get("radio")), ("Program", hello.get("program")), ("Stack", hello.get("stack"))) if value))

        # keys
        self.dev_eui.set_sensitive(r.ready and "dev_eui" not in hello)
        if hello.get("dev_eui", self.dev_eui.get_text()) != self.dev_eui.get_text():
            self.dev_eui.set_text(hello["dev_eui"])
        if settings.get("join_eui", self.known_join_eui) != self.known_join_eui:     # once: it can be changed
            self.known_join_eui = settings["join_eui"]
            self.join_eui.set_text(self.known_join_eui)
        self.app_key.set_placeholder_text("stored, cannot be read back" if settings.get("keys") else "")
        self.keys_text.set_text(
            "" if not r.ready else "This radio is not set up through this program." if not r.can("commission") else
            ("The radio has keys. " if settings["keys"] else "The radio has no keys, or does not tell. ") +
            "Register the device on the network server first. The keys go to the radio only and are not logged.")
        self.check_keys()

        # status
        good = r.joined
        self.headline.set_text(f"{r.name}: " + (r.problem or "connecting") if not r.ready else
                               f"{r.name}: " + state["join"].replace("_", " ") +
                               ("" if settings["keys"] or good else ", no keys"))
        style = self.headline.get_style_context()
        style.remove_class("bad" if good else "good")
        style.add_class("good" if good else "bad")
        hours = state.get("over_s", 0) / 3600
        period = f" in {hours:.0f} h" if hours >= 1 else f" in {hours * 60:.0f} min"
        sensors = [f"{state['supply_mv'] / 1000:.2f} V"] if "supply_mv" in state else []
        sensors += [f"{state['temperature_c']:g} \N{DEGREE SIGN}C"] if "temperature_c" in state else []
        if "position" in state:
            sensors.append(f"{state['position']['lat']:.5f}, {state['position']['lon']:.5f}")
        for name, value in (("Address", state.get("dev_addr")), ("Uplink", state.get("fcnt")),
                            ("Downlink", state.get("fcnt_down")),
                            ("Airtime", f"{state['airtime_ms'] / 1000:.1f} s{period}" if "airtime_ms" in state else None),
                            ("Answers", f"{state['downlinks']}{period}" if "downlinks" in state else None),
                            ("Sensors", ", ".join(sensors) or None)):
            self.values[name][1].set_text("" if value is None else str(value))
            for w in self.values[name]:
                w.set_visible(value is not None)
        self.warning.set_visible(settings.get("duty_cycle") is False)
        self.note.set_text(r.note[:1].upper() + r.note[1:])
        self.last.set_text(self.last_uplink())
        self.link_button.set_label("Disconnect" if r.wanted else "Connect")

        if r.lines and self.shown_log != (len(r.lines), r.lines[-1]):
            self.shown_log = (len(r.lines), r.lines[-1])
            text = self.log_view.get_buffer()
            text.set_text("\n".join(reversed(r.lines)))      # the newest on top
        self.filling = False

    def last_uplink(self):
        r, lines = self.radio, []
        if r.uplink:
            lines.append(r.describe(r.uplink))
        if r.answer:
            a = r.answer
            lines.append(", ".join([f"{k} {a[m]:g}{u}" for k, m, u in (
                ("Window", "window", ""), ("RSSI", "rssi_dbm", " dBm"), ("SNR", "snr_db", " dB")) if m in a]))
            if "payload" in a:
                lines.append(f"Received on port {a.get('port')}: {a['payload'] or 'empty'}")
        if r.check:
            lines.append(f"Link check: {r.check['gateways']} gateway(s), margin {r.check['margin_db']} dB")
        return "\n".join(lines)[:600]

    @property
    def can_send(self):
        r = self.radio
        return r.joined and r.can("send") and not r.busy and not r.wait

    def refresh_wait(self):
        """Also twice a second, for the countdown."""
        r = self.radio
        wait = f"{int(r.wait) + 1} s" if r.wait else ""
        self.send_button.set_sensitive(self.can_send)
        self.send_button.set_label("Sending ..." if r.on_air else f"Wait {wait}" if wait and r.joined else "Send")
        self.values["Next"][1].set_text("busy" if r.busy else f"in {wait}" if wait else "now")
        for w in self.values["Next"]:
            w.set_visible(r.joined)


class App:
    def __init__(self, radios, fullscreen):
        style = Gtk.CssProvider()
        style.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), style, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.window = Gtk.Window(title="LoRaWAN radios")
        self.window.set_default_size(800, 480)
        self.window.connect("delete-event", lambda *_: self.quit())
        self.stack = Gtk.Stack()
        self.views, self.tabs = [], Choice(len(radios), self.stack.set_visible_child_name)
        self.watches = {}
        for radio in radios:
            view = View(radio, self)
            self.views.append(view)
            self.stack.add_named(view, radio.name)
            radio.changed = lambda view=view: self.changed(view)
        self.tabs.offer([(r.name, r.name) for r in radios])
        for b in self.tabs.buttons.values():
            b.get_style_context().add_class("radio")
        top = Gtk.Box(spacing=8)
        top.pack_start(self.tabs, True, True, 0)
        top.pack_start(button("Close", self.quit), False, False, 0)
        everything = box(True, 8, top)
        everything.pack_start(self.stack, True, True, 0)
        everything.set_border_width(8)
        self.window.add(everything)
        self.window.show_all()
        self.window.set_focus(None)
        if fullscreen:
            self.window.fullscreen()
        for view in self.views:
            view.close_keypad()
            view.refresh()
            view.both_button.set_visible(len(radios) > 1)
        self.timer = GLib.timeout_add(500, self.tick)
        self.tick()

    def quit(self):
        self.close()
        Gtk.main_quit()
        return True

    def close(self):
        GLib.source_remove(self.timer)
        for view in self.views:
            view.radio.changed = lambda: None
            view.radio.disconnect()
            self.watch(view)
        self.window.destroy()

    def tick(self):
        for view in self.views:
            view.radio.tick()
            self.watch(view)
            view.refresh_wait()
        self.show_tabs()
        return True

    def watch(self, view):
        """Follow the socket of a radio, which changes with each connection."""
        have, tag = self.watches.get(view, (None, 0))
        if have is view.radio.socket:
            return
        if tag:
            GLib.source_remove(tag)
        tag = 0
        if view.radio.socket:
            tag = GLib.io_add_watch(view.radio.socket.fileno(), GLib.PRIORITY_DEFAULT,
                                    GLib.IO_IN | GLib.IO_HUP | GLib.IO_ERR, self.readable, view, view.radio.socket)
        self.watches[view] = (view.radio.socket, tag)

    def readable(self, _, __, view, socket):
        if view.radio.socket is socket:
            view.radio.readable()
        if view.radio.socket is socket:
            return True
        self.watches[view] = (None, 0)           # returning False removes the watch
        return False

    def changed(self, view):
        view.refresh()
        self.show_tabs()

    def show_tabs(self):
        for view in self.views:
            r = view.radio
            what = ("sending" if r.on_air else r.state["join"].replace("_", " ")) if r.ready else \
                "disconnected" if not r.wanted else "no connection"
            self.tabs.buttons[r.name].set_label(f"{r.name}: {what}")
            view.both_button.set_sensitive(all(v.can_send for v in self.views))

    def send(self, view, views):
        """The options on the screen of one radio, sent by the radios of views."""
        view.close_keypad()
        members = view.message()
        if members:
            for v in views:
                v.radio.send(**members)

    def confirm(self, question, explanation):
        dialog = Gtk.MessageDialog(transient_for=self.window, modal=True, message_type=Gtk.MessageType.QUESTION,
                                   text=question, secondary_text=explanation)
        dialog.add_buttons("Cancel", Gtk.ResponseType.CANCEL, "Yes", Gtk.ResponseType.YES)
        dialog.set_default_response(Gtk.ResponseType.CANCEL)
        answer = dialog.run()
        dialog.destroy()
        return answer == Gtk.ResponseType.YES


def main():
    parser = argparse.ArgumentParser(description="Control radios on the node interface from a touch screen")
    parser.add_argument("--fullscreen", action="store_true")
    parser.add_argument("radios", nargs="*", default=RADIOS, metavar="NAME=SOCKET", help="default: LoStik and Dragino")
    options = parser.parse_args()
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    App([Radio(*r.split("=", 1)) for r in options.radios], options.fullscreen)
    Gtk.main()


if __name__ == "__main__":
    main()
