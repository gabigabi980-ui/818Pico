# voice.py - stream voice audio (from the browser mic) into the SA818 MIC_IN.
# Samples (u8, 8 kHz) go into an aligned ring buffer that a DMA channel feeds
# to the PWM compare register of the AFSK pin (GP15 -> RC filter -> MIC_IN),
# paced by DMA pacing timer 0 at exactly 8 kHz. Runs in the background, so
# Wi-Fi, the web server and the OLED keep working while you talk.
import asyncio
import machine
import micropython
import rp2
import sys
import uctypes
from micropython import const

_RP2350 = "RP2350" in sys.implementation._machine
_DMA_BASE = const(0x50000000)
_TIMER0 = 0x440 if _RP2350 else 0x420     # DMA pacing timer 0 (X/Y fraction)
_DREQ_TIMER0 = const(59)                  # 0x3b on RP2040 and RP2350
_COUNT = 0x0FFFFFFF if _RP2350 else 0x3FFFFFFF

RATE = const(8000)
RING_BITS = const(12)                     # 4096 bytes = 2048 u16 samples = 256 ms
NSAMP = const(2048)
MASK = const(2047)
PREBUF = const(960)                       # 120 ms head start (also TX settle time)
LOW = const(240)                          # < 30 ms ahead -> pad with silence
MAXAHEAD = const(1700)                    # > 212 ms ahead -> drop (keeps latency low)
IDLE = const(128)


@micropython.viper
def put_u16(ring: ptr16, src: ptr8, start: int, n: int):
    i = 0
    while i < n:
        ring[(start + i) & MASK] = src[i]
        i += 1


@micropython.viper
def fill_u16(ring: ptr16, start: int, n: int, v: int):
    i = 0
    while i < n:
        ring[(start + i) & MASK] = v
        i += 1


class VoicePlayer:
    def __init__(self, cc_addr, idle_cb):
        self.cc = cc_addr                 # PWM CC register of the AFSK pin
        self.idle_cb = idle_cb
        size = NSAMP * 2
        self._raw = bytearray(size * 2)
        a = uctypes.addressof(self._raw)
        off = (-a) & (size - 1)
        self.ring = memoryview(self._raw)[off:off + size]
        self.addr = a + off
        self.dma = None
        self.active = False
        self.w = 0                        # write position, in samples since start
        self.underruns = 0
        self.dropped = 0

    def played(self):
        return _COUNT - self.dma.count

    def start(self):
        fill_u16(self.ring, 0, NSAMP, IDLE)
        if self.dma is None:
            self.dma = rp2.DMA()
        self.dma.active(0)
        machine.mem32[_DMA_BASE + _TIMER0] = (1 << 16) | (machine.freq() // RATE)
        ctrl = self.dma.pack_ctrl(size=1, inc_read=True, inc_write=False,
                                  ring_size=RING_BITS, ring_sel=False,
                                  treq_sel=_DREQ_TIMER0, irq_quiet=True)
        self.w = PREBUF
        self.underruns = self.dropped = 0
        # 16-bit writes to the 32-bit CC register are replicated to both
        # halves, so channel A and B both get the sample (GP14 is unused).
        self.dma.config(read=self.addr, write=self.cc, count=_COUNT, ctrl=ctrl, trigger=True)
        self.active = True

    def _keep_ahead(self, r):
        """If the write position fell behind (network stall), pad with silence
        so the DMA never replays stale audio from the previous lap."""
        if self.w < r + LOW:
            s = self.w if self.w > r else r
            n = r + 2 * LOW - s
            fill_u16(self.ring, s, n, IDLE)
            self.w = r + 2 * LOW
            self.underruns += 1

    def feed(self, data):
        if not self.active:
            return
        r = self.played()
        self._keep_ahead(r)
        n = len(data)
        if self.w + n - r > MAXAHEAD:
            self.dropped += 1
            return
        put_u16(self.ring, data, self.w, n)
        self.w += n

    def buffered_ms(self):
        return max(0, self.w - self.played()) * 1000 // RATE if self.active else 0

    async def run(self):
        while self.active:
            self._keep_ahead(self.played())
            await asyncio.sleep_ms(10)

    def stop(self):
        self.active = False
        if self.dma:
            self.dma.active(0)
        self.idle_cb()
