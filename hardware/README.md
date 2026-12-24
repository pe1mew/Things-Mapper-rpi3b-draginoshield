# Hardware

| Board | Purpose | Reference |
|---|---|---|
| Dragino LoRa/GPS HAT | LoRa radio and GPS | [dragino-lora-gps-hat](dragino-lora-gps-hat/README.md) |
| PiUPS+ (PiUSV+, RPI USV+) | Battery backup and safe shutdown | [piups-plus](piups-plus/README.md) |
| LoStik | Second LoRaWAN node, on USB | [lostik](lostik/README.md) |

## Using the PiUPS+ and the Dragino together

With both boards fitted, the UPS communication, GPS data and the LoRa chip test work at
the same time (23 December 2026). They share no data pins:

| Board | GPIO (BCM) |
|---|---|
| PiUPS+ | 2 and 3 (I2C) |
| Dragino | 4, 9, 10, 11, 14, 15, 17, 18, 23, 24, 25 |

Stack them as Pi, PiUPS+, Dragino: the 40-pin header continues on top of the PiUPS+.
Check that the Dragino clears the tall coils and the small 6-pin header (X21).

## Power

Once in use, the PiUPS+ has to feed everything, or the screen goes dark when input power is lost:

| Load | Fed from |
|---|---|
| Pi and Dragino | GPIO header, through the PiUPS+ |
| Display | GPIO header or a USB port of the Pi, see [below](#display-power) |

Planned, not done yet; see the [status](piups-plus/README.md). Today a micro USB splitter feeds the Pi and the display. Remove both of its plugs when
the PiUPS+ takes over: a second supply hides a power failure from the UPS and lets the
Pi run on after the UPS has switched off. Change the wiring with all power off and the
battery disconnected, and check that the pins can still be reached under the Dragino.

The Pi, the Dragino and the display together must stay below the 2 A of the PiUPS+.

### Display power

Not tested yet. The Pi uses the driver of the official Raspberry Pi 7-inch touch
display; the wiring below assumes that display or a close copy. The DSI ribbon cable
stays connected: it carries the picture and touch.

**Option 1, preferred: GPIO header**, with two jumper wires:

| Display board | Pi header |
|---|---|
| 5V | Pin 2 or 4 |
| GND | Pin 6 |

- Follow the labels on the display board, not the pin order. SDA and SCL stay empty.
- Swapping 5V and GND can destroy the display and the Pi.
- The Dragino may cover these pins. Then a stacking header with long pins is needed
  between the PiUPS+ and the Dragino.

**Option 2, easiest: USB cable** from a USB port of the Pi to the micro USB input of the
display. Use a short, good cable. The display needs roughly 0.5 A (estimate). Check that
picture and touch still work after a restart: the Pi may briefly switch USB power off
while starting.

For both options:

- Disconnect all power first, including the battery.
- Use only one power source for the display, so remove the splitter from it.

## Manufacturers' files

Each board has a `vendor` folder with the original manuals, tools and archives. Git
ignores these folders: the files belong to their makers, and the Quectel datasheets
forbid redistribution. They exist only on the computer where they were collected. The
reference pages list the files, so they can be collected again.
