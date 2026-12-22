# Things Mapper: Raspberry Pi 3B with Dragino LoRa/GPS HAT

Setup that turns a Raspberry Pi 3B with a touch screen into a dedicated, minimal
device for the Things Mapper node app. The app itself is developed elsewhere.

## Hardware and base system

- Raspberry Pi 3 Model B Rev 1.2 (not a 3B+)
- 800x480 DSI display with ft5x06 touch controller
- Dragino LoRa/GPS HAT: RFM95 on SPI, Quectel L80 GPS on the UART
- Raspberry Pi OS, Debian 13 (trixie), 64-bit

| Function | Where |
|---|---|
| GPS | `/dev/ttyAMA0` (also `/dev/serial0`), 9600 baud |
| LoRa | `/dev/spidev0.0` and `/dev/spidev0.1` |
| Bluetooth LE | On the mini UART: fine for messages, not for bulk data |

Ethernet, Wi-Fi and Bluetooth LE must stay available.

## Installing on a Pi

Copy the `pi` folder to the Pi and run the following there. Both parts take
effect after a reboot.

```sh
chmod +x optimise.sh kiosk.sh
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

The demo is `gnssGUI` from the `Claude.drivetesterDevelopment` repository. Its
`keypad.c` and `keypad.h` are a reusable movable keypad for GTK3 apps. Compiling on
the Pi needs `libgtk-3-dev`.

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

## Not tested yet

- Ethernet with a cable connected
- The LoRa radio itself; only the SPI devices were checked
- The touch keypad with a real finger; it was tested with simulated touches
