# Dragino LoRa/GPS HAT

SX1276 LoRa radio and a Quectel L80 GPS module (MediaTek MT3339). Both are tested on
the Pi; see the [main README](../../README.md).

## Pins

The Dragino manual uses wiringPi numbers. Use the BCM numbers in software.

| Signal | wiringPi | BCM | Header pin |
|---|---|---|---|
| LoRa NSS | 6 | 25 | 22 |
| LoRa MOSI | 12 | 10 | 19 |
| LoRa MISO | 13 | 9 | 21 |
| LoRa SCK | 14 | 11 | 23 |
| LoRa RESET | 0 | 17 | 11 |
| LoRa DIO0 | 7 | 4 | 7 |
| LoRa DIO1 | 4 | 23 | 16 |
| LoRa DIO2 | 5 | 24 | 18 |
| GPS RX (Pi TX) | 15 | 14 | 8 |
| GPS TX (Pi RX) | 16 | 15 | 10 |
| GPS 1PPS | 1 | 18 | 12 |

DIO1 and DIO2 are connected from HAT version 1.3. Version 1.4 supports an active GPS
antenna.

## GPS module

- 9600 baud by default. Sends RMC, GGA, GSV, GSA, VTG and GLL.
- 25 mA while searching, 20 mA while tracking.
- Commands start with `$PMTK`. `PMTK220` sets the update interval, `PMTK251` the baud
  rate and `PMTK314` the sentences to send.

The Dragino manual names the L80, but the collection holds mostly L80-R documents. Read
the label on the module before relying on these differences:

| | L80 | L80-R |
|---|---|---|
| Fastest update rate | 10 Hz | 5 Hz |
| External active antenna | Yes | No |
| Periodic and AlwaysLocate power saving | Yes | No |
| Built-in logging (LOCUS) | Yes | No |

## Sources

Files in `vendor` (not in git):

| File in `docs` | Content |
|---|---|
| `LoRa_GPS_HAT_UserManual_v1.0.pdf` | HAT manual with the pin mapping |
| `L80_Hardware_Design_V1.1.pdf` | L80 hardware |
| `Quectel_L80-R_Hardware_Design_V1.3.pdf` | L80-R hardware |
| `Quectel_L80-R_GPS_Protocol_Specification_V1.2.pdf` | NMEA sentences and PMTK commands |
| `Quectel_Introduction_to_Differences_between_L80_and_L80-R_V1.0.pdf` | Source of the table above |
| `Quectel_L80-R_Reference_Design_20150909.pdf` | Example circuits |
| `Quectel_L80-R_GPS_Specification_V1.2.pdf`, `..._Presentation_V1.1.pdf` | Overviews |
| `Quectel_L80-R_EVB_User_Guide_V1.0.pdf` | Evaluation board, not used here |
| `Quectel_L80-R_Document_List.pdf` | Quectel's list of documents |
| `HowTo.docx` | Copy of a 2016 [Instructable](http://www.instructables.com/id/Use-Lora-Shield-and-RPi-to-Build-a-LoRaWAN-Gateway/?ALLSTEPS) on a single-channel gateway with the Arduino Lora Shield. Outdated |

`tools` holds Windows programs, drivers and GPS firmware. The Pi does not need them.
Flashing firmware can make the GPS module unusable. `archives` holds the original
downloads.
