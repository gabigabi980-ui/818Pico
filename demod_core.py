# demod_core.py - Bell 202 AFSK demodulator + HDLC deframer (viper)
#
# Input: interleaved 8-bit ADC ring  [audio, batt, audio, batt, ...] at
# 2 x 13200 S/s. Per audio sample: DC removal, sliding one-bit (11 sample)
# I/Q correlators at 1200 and 2200 Hz, then NSL parallel "slicers" that
# compare mark vs space energy with different gains (copes with de-emphasis
# / pre-emphasis tilt), each with its own bit-clock PLL, NRZI decoder,
# HDLC flag/bit-stuff handling and CRC check. Good frames (without FCS)
# are copied to the output area of `work` as [len_lo, len_hi, slicer, data].
#
# Integer-only and bounded, so the same code also runs under CPython for
# testing (see tests/test_demod.py).
import micropython
from micropython import const

S_START = const(0)
S_COUNT = const(1)
S_MASK = const(2)
S_OUT = const(3)
S_DC = const(4)
S_N11 = const(5)
S_N6 = const(6)
S_W = const(7)
S_IM = const(8)
S_QM = const(9)
S_IS = const(10)
S_QS = const(11)
S_BSUM = const(12)
S_BN = const(13)
S_PEAK = const(14)
T_C12 = const(20)
T_S12 = const(31)
T_C22 = const(42)
T_S22 = const(48)
H_MI = const(60)
H_MQ = const(71)
H_SI = const(82)
H_SQ = const(93)
SL_BASE = const(110)
SL_SIZE = const(10)
NSL = const(4)
ST_LEN = const(150)
FRMAX = const(340)
OUT_BASE = const(1360)        # NSL * FRMAX
OUT_MAX = const(1500)
WORK_LEN = const(2860)        # OUT_BASE + OUT_MAX
PLL_STEP = const(5958)        # 65536 * 1200 / 13200
GAINS = (10, 16, 28, 48)      # space-energy weight, 16 = 1.0
RING_MASK = const(8191)       # modem.RING - 1 (8 KB ring)


@micropython.viper
def copy_audio_avg(ring: ptr8, out: ptr8, start: int, n: int):
    """Audio-only ADC mode: both bytes of each pair are audio; average them
    (2x oversampling: lower noise and a gentle anti-alias low-pass)."""
    i = 0
    idx = start
    while i < n:
        out[i] = (int(ring[idx]) + int(ring[(idx + 1) & RING_MASK])) >> 1
        idx = (idx + 2) & RING_MASK
        i += 1


@micropython.viper
def copy_audio(ring: ptr8, out: ptr8, start: int, n: int):
    """Copy n audio samples (even bytes, wrapping) from the ADC ring."""
    i = 0
    idx = start
    while i < n:
        out[i] = ring[idx]
        idx = (idx + 2) & RING_MASK
        i += 1


def init_state(st, ring_mask):
    import math
    for i in range(len(st)):
        st[i] = 0
    st[S_MASK] = ring_mask
    for i in range(11):
        st[T_C12 + i] = int(round(32 * math.cos(2 * math.pi * i / 11)))
        st[T_S12 + i] = int(round(32 * math.sin(2 * math.pi * i / 11)))
    for i in range(6):
        st[T_C22 + i] = int(round(32 * math.cos(2 * math.pi * i / 6)))
        st[T_S22 + i] = int(round(32 * math.sin(2 * math.pi * i / 6)))
    st[S_DC] = 128 << 7
    for k in range(NSL):
        st[SL_BASE + k * SL_SIZE] = GAINS[k]


@micropython.viper
def demod(ring: ptr8, st: ptr32, work: ptr8, nsl: int) -> int:
    idx = st[S_START]
    cnt = st[S_COUNT]
    mask = st[S_MASK]
    dc = st[S_DC]
    n11 = st[S_N11]
    n6 = st[S_N6]
    w = st[S_W]
    im = st[S_IM]
    qm = st[S_QM]
    is_ = st[S_IS]
    qs = st[S_QS]
    bsum = st[S_BSUM]
    bn = st[S_BN]
    peak = st[S_PEAK]
    outp = st[S_OUT]
    nfr = 0
    while cnt > 0:
        s = int(ring[idx])
        bsum += int(ring[(idx + 1) & mask])
        bn += 1
        idx = (idx + 2) & mask
        cnt -= 1
        dc = dc + s - (dc >> 7)
        x = s - (dc >> 7)
        if x > peak:
            peak = x
        elif 0 - x > peak:
            peak = 0 - x
        a = x * st[T_C12 + n11]
        im += a - st[H_MI + w]
        st[H_MI + w] = a
        a = x * st[T_S12 + n11]
        qm += a - st[H_MQ + w]
        st[H_MQ + w] = a
        a = x * st[T_C22 + n6]
        is_ += a - st[H_SI + w]
        st[H_SI + w] = a
        a = x * st[T_S22 + n6]
        qs += a - st[H_SQ + w]
        st[H_SQ + w] = a
        w += 1
        if w >= 11:
            w = 0
        n11 += 1
        if n11 >= 11:
            n11 = 0
        n6 += 1
        if n6 >= 6:
            n6 = 0
        m1 = im >> 4
        m2 = qm >> 4
        s1 = is_ >> 4
        s2 = qs >> 4
        em = (m1 * m1 + m2 * m2) * 16
        es = s1 * s1 + s2 * s2
        k = 0
        while k < nsl:
            b = SL_BASE + k * SL_SIZE
            raw = 0
            if em > es * st[b]:
                raw = 1
            pll = st[b + 1]
            if raw != st[b + 2]:
                st[b + 2] = raw
                if st[b + 8]:
                    pll = (pll * 3) >> 2
                else:
                    pll = pll >> 1
            pll += PLL_STEP
            if pll >= 32768:
                pll -= 65536
                bit = 0
                if raw == st[b + 3]:
                    bit = 1
                st[b + 3] = raw
                ones = st[b + 4]
                app = -1
                if bit:
                    ones += 1
                    if ones > 6:
                        st[b + 8] = 0
                        ones = 7
                    elif st[b + 8]:
                        app = 1
                else:
                    if ones == 6:
                        flen = st[b + 6]
                        if st[b + 8] and st[b + 5] == 7 and flen >= 18:
                            fb = k * FRMAX
                            crc = 0xFFFF
                            i = 0
                            while i < flen - 2:
                                crc ^= int(work[fb + i])
                                j = 0
                                while j < 8:
                                    if crc & 1:
                                        crc = (crc >> 1) ^ 0x8408
                                    else:
                                        crc = crc >> 1
                                    j += 1
                                i += 1
                            crc ^= 0xFFFF
                            got = int(work[fb + flen - 2]) | (int(work[fb + flen - 1]) << 8)
                            ln = flen - 2
                            if crc == got and outp + ln + 3 <= OUT_MAX:
                                o = OUT_BASE + outp
                                work[o] = ln & 0xFF
                                work[o + 1] = ln >> 8
                                work[o + 2] = k
                                i = 0
                                while i < ln:
                                    work[o + 3 + i] = work[fb + i]
                                    i += 1
                                outp += ln + 3
                                nfr += 1
                        st[b + 8] = 1
                        st[b + 6] = 0
                        st[b + 5] = 0
                        st[b + 7] = 0
                    elif ones != 5 and st[b + 8]:
                        app = 0
                    ones = 0
                st[b + 4] = ones
                if app >= 0:
                    bc = st[b + 5]
                    cur = st[b + 7] | (app << bc)
                    bc += 1
                    if bc == 8:
                        fl = st[b + 6]
                        if fl < FRMAX:
                            work[k * FRMAX + fl] = cur
                            st[b + 6] = fl + 1
                        else:
                            st[b + 8] = 0
                        cur = 0
                        bc = 0
                    st[b + 5] = bc
                    st[b + 7] = cur
            st[b + 1] = pll
            k += 1
    st[S_START] = idx
    st[S_DC] = dc
    st[S_N11] = n11
    st[S_N6] = n6
    st[S_W] = w
    st[S_IM] = im
    st[S_QM] = qm
    st[S_IS] = is_
    st[S_QS] = qs
    st[S_BSUM] = bsum
    st[S_BN] = bn
    st[S_PEAK] = peak
    st[S_OUT] = outp
    return nfr
