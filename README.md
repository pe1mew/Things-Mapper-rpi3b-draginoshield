# Things Mapper: Raspberry Pi 3B with Dragino LoRa/GPS HAT

Setup that turns a Raspberry Pi 3B with a touch screen into a dedicated, minimal
device for the Things Mapper node app. The app itself is developed elsewhere.

## Hardware and base system

- Raspberry Pi 3 Model B Rev 1.2 (not a 3B+)
- 800x480 DSI display with ft5x06 touch controller
- Dragino LoRa/GPS HAT: RFM95 on SPI, Quectel L80 GPS on the UART
- Optional: LoStik (RN2483) on USB, a LoRaWAN node of its own
- Raspberry Pi OS, Debian 13 (trixie), 64-bit

| Function | Where |
|---|---|
| GPS | `/dev/ttyAMA0` (also `/dev/serial0`), 9600 baud |
| LoRa | `/dev/spidev0.0`; chip select 25, reset 17, DIO0 4, DIO1 23 |
| Bluetooth LE | On the mini UART: fine for messages, not for bulk data |

The LoRa pins are BCM numbers; the Dragino manual uses wiringPi numbers. Chip select
is GPIO25, not the standard CE0, so software has to drive it.

Ethernet, Wi-Fi and Bluetooth LE must stay available.

Pins, commands and document lists for the Dragino HAT and the PiUPS+ battery board are in
[`hardware`](hardware/README.md).

## Installing on a Pi

Copy the `pi` folder to the Pi and run the following there. Both parts take
effect after a reboot. The PiUPS+ service is separate, see `ups.sh` below.

```sh
chmod +x optimise.sh kiosk.sh ups.sh
sudo ./optimise.sh apply
sudo ./kiosk.sh install path/to/demo-binary
sudo ./kiosk.sh on
sudo reboot
```

### `optimise.sh`

Disables printing, modem, NFS, cloud-init, waiting for the network at boot and
some maintenance timers. It also removes the login console from the GPS UART and
moves Bluetooth to the mini UART (`miniuart-bt`).

`sudo ./optimise.sh rollback` undoes this. Package lists no longer refresh by
themselves, so run `sudo apt update` before installing anything.

### `kiosk.sh`

Adds a login session with only the labwc compositor and one app. The app restarts
when it exits. `sudo ./kiosk.sh off` selects the normal desktop for the next boot.
The kiosk has no on-screen exit, so this needs SSH.

- The kiosk runs `/opt/things-mapper/app` if it exists, otherwise
  `/opt/things-mapper/demo`.
- The app must make itself full screen (`gtk_window_fullscreen()`) and fit 800x480.
- Log: `journalctl -t things-mapper`

The demo is in [`preliminary/gnss-demo`](preliminary/README.md). Its
`keypad.c` and `keypad.h` are a reusable movable keypad for GTK3 apps. Compiling on
the Pi needs `libgtk-3-dev`.

### `lora_test.py`

Tests the RFM95 radio. Stop any other program that uses the radio first.

```sh
python3 lora_test.py chip             # chip, wiring, interrupts, background level
python3 lora_test.py listen 40 7,8,9  # listen for 40 s on SF7 to SF9
python3 lora_test.py send             # three short packets at 2 dBm on 868.1 MHz
```

Only `send` transmits. It needs an antenna and the 868 MHz version of the HAT.
`listen` prints details such as signal strength and type, never the payload.

### `ups.sh`

The UPS is not in use yet; see its [status](hardware/piups-plus/README.md). This installs
the PiUPS+ service. It takes effect at once and switches I2C on.

```sh
sudo ./ups.sh install    # or remove
./ups.sh status
```

The service reads the UPS every 2 seconds and writes `/run/things-mapper/ups.json` for
the app. Fields to use:

| Field | Meaning |
|---|---|
| `ok` | `false`: no contact with the UPS |
| `power` | `input`, `battery`, `unused` (no input and no battery) or `unknown` |
| `battery_ok`, `battery_mv`, `charging`, `full` | Battery state |
| `battery_seconds` | Time on battery |
| `frozen` | Measurements have not changed for 60 seconds: check the UPS |
| `shutdown` | Reason, if the Pi is shutting down now |
| `time` | Unix time of the reading |

It shuts the Pi down when the battery stays below 3.4 V for 20 seconds, or when the
button on the UPS is pressed. Losing input power alone does not shut it down. After any
power-off, but not a reboot, the UPS is told to cut the power after 15 seconds. Change
this in `/etc/things-mapper/ups.conf`.

Log: `journalctl -u things-mapper-ups`. Tests without hardware: `python3 ups/test_ups.py`.

### `node.sh`

Installs a node program: `lostik` for a LoStik (RN2483) on USB, `dragino` for the LoRa/GPS
HAT. Both offer the
[node interface](https://github.com/pe1mew/Things-Mapper/blob/main/design/11-node-interface.md)
of Things Mapper, each on its own local socket. A third program plays the mapper, to
demonstrate the interface and to verify a node. See [`pi/node`](pi/node/README.md). The
program for the HAT uses RadioLib as a submodule: clone with `--recurse-submodules`.

### LoRaWAN node

The test node in [`preliminary/lorawan-node`](preliminary/README.md) builds on the
Pi with `liblgpio-dev` and uses the right pins. It joins the network as soon as it
starts. It uses EU868 and starts as LoRaWAN 1.1, falling back to 1.0.x if the network
asks for it. It sends the GPS position every 60 seconds, only when there is a fix, and
keeps its session and join counter in `session.bin`. Only one program can read the GPS
port at a time.

### Removed packages

`removed-packages.txt` lists the packages purged by hand from the original Pi:
browsers, media and desktop apps, printing, old and Pi 5 kernels, unused Wi-Fi
firmware, VNC and Raspberry Pi Connect. `optimise.sh` neither removes nor restores
them. Do not run a general `apt autoremove` without reading its list first.

## Results (22 December 2026)

| | Before | After |
|---|---|---|
| Boot time | 35 s | 23 s |
| Memory in use | 269 MB (desktop) | about 217 MB (kiosk with demo) |
| Disk in use | 9.4 GB | 5.0 GB |

Memory figures vary by some tens of MB between readings.

## LoRa radio (22 December 2026)

| Test | Result |
|---|---|
| Chip, chip select and reset | Pass; 1000 register writes and reads without an error |
| DIO0 and DIO1 interrupts | Pass; a 102.4 ms receive window measured 102.7 ms |
| Sending at 2 dBm | 3 of 3 packets completed; 46.5 ms each, 46.3 ms calculated |
| RadioLib on the Pi | Starts the radio and receives all 20 of 20 interrupts |
| LoRaWAN join (EU868) | Accepted through a gateway |
| GPS position uplink | Received and decoded correctly; reply received in RX1 |

The node programs for the HAT and the LoStik were tested on 24 December 2026; see the [results](pi/node/README.md#status-24-december-2026).

## Not tested yet

- Ethernet with a cable connected
- LoRa range
- The PiUPS+ with a battery and input power: switching over, the low-battery shutdown,
  the button and cutting the power. Only communication is tested
- The touch keypad with a real finger; it was tested with simulated touches
