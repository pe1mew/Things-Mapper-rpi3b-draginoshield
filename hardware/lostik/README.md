# LoStik

LoRaWAN node on a USB stick by Ronoth: a Microchip RN2483 module behind a CH340 USB serial
chip, with an SMA antenna connector. The module runs the LoRaWAN stack itself and takes text
commands. Tested on the Pi with firmware 1.0.5; see the
[results](../../pi/node/README.md#status-24-december-2026).

It shares nothing with the Dragino HAT: it has its own radio and DevEUI, and uses no GPIO pins.

## Connection

| | |
|---|---|
| Port | `/dev/ttyUSB0`, group `dialout` |
| Driver | `ch341`, part of the kernel |
| USB ID | `1a86:7523`. Every CH340 of this type has it, so it does not identify the LoStik |
| Serial settings | 57600 baud, 8 data bits, no parity, 1 stop bit, no flow control |
| Commands | Lines ending in carriage return and line feed |

Only one program can use the port. Stop the service `things-mapper-node` before opening it
in a terminal.

## Radio

| | |
|---|---|
| Bands | 863 to 870 MHz, used here, and 433 MHz |
| LoRaWAN | Class A |
| Power | Up to 14 dBm at 868 MHz |
| Module supply current at 3.3 V | 2.8 mA idle, 38.9 mA sending at the highest power |

Attach the 868 MHz antenna before sending. The RN2903 version of the LoStik is for North
America and does not work here.

## LEDs

Two LEDs can be switched by command. The node program uses them: red while sending and listening for
an answer, blue for a second after an answer. The idea comes from the examples `radio_sender.py` and
`radio_receiver.py` in the LoStik archive.

| LED | On | Off |
|---|---|---|
| Blue | `sys set pindig GPIO10 1` | `sys set pindig GPIO10 0` |
| Red | `sys set pindig GPIO11 1` | `sys set pindig GPIO11 0` |

## What we found

- **Use revision G of the command reference.** Revision B lacks `mac get upctr`,
  `mac get dnctr` and `radio get rssi`, which the node program needs. The LoStik archive links
  to revision B.
- An AppKey cannot be read back, and the module does not tell whether it holds one.
- The session survives closing the port and restarting the program, but not a loss of power.
- Once in a few thousand commands there is no answer. Often it still waits for the end of the
  line: send an empty line. Rarely the line is stuck: close the port and open it again. A
  break signal alone did not help.

## Sources

Files in `vendor` (not in git):

| File | Content |
|---|---|
| `50002346c.pdf` | RN2483 datasheet, DS50002346C, 2017. [Online](https://ww1.microchip.com/downloads/en/DeviceDoc/50002346C.pdf) |
| `40001784B.pdf` | RN2483 command reference, revision B, 2015. Outdated. [Online](https://ww1.microchip.com/downloads/en/DeviceDoc/40001784B.pdf) |
| `LoStik-master.zip` | Copy of the [LoStik repository](https://github.com/ronoth/LoStik), commit `eed8004`: Python examples (MIT), schematic and board in Eagle format (CC BY-NC-SA 4.0) |

Not in `vendor`, but needed:
[RN2483 command reference, revision G](https://ww1.microchip.com/downloads/en/DeviceDoc/RN2483-LoRa-Technology-Module-Command-Reference-User-Guide-DS40001784G.pdf).
