# Run on a PC: python3 tests/test_ax25.py
# Checks the CRC, then encodes an APRS packet to tones, synthesises the audio
# exactly like afsk.py does, demodulates it and parses the frame back.
import math
import os
import sys
import types

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import ax25  # noqa: E402

# aprs.py imports asyncio/time only, fine on CPython; patch ticks for import
import time  # noqa: E402
time.ticks_ms = lambda: 0
time.ticks_add = lambda a, b: a + b
time.ticks_diff = lambda a, b: a - b
import aprs  # noqa: E402

import numpy as np  # noqa: E402

# 1) CRC-16/X.25 check value
assert ax25.crc16_x25(b"123456789") == 0x906E, hex(ax25.crc16_x25(b"123456789"))

# 2) Lat/lon formatting
assert aprs.fmt_lat(18.4655) == "1827.93N", aprs.fmt_lat(18.4655)
assert aprs.fmt_lon(-66.1057) == "06606.34W", aprs.fmt_lon(-66.1057)
assert aprs.fmt_lat(-33.99999) == "3400.00S"
info = aprs.position_uncompressed(18.4655, -66.1057, "/", "[", "Pico+SA818")
assert info == "!1827.93N/06606.34W[Pico+SA818", info

frame = ax25.build_ui_frame("KP4XYZ-7", "APZPIC", ["WIDE1-1", "WIDE2-1"], info)
tones = ax25.to_tones(frame, ax25.flags_for_ms(300), 3)

# 3) synthesise audio as afsk.py does (16-bit phase acc, 256-entry table)
FS, SPB = 26400, 22
inc_m, inc_s = (1200 * 65536) // FS, (2200 * 65536) // FS
amp = 60 * 127 // 100
table = [128 + int(amp * math.sin(2 * math.pi * i / 256)) for i in range(256)]
phase, samples = 0, []
for t in tones:
    inc = inc_m if t else inc_s
    for _ in range(SPB):
        phase = (phase + inc) & 0xFFFF
        samples.append(table[phase >> 8])
x = np.array(samples, float) - 128

# 4) demodulate: correlate each bit window with 1200 and 2200 Hz
n = np.arange(SPB)
def energy(seg, f):
    return abs(np.sum(seg * np.exp(-2j * np.pi * f * n / FS)))
rx_tones = [1 if energy(x[i*SPB:(i+1)*SPB], 1200) > energy(x[i*SPB:(i+1)*SPB], 2200) else 0
            for i in range(len(tones))]
assert rx_tones == list(tones), "tone demod mismatch"

# 5) NRZI decode, find flags, unstuff, check FCS
bits, prev = [], 1
for t in rx_tones:
    bits.append(1 if t == prev else 0)
    prev = t
s = "".join(map(str, bits))
flag = "01111110"
start = s.rfind(flag, 0, len(s) // 2) + 8
# last preamble flag: scan forward while flags repeat
while s[start:start+8] == flag:
    start += 8
end = s.find(flag, start)
payload, ones, out = s[start:end], 0, []
i = 0
while i < len(payload):
    b = payload[i]
    out.append(b)
    if b == "1":
        ones += 1
        if ones == 5:
            i += 1          # skip stuffed 0
            ones = 0
    else:
        ones = 0
    i += 1
assert len(out) % 8 == 0, len(out)
data = bytes(int("".join(out[k:k+8])[::-1], 2) for k in range(0, len(out), 8))
assert data == bytes(frame), "frame mismatch"
assert ax25.crc16_x25(data[:-2]) == data[-2] | (data[-1] << 8)

# parse addresses back to text
def call(b):
    c = "".join(chr(ch >> 1) for ch in b[:6]).strip()
    ssid = (b[6] >> 1) & 15
    return c + ("-%d" % ssid if ssid else "")
addrs, k = [], 0
while True:
    addrs.append(call(data[k:k+7]))
    last = data[k+6] & 1
    k += 7
    if last:
        break
text = "%s>%s,%s:%s" % (addrs[1], addrs[0], ",".join(addrs[2:]), data[k+2:-2].decode())
print("decoded:", text)
assert text == "KP4XYZ-7>APZPIC,WIDE1-1,WIDE2-1:" + info
print("frame %d bytes, %d tone bits, %.2f s on air" % (len(frame), len(tones), len(tones) / 1200))
print("ALL TESTS PASSED")
