# Nodes behind the node interface

Two node programs, a test mapper and a touch screen control for the Things Mapper
[node interface](https://github.com/pe1mew/Things-Mapper/blob/main/design/11-node-interface.md),
version **0.3**, for demonstration and verification:

| File | Purpose |
|---|---|
| `things_mapper_lostik.py` | Node program for the LoStik (RN2483 on USB), on `/run/things-mapper-node/node.sock` |
| `dragino/` | Node program for the Dragino LoRa/GPS HAT (SX1276, RadioLib), on `/run/things-mapper-node-dragino/node.sock` |
| `node_mapper.py` | Plays the mapper: `demo`, `check`, `commission`, `watch`. Works with any node program on a socket |
| `radio_gui.py`, `radio.py` | Controls both radios from the touch screen |
| `contract.py` | Checks lines against the schema |
| `test_node.py`, `test_dragino.py`, `test_radio_gui.py` | Tests with a simulated radio (Linux) |
| `node-interface.schema.json`, `node-interface.examples.txt` | Copied unchanged from Things-Mapper commit `a0dfc97`, GPL-3.0-only |

Each has its own radio, service and DevEUI, and they can run side by side. `node_mapper.py`
talks to the LoStik; for the HAT add `--dragino` before the command.

## Install

In the folder `pi`:

```sh
sudo ./node.sh install lostik      # or remove
./node.sh status lostik
```

Log in again afterwards, because access goes through the group `things-mapper`.

The program finds the LoStik on any USB port, also when it is moved while running. It looks for the
USB chip of the LoStik (CH340, `1a86:7523`) and asks what is behind it. Other devices with that chip,
such as some Arduinos, can restart when their port is opened; what is no LoStik is left alone for a
minute. To name the port, put `LOSTIK_PORT=/dev/...` in `/etc/things-mapper/node.conf` and restart
the service `things-mapper-node`.

The LEDs of the LoStik show what the radio does:

| LED | On |
|---|---|
| Red | From just before an uplink or join until the receive windows have closed |
| Blue | For one second after an answer of the network |

The program for the HAT is built on the Pi, in about two minutes. RadioLib is a submodule:

```sh
sudo apt install g++ make liblgpio-dev nlohmann-json3-dev
git submodule update --init
make -C node/dragino
sudo ./node.sh install dragino
```

## Set up the LoStik

1. Attach the 868 MHz antenna. Sending without one can damage the radio.
2. Show the DevEUI: `python3 node_mapper.py demo`.
3. Register that DevEUI on the network server: EU868, LoRaWAN 1.0.2, class A, OTAA. Use a new
   device, not the one of the Dragino node.
4. `python3 node_mapper.py commission` asks for the JoinEUI and AppKey and waits for the join.

The key goes to the LoStik, which stores it. The node program neither logs nor stores it.
**Commissioning replaces the key that is in the LoStik, and an old key cannot be read back.**
The RN2483 does not tell whether it holds a key, so the node reports `"keys":false`, and does
not join, until it has been set up this way.

## Set up the Dragino HAT

1. Attach the 868 MHz antenna. Sending without one can damage the radio.
2. Register a device on the network server: EU868, class A, OTAA. The HAT has no DevEUI of its
   own, so let the server make one. LoRaWAN 1.0.x needs an AppKey; 1.1 also a NwkKey.
3. `python3 node_mapper.py --dragino commission` asks for the DevEUI, JoinEUI and AppKey and
   waits for the join. For 1.1 add `--nwk-key`.

The DevEUI is only asked while the node has none. To change to another device, stop the service,
move the state file (below) aside and start the service again. Do not register a new AppKey for the
same device: the join counter then starts at 0 again, and the network refuses it.

The keys are stored in `/var/lib/private/things-mapper-node-dragino/state.json`, because
RadioLib needs them at every join. Only the service and root can read that file; the keys are
never logged or sent back. The file also holds the counters: **do not delete it or restore an
old copy**, or the network refuses the node until the counters have caught up.

Only one program can use the radio of the HAT. Stop the service before running the test node
in `preliminary`, and do not give both the same device.

## Demonstrate and verify

```sh
python3 node_mapper.py demo                    # 5 uplinks, 20 s apart
python3 node_mapper.py demo -n 3 -r SF9BW125 -c  # SF9, ask for an acknowledgement
python3 node_mapper.py demo --channels         # one uplink on each channel
python3 node_mapper.py check                   # against the contract, does not transmit
python3 node_mapper.py check --transmit        # also four or five uplinks
python3 node_mapper.py watch                   # the bare lines
python3 node_mapper.py --dragino check         # the same for the HAT
python3 test_node.py                           # simulated LoStik, about 15 s
make -C dragino fake && python3 test_dragino.py  # simulated HAT, about 20 s
```

*No answer* does not mean *not heard*: only the network server can tell that. Each `-c`
costs a downlink, and The Things Network allows 10 a day.

## Control from the touch screen

`radio_gui.py` is made for 800x480 and needs `python3-gi` and `gir1.2-gtk-3.0`, which
Raspberry Pi OS with a desktop has. On the Pi itself, or over SSH onto its screen:

```sh
WAYLAND_DISPLAY=wayland-0 XDG_RUNTIME_DIR=/run/user/1000 python3 radio_gui.py --fullscreen
```

| Page | For |
|---|---|
| Send | Data rate, channel, power, port, payload, acknowledgement, link check; on one radio or on both at the same time |
| Settings | ADR, data rate and power that apply without a choice on the page Send, duty cycle limit, a new join |
| Keys | DevEUI and JoinEUI, and commissioning, with a hexadecimal keypad on the screen. A stored key cannot be read back |
| Log | What was sent and received, without keys; gone after Close |

It offers what each node says it can do, so the LoStik has no link check. *Auto* leaves the choice
to the node. Naming a data rate or a power sends that uplink with ADR off.

**A node allows one connection.** While the GUI is connected, `node_mapper.py` and the mapper
cannot use that radio; *Disconnect* makes room, *Connect* takes it back.

The duty cycle limit is a radio rule in Europe. Switching it off asks for a confirmation, the
screen keeps showing it, and it is on again after *Disconnect*, *Close* or a restart of the node.

Test it on an invisible screen, in about a minute and a half:

```sh
make -C dragino fake
WLR_BACKENDS=headless WLR_RENDERER=pixman labwc -S "python3 test_radio_gui.py"
```

## What the LoStik node does and does not

- Offers `send`, `data_rate`, `power`, `frequency`, `confirmed`, `commission`, `join`, `snr`.
  Settable are `adr`, `data_rate`, `power_dbm`, `duty_cycle`. EU868 only; powers 2, 5, 8, 11 and 14 dBm.
- No `link_check`: the RN2483 asks at an interval, not per uplink. No `own_position`: the mapper
  reads the GPS.
- Leaves out the receive window, which the RN2483 does not tell, and the frequency, unless the
  mapper named it.
- For an uplink on a named channel the other channels are switched off, and on again afterwards.
  The network uses the same switches, so the program compares them after an answer and keeps what
  the network changed. The choice is stored first: after a crash the channels come back too.
- The RN2483 has no command against the repeats that the network can ask for with ADR. Once that
  has happened, a named channel is refused until the next join, except for a confirmed uplink.
- `sent` comes after the receive windows. Its time is estimated: the answer `ok` plus the
  calculated airtime. MAC commands that the RN2483 adds to a frame are not counted.
- A confirmed uplink is sent once, without repeats, which would come from another place.
- Duty cycle: every channel gets the same share, so that the limit of each sub-band holds and
  the waiting time can be calculated. With eight channels an SF7 uplink of one byte is possible
  about every 3 s, at SF12 about every 72 s.
- The session goes on after a restart of the program. After a loss of power the LoStik joins
  anew. A failed join is repeated with growing waiting times.
- Once in a few thousand commands the RN2483 does not answer: it misses the end of the line,
  or the serial line is stuck until the port is opened anew. The program then recovers and
  repeats the command, except a join or uplink, which might otherwise go on air twice.

About the stick itself, see [`hardware/lostik`](../../hardware/lostik/README.md). Commands follow
Microchip's reference DS40001784**G**. Revision B lacks the frame counters and
`radio get rssi`, which this needs. `radio get rssi` needs firmware 1.0.5.

## What the Dragino node does and does not

- Offers `send`, `data_rate`, `power`, `frequency`, `confirmed`, `link_check`, `commission`,
  `join`, `snr`. Settable are `adr`, `data_rate`, `power_dbm`, `duty_cycle`. EU868 only; powers 2 to 14 dBm in
  steps of 2.
- No `own_position`: the GPS on the HAT belongs to the mapper, and this program never opens it.
- Reports frequency and receive window, and the measured end of the transmission.
- The channels take turns as long as data rate and power stay the same; a change or an uplink on
  a named channel starts a new round.
- An uplink on a named channel is sent once, also when the network has asked for repeats. The
  channels and the number of repeats that the network has set stay as they are.
- `sent` comes after the receive windows, about 5 s after the transmission on The Things Network.
- The program times the receive windows itself, unlike the LoStik. At SF7 a window may open about
  6 ms late. The service therefore has real-time priority, and the program uses a clock that does
  not jump when the time of day is set. The Pi has no battery-backed clock, so that happens when
  it gets internet after a start without.
- Duty cycle: 1 % over all channels together, or less if the network asks. After an SF7 uplink
  of one byte the next is possible 4.6 s after the start, at SF12 after about two minutes. A
  restart of the program does not shorten the wait; a restart of the Pi does.
- The session goes on after a restart and a loss of power. A counter is stored before it is
  used on air, so an interrupted uplink costs a number but never uses one twice.
- A payload of nearly the maximum length can be refused while answers to the network wait to
  go along. A shorter uplink takes them away.

### RadioLib

Pinned at release **8.0.0**. To follow a newer one, in `pi/node/dragino`:

```sh
git -C RadioLib fetch --tags
git -C RadioLib checkout <version>
make && python3 ../test_dragino.py
git add RadioLib
```

Read the release notes first and repeat `check --transmit`: `stack_radiolib.cpp` uses protected
members of `LoRaWANNode`, and 8.0.0 changed the storage of sessions. Known in 8.0.0,
and corrected on its development branch unless stated otherwise:

- The session stored right after a join is not marked as active. This program stores it again.
- A downlink event gives its frequency in the wrong unit. This program reads the channel.
- Channels added by the network are not switched on again when ADR falls back to the defaults
  (`952d116e`); very long MAC commands from the network can overflow a buffer (`01940adc`).
  Neither is worked around here.

A documented limit of RadioLib, not a fault: its LoRaWAN part expects all interrupts of the radio on
one pin, but the SX1276 reports a received message on DIO0 and an empty window on DIO1. The RadioLib
wiki therefore [requires DIO0 and DIO1 to be connected](https://github.com/jgromes/RadioLib/wiki/LoRaWAN:-radio-compatibility).
On the HAT they go to separate pins of the Pi, so this program watches both pins instead. Without
that the first window stays open too long, at SF11 and SF12 past the second. **Keep this when
updating RadioLib.** The wiki also advises against the FSK data rate on this radio; the program
does not offer it.

## Status (24 December 2026)

### LoStik

| Test | Result |
|---|---|
| Simulated RN2483, 24 tests | Pass |
| `check` with interface 0.3 | 47 passed, 0 failed |
| `check --transmit` with interface 0.2, firmware 1.0.5 | 52 passed, 0 failed |
| One uplink on each of the eight channels, in mixed order, compared with the network server | The same frequency, counter and payload for all eight; each heard by several gateways. Afterwards all channels are on again |
| Join (EU868, OTAA) | Accepted at the first request |
| Three uplinks at SF7, one of them confirmed | Sent; the acknowledgement came with RSSI and SNR |
| Restart of the program | The session goes on, without a new join |
| ADR | The network lowered the power from 14 to 11 dBm, and the node reported it; an uplink with its own data rate goes out with ADR off |
| Downlink without data | Reported, with RSSI and SNR |
| RN2483 reset, which clears its session as a loss of power does | Joined anew at the first request, counters from 0 |
| Downlink with data | Reported with port, content, RSSI and SNR as scheduled on the server |
| Frame counters, ports and payloads compared with the network server | The same for all three uplinks |
| Time of an uplink compared with the network server | The same second; the console shows no finer |
| USB device disconnected in software while in use | Requests refused as `radio`; back by itself, the session goes on |

### Dragino HAT

| Test | Result |
|---|---|
| Simulated radio, 12 tests | Pass |
| `check` with interface 0.3 | 46 passed, 0 failed |
| `check --transmit` with interface 0.2, RadioLib 8.0.0 | 52 passed, 0 failed |
| Commissioning by hand, a new device with an AppKey | Joined at the first request, 5 s after the keys were entered; no key in the log |
| Two uplinks on that device, the program restarted in between | Counters 0 and 1; the second answered, by 6 gateways |
| One uplink on each of the eight channels, in mixed order, compared with the network server | The same frequency, counter and payload for all eight; each heard by several gateways. Afterwards the channel list is as before |
| RadioLib with a dummy radio, three repeats asked for | A normal uplink goes out three times, one on a named channel once |
| Join (EU868, OTAA) | Accepted at the first request |
| Eight uplinks at SF7 with a link check | All answered in window 1, by 5 to 7 gateways |
| SF8, SF10 and SF11 with a link check | All answered in window 1, by 8 or 9 gateways |
| SF12, confirmed | Acknowledged |
| Downlink of 60 bytes after an uplink at SF12 | Received whole in window 2, SF9 on 869.525 MHz |
| Payloads of 50 and 242 bytes at SF7, 51 bytes at SF12 | Acknowledged; one byte over the limit is refused |
| Channels, 13 uplinks at SF7 | All eight used; none again before the others had their turn |
| Downlink with data | Port and content as scheduled on the server; reported with RSSI, SNR and window 1 |
| ADR | The network lowered the power from 14 to 12 dBm, and the node reported it |
| Program killed during an uplink | The session goes on, and the interrupted counter is not used again |
| Uplinks on the HAT and the LoStik at the same time | Both sent and reported |
| Time of day moved 10 s forward or back between an uplink and window 1 | Answer received both times; before the change of clock it was missed |
| Opening of 22 receive windows at SF7, 16 of them with all cores overloaded | All 3 to 4 ms before the answer is due, with and without load |
| Three uplinks with a link check, all cores overloaded | Two answered in window 1. The third uplink did not reach the network server, so there was no answer to receive |
| Processor load | Nearly nothing when idle; about 4 s in 108 s with eight uplinks |

### Touch screen control

| Test | Result |
|---|---|
| Buttons of all pages pressed by a program, two simulated nodes, 5 tests | Pass |
| *Send on both* with the real radios | Both sent at the same second, uplinks 33 and 28 |

Not tested on air, for both: a command of the network that changes the channels during an uplink on
a named channel. For the HAT also commissioning by hand for LoRaWAN 1.1, with a NwkKey.
