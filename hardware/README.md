# Hardware

| Board | Purpose | Reference |
|---|---|---|
| Dragino LoRa/GPS HAT | LoRa radio and GPS | [dragino-lora-gps-hat](dragino-lora-gps-hat/README.md) |
| PiUPS+ (PiUSV+, RPI USV+) | Battery backup and safe shutdown | [piups-plus](piups-plus/README.md) |

## Using both boards

Not tested yet. Going by the documents, the boards share no data pins:

| Board | GPIO (BCM) |
|---|---|
| PiUPS+ | 2 and 3 (I2C) |
| Dragino | 4, 9, 10, 11, 14, 15, 17, 18, 23, 24, 25 |

Stack them as Pi, PiUPS+, Dragino: the 40-pin header continues on top of the PiUPS+.
Check that the Dragino clears the tall coils and the small 6-pin header (X21).

## Manufacturers' files

Each board has a `vendor` folder with the original manuals, tools and archives. Git
ignores these folders: the files belong to their makers, and the Quectel datasheets
forbid redistribution. They exist only on the computer where they were collected. The
reference pages list the files, so they can be collected again.
