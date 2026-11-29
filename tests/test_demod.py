# Run on a PC: python3 tests/test_demod.py
# Simulates radio audio (AFSK + noise + de-emphasis tilt + clock offset),
# interleaves it with battery samples into an 8 KB ring exactly like the ADC
# DMA does, and feeds it to the real demod_core.demod() in random chunks.
import builtins
import math
import os
import random
import sys
import types
from array import array

mp = types.ModuleType("micropython")
mp.viper = mp.native = lambda f: f
mp.const = lambda x: x
sys.modules["micropython"] = mp
builtins.ptr8 = builtins.ptr16 = builtins.ptr32 = object
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import numpy as np  # noqa: E402
import ax25  # noqa: E402
import demod_core as D  # noqa: E402

FS = 13200
RING = 8192


def synth(tones, baud=1200.0, amp=40.0, tilt_db=0.0, noise=3.0, phase=0.0):
    """Continuous-phase AFSK at FS; tilt_db < 0 attenuates 2200 vs 1200."""
    out, t, ph = [], 0.0, phase
    spb = FS / baud
    n_total = int(len(tones) * spb)
    space_amp = amp * 10 ** (tilt_db / 20)
    for n in range(n_total):
        tone = tones[min(len(tones) - 1, int(n / spb))]
        f = 1200 if tone else 2200
        ph += 2 * math.pi * f / FS
        a = amp if tone else space_amp
        out.append(a * math.sin(ph))
    x = np.array(out) + np.random.normal(0, noise, len(out))
    return x


def to_u8(x):
    return np.clip(np.round(x + 128), 0, 255).astype(np.uint8)


def run_demod(audio_u8, batt=100):
    ring = bytearray(RING)
    st = array("i", [0] * D.ST_LEN)
    D.init_state(st, RING - 1)
    work = bytearray(D.WORK_LEN)
    frames, w, rd = [], 0, 0
    i = 0
    while i < len(audio_u8):
        chunk = random.randint(50, 1500)            # pairs per DMA "tick"
        for s in audio_u8[i:i + chunk]:
            ring[w] = int(s)
            ring[w + 1] = batt
            w = (w + 2) & (RING - 1)
        i += chunk
        n = ((w - rd) & (RING - 1)) >> 1
        st[D.S_START], st[D.S_COUNT], st[D.S_OUT] = rd, n, 0
        D.demod(ring, st, work, D.NSL)
        rd = w
        o, end = D.OUT_BASE, D.OUT_BASE + st[D.S_OUT]
        while o < end:
            ln = work[o] | (work[o + 1] << 8)
            frames.append((bytes(work[o + 3:o + 3 + ln]), work[o + 2]))
            o += 3 + ln
    assert st[D.S_BSUM] // st[D.S_BN] == batt
    return frames


def packet(n):
    info = "!1827.93N/06606.34W[Test packet %d with some text 0123456789" % n
    return ax25.build_ui_frame("KP4XYZ-%d" % (n % 16), "APZPIC", ["WIDE1-1", "WIDE2-1"], info)


random.seed(1)
np.random.seed(1)
cases = [
    ("clean, flat", dict(), 0),
    ("noisy (SNR ~16 dB)", dict(noise=6.0), 0),
    ("de-emphasis -6 dB on 2200", dict(tilt_db=-6.0, noise=3.0), 0),
    ("pre-emphasis +4 dB on 2200", dict(tilt_db=4.0, noise=3.0), 0),
    ("clock +0.5 % fast, low level", dict(baud=1206.0, amp=15.0, noise=1.5), 0),
    ("clock -0.5 % slow", dict(baud=1194.0, noise=3.0), 0),
]
total_ok = 0
for name, kw, _ in cases:
    frames_sent = [packet(k) for k in range(5)]
    audio = [np.random.normal(0, kw.get("noise", 3.0), 3000)]
    for f in frames_sent:
        tones = ax25.to_tones(f, 30, 3)
        audio.append(synth(tones, phase=random.random() * 6, **kw))
        audio.append(np.random.normal(0, kw.get("noise", 3.0), random.randint(500, 3000)))
    got = run_demod(to_u8(np.concatenate(audio)))
    uniq = []
    for data, sl in got:
        if data not in uniq:
            uniq.append(data)
    ok = sum(1 for f in frames_sent if bytes(f[:-2]) in uniq)
    bad = [u for u in uniq if u not in [bytes(f[:-2]) for f in frames_sent]]
    slicers = sorted(set(sl for _, sl in got))
    print("%-32s decoded %d/5  false %d  slicers used %s" % (name, ok, len(bad), slicers))
    assert not bad
    total_ok += ok

# decoded frame parses back
p = ax25.decode_frame(bytes(packet(3)[:-2]), has_fcs=False)
print("parsed:", ax25.tnc2(p))
assert total_ok >= 28, total_ok
print("DEMOD TESTS PASSED (%d/30 frames)" % total_ok)
