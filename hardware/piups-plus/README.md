# PiUPS+

UPS board for the Raspberry Pi, made by CW2 and later sold by Ritter Elektronik as
RPI USV+ (E-002-4865). Also called PiUSV+. Communication
is tested; running on battery is not. The service is [`pi/ups.sh`](../../README.md).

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

A 4400 mAh battery needs about two days for a full charge at 100 mA.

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
