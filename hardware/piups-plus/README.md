# PiUPS+

UPS board for the Raspberry Pi, made by CW2 and later sold by Ritter Elektronik as
RPI USV+ (E-002-4865). Also called PiUSV+. Communication
is tested; running on battery is not. The service is [`pi/ups.sh`](../../README.md).

## Status (23 December 2026): paused

The board sits between the Pi and the Dragino, without battery or input power. The Pi
and the display still get their power from a micro USB splitter. The service is
installed and running, and reports `unused`.

| Part | State |
|---|---|
| I2C communication, firmware v0.1.6 | Works, also after a reboot |
| GPS data and LoRa chip test with the board fitted | Work |
| Service logic | 12 simulated tests pass |
| Live measurements, status bits | Not tested: needs battery and input power |
| Switching to battery, low-battery shutdown, button | Not tested |
| Cutting the power (`0x10`) | Not tested: never sent by hand |

While the board is unused, a power-off of the Pi still sends it the cut-power command.
The effect of that is unknown, but the splitter keeps feeding the Pi. A reboot does not
send it.

### Continuing later

1. Shut the Pi down and disconnect all power.
2. Move the Pi and the display to the UPS, see [Power](../README.md#power).
3. Check the battery against the [requirements](#battery), including the polarity.
   Connect it to X3, next to the micro USB port, not to X1.
4. Plug a 5 V adapter into X2. If the Pi does not start, press S1.
5. Compare `./ups.sh status` with a multimeter, and check that the values change.
6. Unplug the adapter: `power` must become `battery` and the Pi must keep running.
7. Press S1: the Pi must shut down, and the power must go off about 15 seconds later.
8. Test the low-battery shutdown by setting `UPS_LOW_MV` just above the battery voltage
   for a moment, instead of draining the battery.
9. Measure the current with the display on, and the real running time.

### Open questions

- Does charging keep up? At 100 mA a full charge of 4400 mAh takes about two days, while
  the battery lasts an estimated 2.5 to 3.5 hours at 4 to 5 W. For daily use in a car,
  a separate charger or a different UPS may be needed.
- In a car, use a good 5 V USB adapter. The 5 to 25 V input has no documented
  protection against the voltage spikes of a car supply.
- Is 3.4 V a good shutdown limit for this battery under load?

## Specifications

| Item | Value |
|---|---|
| Input, USB | 5 V, micro USB (X2) |
| Input, external | 5 to 25 V DC (X1) |
| Output | 5 V +/- 0.2 V, up to 2 A, through the GPIO header |
| Battery | One 3.7 V Li-ion or LiPo cell, at least 300 mAh and 3 A discharge |
| Charging | 4.2 V, 100 mA |
| Interface | I2C, address `0x18` |
| Size | 65 x 56.5 x 20 mm |

## Battery

Requirements from the manual, which forbids any other battery:

| Item | Requirement | Our battery |
|---|---|---|
| Type | Li-ion or LiPo | To check |
| Cells | 1, or several in parallel (1S) | To check |
| Nominal voltage | 3.7 V | To check |
| Charge voltage | 4.2 V | To check |
| Capacity | At least 300 mAh | 4400 mAh |
| Discharge current | At least 3 A | To check |
| Charge current | 100 mA, set by the UPS | About two days for a full charge |

Check the label before connecting:

- 3.6 or 3.7 V and about 16 Wh is right for 4400 mAh. "1S2P" means two cells in parallel.
- Never connect 7.4 V or "2S": it can damage the UPS and the Pi, or cause a fire.
- Never connect 3.2 V or "LiFePO4": the UPS would overcharge it.
- A discharge limit in C: 1C is 4.4 A for this battery, enough. 0.5C is 2.2 A, too low.
- Measure the polarity with a multimeter; do not rely on the wire colours.

Our own advice, not from the manual: use a pack with a protection circuit (PCB or BMS)
that allows more than 3 A. The manual does not mention deep-discharge protection.

## Connections

Seen from above with the 40-pin header at the top. The connectors are on the bottom
edge, from left to right:

| Connector | Function |
|---|---|
| X2 | Micro USB power input |
| X3.1 / X3.2 | Battery + / battery - |
| S1 | On/off button |
| X1.1 / X1.2 | External input + / external input - |

The battery and external connectors look the same. Up to 25 V on the battery connector
would be dangerous, so check twice before connecting.

- Connect the battery before mounting the board on the Pi.
- Power the Pi only through the PiUPS+: no adapter on the Pi, no powered USB hub.
- Jumper underneath: contacts bridged means start with the button, open means start
  when power arrives.

| LED | Meaning |
|---|---|
| Red | Running on battery. Flashing: battery missing or faulty |
| Yellow | Flashing: charging. On: full |
| Green | Flashing: UPS works |
| Green | Running on input power |

## I2C commands

The manuals do not describe these. They come from the source code of open-source
programs. Reading `0x00`, `0x01` and `0x02` works on our board (firmware v0.1.6). `0x10`
and the meaning of the status bits are not checked yet.

| Command | Function | Data |
|---|---|---|
| `0x00` | Status | 1 byte, see below |
| `0x01` | Firmware version | 12 characters |
| `0x02` | Measurements | 5 signed 16-bit values, high byte first: battery mV, Pi current mA, Pi mV, USB mV, external mV |
| `0x10` | Cut the power after a delay | Write 1 byte, 1 to 255 seconds |

| Status bit | Meaning |
|---|---|
| 0 | USB power present |
| 1 | External power present |
| 2 | Battery low |
| 3 | Battery charging |
| 4 | Battery full |
| 5 | Button pressed |

- The CW2 manual gives address `0x30`; the later Ritter manual and three open-source
  programs use `0x18`. `0x30` is `0x18` shifted one bit, the 8-bit way of writing it.
- Bits 0 and 1 may be swapped in old firmware, according to rpi-piusv.
- The author of piupsmonitor needed `dtparam=i2c_baudrate=40000` to avoid I2C errors.
  Our board gave no errors in 600 reads at the default speed.
- Write the command and read the answer as two separate transfers. A combined transfer
  (repeated start) fails.
- Without input power and battery, with the Pi powered some other way, the board answers
  status `0x06` and repeats the same values: battery 67, 113, 5187, 0, 0.

## Original software

Do not install `piupsmon-0.9.deb` on this Pi. It is a 32-bit (armhf) program without
source, and the Pi runs 64-bit. It also relies on the `RUNLEVEL` variable to cut the
power, which does not work with systemd according to piupsmonitor. Its default is to
shut down 5 seconds after input power is lost.

## Sources

Files in `vendor` (not in git):

| File | Content |
|---|---|
| `docs/RPI_USV_PLUS_20210716.pdf` | Ritter manual, German, the most recent |
| `docs/piupsdocu.pdf` | CW2 manual, English, [also online](https://dl.btc.pl/kamami_wa/pi_ups+plus_datasheet.pdf) |
| `docs/PinConfiguration.pdf` | Connection drawing, English title |
| `docs/RASPBERRY_USV_ANSCHLUSSBELEGUNG_DE_032016.pdf` | The same drawing, German |
| `docs/notes.md` | The links below |
| `software/piupsmon-0.9.deb`, `PIUPSMON-0.9.zip` | Original monitor; the zip holds the same package |

Links:

- [Product page at Reichelt](https://www.reichelt.de/raspberry-pi-usv--rpi-usv--p169883.html)
- [Review by Krannich](https://blog.krannich.de/piusv-piups-unterbrechungsfreie-stromversorgung/) (German)
- [Forum thread on a monitoring script](https://forum-raspberrypi.de/forum/thread/29737-pi-usv-monitoring-script/) (German)
- [piupsmonitor](https://github.com/dehapama/piupsmonitor-raspberrypi), C, GPL-3.0
- [rpi-piusv](https://github.com/daq-tools/rpi-piusv), Python, LGPL-3.0
- [python-piusvplus](https://github.com/pklaus/python-piusvplus), Python 2, no licence
