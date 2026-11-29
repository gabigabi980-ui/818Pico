# afsk.py - Bell 202 AFSK (1200/2200 Hz, 1200 baud) generator using PWM
# A viper loop paced by the hardware microsecond timer writes the PWM
# compare register directly; an RC low-pass filter turns PWM into audio.
import array
import machine
import math
import micropython
import sys

_RP2350 = "RP2350" in sys.implementation._machine
_PWM_BASE = 0x400A8000 if _RP2350 else 0x40050000
_TIMERAWL = (0x400B0000 if _RP2350 else 0x40054000) + 0x28

SAMPLE_RATE = 26400                    # 22 samples per bit
SPB = SAMPLE_RATE // 1200
PERIOD_Q8 = (1000000 * 256) // SAMPLE_RATE
INC_MARK = (1200 * 65536) // SAMPLE_RATE
INC_SPACE = (2200 * 65536) // SAMPLE_RATE
IDLE = 128


@micropython.viper
def _play(tones: ptr8, n: int, sine: ptr8, p: ptr32):
    # viper functions take at most 4 arguments, so settings come in p[]
    cc = ptr32(p[0])
    shift = p[1]
    tmr = ptr32(p[2])
    period_q8 = p[3]
    spb = p[4]
    inc_m = p[5]
    inc_s = p[6]
    phase = 0
    k = 0
    t0 = tmr[0]
    i = 0
    while i < n:
        inc = inc_m if tones[i] else inc_s
        s = 0
        while s < spb:
            phase = (phase + inc) & 0xFFFF
            v = sine[phase >> 8]
            target = k * period_q8
            while ((tmr[0] - t0) << 8) < target:
                pass
            cc[0] = v << shift
            k += 1
            s += 1
        i += 1


class AFSK:
    def __init__(self, pin_num, level=60):
        self.pin = pin_num
        self.pwm = machine.PWM(machine.Pin(pin_num))
        self.pwm.freq(100000)
        slice_ = (pin_num >> 1) & 7
        base = _PWM_BASE + slice_ * 0x14
        self.cc_addr = base + 0x0C
        self.shift = 16 if (pin_num & 1) else 0
        machine.mem32[base + 0x04] = 1 << 4          # DIV = 1.0
        machine.mem32[base + 0x10] = 255             # TOP = 255 -> ~490 kHz carrier
        machine.mem32[base + 0x00] |= 1              # enable slice
        self.sine = bytearray(256)
        self.set_level(level)
        self.idle()

    def set_level(self, pct):
        amp = max(5, min(100, int(pct))) * 127 // 100
        for i in range(256):
            self.sine[i] = IDLE + int(amp * math.sin(2 * math.pi * i / 256))

    def idle(self):
        machine.mem32[self.cc_addr] = IDLE << self.shift

    def play(self, tones, disable_irq=True):
        p = array.array("i", (self.cc_addr, self.shift, _TIMERAWL, PERIOD_Q8,
                              SPB, INC_MARK, INC_SPACE))
        st = machine.disable_irq() if disable_irq else None
        try:
            _play(tones, len(tones), self.sine, p)
        finally:
            if st is not None:
                machine.enable_irq(st)
            self.idle()
