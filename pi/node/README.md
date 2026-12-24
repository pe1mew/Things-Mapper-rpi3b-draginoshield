# LoStik behind the node interface

Two programs around the Things Mapper
[node interface](https://github.com/pe1mew/Things-Mapper/blob/main/design/11-node-interface.md),
version **0.2**, for demonstration and verification:

| File | Purpose |
|---|---|
| `things_mapper_lostik.py` | Node program: drives the LoStik (RN2483) and offers the interface on `/run/things-mapper-node/node.sock` |
| `node_mapper.py` | Plays the mapper: `demo`, `check`, `commission`, `watch`. Works with any node program on a socket |
| `contract.py` | Checks lines against the schema |
| `test_node.py` | Tests with a simulated RN2483, no radio needed (Linux) |
| `node-interface.schema.json`, `node-interface.examples.txt` | Copied unchanged from Things-Mapper commit `efee0c8`, GPL-3.0-only |

The Dragino HAT is not involved: the LoStik has its own radio and its own DevEUI.

## Install

```sh
sudo ./node.sh install     # in the folder pi; or remove
./node.sh status
```

Log in again afterwards, because access goes through the group `things-mapper`. The LoStik is
expected on `/dev/ttyUSB0`; for another port put `LOSTIK_PORT=/dev/...` in
`/etc/things-mapper/node.conf` and restart the service `things-mapper-node`.

## Set up

1. Attach the 868 MHz antenna. Sending without one can damage the radio.
2. Show the DevEUI: `python3 node_mapper.py demo`.
3. Register that DevEUI on the network server: EU868, LoRaWAN 1.0.2, class A, OTAA. Use a new
   device, not the one of the Dragino node.
4. `python3 node_mapper.py commission` asks for the JoinEUI and AppKey and waits for the join.

The key goes to the LoStik, which stores it. The node program neither logs nor stores it.
**Commissioning replaces the key that is in the LoStik, and an old key cannot be read back.**
The RN2483 does not tell whether it holds a key, so the node reports `"keys":false`, and does
not join, until it has been set up this way.

## Demonstrate and verify

```sh
python3 node_mapper.py demo                    # 5 uplinks, 20 s apart
python3 node_mapper.py demo -n 3 -r SF9BW125 -c  # SF9, ask for an acknowledgement
python3 node_mapper.py check                   # against the contract, does not transmit
python3 node_mapper.py check --transmit        # also three uplinks
python3 node_mapper.py watch                   # the bare lines
python3 test_node.py                           # simulated, about 30 s
```

*No answer* does not mean *not heard*: only the network server can tell that. Each `-c`
costs a downlink, and The Things Network allows 10 a day.

## What this node does and does not

- Offers `send`, `data_rate`, `power`, `confirmed`, `commission`, `join`, `snr`. Settable are
  `adr`, `data_rate`, `power_dbm`, `duty_cycle`. EU868 only; powers 2, 5, 8, 11 and 14 dBm.
- No `link_check`: the RN2483 asks at an interval, not per uplink. No `own_position`: the mapper
  reads the GPS.
- Leaves out frequency and receive window, which the RN2483 does not tell.
- `sent` comes after the receive windows. Its time is estimated: the answer `ok` plus the
  calculated airtime. MAC commands that the RN2483 adds to a frame are not counted.
- A confirmed uplink is sent once, without repeats, which would come from another place.
- Duty cycle: every channel gets the same share, so that the limit of each sub-band holds and
  the waiting time can be calculated. With eight channels an SF7 uplink of one byte is possible
  about every 3 s, at SF12 about every 72 s.
- The session goes on after a restart of the program. After a loss of power the LoStik joins
  anew. A failed join is repeated with growing waiting times.

Commands follow Microchip's reference DS40001784**G**. Revision B lacks the frame counters and
`radio get rssi`, which this needs. `radio get rssi` needs firmware 1.0.5.

## Status (24 December 2026)

| Test | Result |
|---|---|
| Simulated RN2483, 16 tests | Pass |
| `check --transmit` with the LoStik, firmware 1.0.5 | 52 passed, 0 failed |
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
