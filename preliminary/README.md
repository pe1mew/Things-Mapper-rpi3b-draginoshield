# Preliminary activities

Work done to prove the Raspberry Pi and the Dragino LoRa/GPS HAT before building the
Things Mapper app for the Pi. This is test code, not the app.

Copied on 22 December 2026 from `Claude.drivetesterDevelopment` (commit `9b8727e`),
folders `gnssGUI` and `classA-radiolib`. The node's keys were moved to a file that is
not in the repository.

## What was proven

| Part | Result |
|---|---|
| GPS | Fix with 11 to 12 satellites, read from `/dev/ttyAMA0` |
| LoRaWAN | Join, uplink and reply in RX1 through a gateway, EU868 |
| Position uplink | Decoded correctly by the network's payload formatter |
| Restart | The session continues without a new join |
| Touch interface | GTK3 app full screen at 800x480 with a movable keypad |

System setup and the radio test are in [`../pi`](../pi) and the main README.

## `gnss-demo`

GTK3 screen with live GPS data. The kiosk runs it until there is a real app.

```sh
sudo apt update && sudo apt install libgtk-3-dev
cd gnss-demo && make
```

`keypad.c` and `keypad.h` are reusable: call `keypad_init()` once with a `GtkOverlay`
that is already in its window, and `keypad_attach()` for each text field.

## `lorawan-node`

Sends the GPS position every 60 seconds, only when there is a fix. Pins (BCM): chip
select 25, reset 17, DIO0 4, DIO1 23.

```sh
sudo apt install liblgpio-dev
git clone https://github.com/jgromes/RadioLib.git
git -C RadioLib checkout e51d3af726a9aa4343b50056e67a0e2a92d36dd1
cd lorawan-node
cp credentials.example.h credentials.h    # then fill in your keys
make && ./radiolib-classA
```

Run the `git clone` in this folder. The node joins and transmits as soon as it starts.
Keep `session.bin`: it holds the session and the join counter.

Payload on port 1, 9 bytes, high byte first:

| Bytes | Value | Encoding |
|---|---|---|
| 0-2 | Latitude | (lat + 90) / 180 * 16777215 |
| 3-5 | Longitude | (lon + 180) / 360 * 16777215 |
| 6-7 | Altitude | signed, metres |
| 8 | HDOP | HDOP * 10 |

## Lessons for the app

- Only one program can read the GPS port. Let one part read it and share the data.
- The Dragino manual uses wiringPi pin numbers, not BCM.
- RadioLib needs the DIO0 interrupt to receive anything.
- Save the join counter after every join attempt, not only after a successful one.
- One message every 60 seconds all day exceeds The Things Network's fair-use limit.
- GTK entries show a cut/copy bubble on touch that can cover an on-screen keypad.
