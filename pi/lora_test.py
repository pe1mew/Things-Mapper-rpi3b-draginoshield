#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Additional permission: see license.md (GPLv3 section 7)
"""Test of the RFM95 on the Dragino LoRa/GPS HAT (868 MHz version).
usage: lora_test.py chip | listen SECONDS SF[,SF...] | send
Only "send" transmits: three short packets at 2 dBm. Needs an antenna."""
import sys, time, statistics
import lgpio, spidev

NSS, RST, DIO0, DIO1 = 25, 17, 4, 23          # BCM numbers
LORA, SLEEP, STDBY, RXCONT, RXSINGLE, CAD = 0x80, 0, 1, 5, 6, 7
h = lgpio.gpiochip_open(0)
lgpio.gpio_claim_output(h, NSS, 1)
lgpio.gpio_claim_output(h, RST, 1)
for p in (DIO0, DIO1): lgpio.gpio_claim_input(h, p)
spi = spidev.SpiDev(); spi.open(0, 0); spi.max_speed_hz = 2000000; spi.mode = 0

def xfer(data, select=True):
    if select: lgpio.gpio_write(h, NSS, 0)
    r = spi.xfer2(data)
    lgpio.gpio_write(h, NSS, 1)
    return r
rd = lambda a: xfer([a & 0x7F, 0])[1]
wr = lambda a, v: xfer([a | 0x80, v])
def mode(m): wr(0x01, LORA | m)
def reset():
    lgpio.gpio_write(h, RST, 0); time.sleep(.01); lgpio.gpio_write(h, RST, 1); time.sleep(.02)
def freq(mhz):
    f = round(mhz * 1e6 * 2**19 / 32e6)
    for i, s in enumerate((16, 8, 0)): wr(0x06 + i, f >> s & 255)
def get_frf(): return rd(6) << 16 | rd(7) << 8 | rd(8)
def lora():
    wr(0x01, 0); time.sleep(.01); mode(SLEEP); time.sleep(.01); mode(STDBY); time.sleep(.01)
    wr(0x0C, 0x23)                             # LNA max gain
def modem(sf):
    wr(0x1D, 0x72)                             # 125 kHz, 4/5, explicit header
    wr(0x1E, sf << 4 | 0x04)                   # CRC on
    wr(0x26, 0x04 | (0x08 if sf >= 11 else 0)) # AGC, low data rate optimise
    wr(0x31, 0xC3); wr(0x37, 0x0A); wr(0x39, 0x34)  # LoRaWAN public sync word
def wait(pin, timeout):
    t = time.monotonic()
    while time.monotonic() - t < timeout:
        if lgpio.gpio_read(h, pin): return (time.monotonic() - t) * 1000
    return None
ok = True
def check(name, good, detail=""):
    global ok; ok &= bool(good)
    print(f"{'PASS' if good else 'FAIL'}  {name}  {detail}", flush=True)

def chip():
    reset()
    v = rd(0x42); check("chip version", v == 0x12, f"0x{v:02X} (SX1276 = 0x12)")
    check("default frequency after reset", get_frf() == 0x6C8000, f"0x{get_frf():06X}")
    off = [xfer([0x42, 0], select=False)[1] for _ in range(5)]
    check("chip select on GPIO25 really selects", 0x12 not in off, f"deselected reads {off}")
    bad = sum(1 for i in range(1000) if (wr(0x0F, i & 255), rd(0x0F))[1] != i & 255)
    check("1000 register write/reads at 2 MHz", bad == 0, f"{bad} errors")
    freq(868.1); a = get_frf(); reset()
    check("reset on GPIO17 clears settings", a != 0x6C8000 and get_frf() == 0x6C8000, f"0x{a:06X} -> 0x{get_frf():06X}")
    lora(); check("LoRa mode", rd(1) == 0x81, f"0x{rd(1):02X}")
    freq(868.1); modem(7)
    wr(0x40, 0x80); wr(0x12, 0xFF); idle = lgpio.gpio_read(h, DIO0)   # DIO0 = CadDone
    mode(CAD); t = wait(DIO0, .5); wr(0x12, 0xFF); time.sleep(.001)
    check("DIO0 interrupt (channel activity check done)", idle == 0 and t is not None and lgpio.gpio_read(h, DIO0) == 0, f"after {t and round(t,1)} ms, clears again")
    mode(STDBY); wr(0x40, 0x00); wr(0x1F, 100); wr(0x12, 0xFF); idle = lgpio.gpio_read(h, DIO1)  # DIO1 = RxTimeout
    mode(RXSINGLE); t = wait(DIO1, 1); flags = rd(0x12); wr(0x12, 0xFF)
    check("DIO1 interrupt (receive window timeout)", idle == 0 and t is not None and flags & 0x80, f"after {t and round(t,1)} ms, 100 symbols = 102.4 ms")
    print("\nBackground level per channel, dBm (median / strongest):")
    for f in (868.1, 868.3, 868.5, 867.1, 867.3, 867.5, 867.7, 867.9, 869.525):
        mode(STDBY); freq(f); mode(RXCONT); time.sleep(.02)
        r = []; t = time.monotonic()
        while time.monotonic() - t < 1.5: r.append(rd(0x1B) - 157)
        print(f"  {f:7.3f}  {statistics.median(r):6.0f} / {max(r):4d}")

def send():
    reset(); lora(); freq(868.1); modem(7)
    wr(0x39, 0x12)                             # private sync word: gateways ignore it
    wr(0x09, 0x80); wr(0x4D, 0x84); wr(0x0B, 0x2B)   # PA_BOOST at 2 dBm, 100 mA limit
    data = b"TM radio test"; sym = 2**7 / 125.0
    n = 8 + -(-(8 * len(data) - 4 * 7 + 28 + 16) // 28) * 5
    air = (12.25 + n) * sym
    for i in range(3):
        mode(STDBY); wr(0x0E, 0x80); wr(0x0D, 0x80)
        for b in data: wr(0x00, b)
        wr(0x22, len(data)); wr(0x40, 0x40); wr(0x12, 0xFF)          # DIO0 = TxDone
        mode(3); t = wait(DIO0, 1); fl = rd(0x12); wr(0x12, 0xFF); time.sleep(.005)
        check(f"packet {i+1} sent", t is not None and fl & 8 and abs(t - air) < 5 and rd(1) == 0x81,
              f"{t and round(t,1)} ms on air, calculated {air:.1f} ms")
        time.sleep(5)                          # stay within the 1% duty cycle

def listen(seconds, sfs):
    TYPES = ["join request", "join accept", "data up", "data down", "confirmed up", "confirmed down", "rejoin", "proprietary"]
    reset(); lora(); n = cads = hits = 0; end = time.monotonic() + seconds
    chans = (868.1, 868.3, 868.5)
    while time.monotonic() < end:
        for sf in sfs:
            modem(sf); sym = 2**sf / 125.0
            for f in chans:
                mode(STDBY); freq(f); wr(0x40, 0x80); wr(0x12, 0xFF); mode(CAD)
                wait(DIO0, .5); fl = rd(0x12); cads += 1
                if not fl & 1: continue
                hits += 1; wr(0x40, 0); wr(0x12, 0xFF); wr(0x1F, 30); wr(0x0D, 0); wr(0x0F, 0); mode(RXSINGLE)
                t = time.monotonic(); fl = 0
                while time.monotonic() - t < 4 and not fl & 0xC0: fl = rd(0x12)
                if fl & 0x40:
                    # Metadata only: other people's payloads are not read out or kept.
                    wr(0x0D, rd(0x10)); size = rd(0x13); mhdr = rd(0x00); snr = rd(0x19); snr = (snr - 256 if snr > 127 else snr) / 4
                    crc = "CRC error" if fl & 0x20 else "CRC ok"; n += not fl & 0x20
                    print(f"  {time.strftime('%H:%M:%S')} {f} MHz SF{sf} {size:3d} bytes RSSI {rd(0x1A)-157} dBm SNR {snr} {crc}, {TYPES[mhdr >> 5]}", flush=True)
    print(f"SF{sfs}: {cads} channel checks, {hits} possible signals, {n} valid packets")
try:
    if sys.argv[1] == "chip": chip()
    elif sys.argv[1] == "send": send()
    else: listen(float(sys.argv[2]), [int(s) for s in sys.argv[3].split(",")])
finally:
    mode(STDBY); mode(SLEEP); spi.close()
    for p in (NSS, RST, DIO0, DIO1): lgpio.gpio_free(h, p)
    lgpio.gpiochip_close(h)
sys.exit(not ok)
