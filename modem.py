# modem.py - APRS receive: free-running ADC (round-robin audio + battery)
# streamed by DMA into an aligned ring buffer, decoded by demod_core.
import array
import asyncio
import machine
import rp2
import sys
import time
import uctypes
import demod_core as D

_RP2350 = "RP2350" in sys.implementation._machine
_ADC = 0x400A0000 if _RP2350 else 0x4004C000
_DREQ_ADC = 48 if _RP2350 else 36
_COUNT = 0x0FFFFFFF if _RP2350 else 0x3FFFFFFF
RING_BITS = 13
RING = 1 << RING_BITS                      # 8 KB = 310 ms of audio
assert RING - 1 == D.RING_MASK
# ADC clock 48 MHz -> 26400 conversions/s (13200 audio + 13200 battery)
_DIV = (1817 << 8) | 46


class Modem:
    def __init__(self, app, audio_pin=26, batt_pin=27):
        self.app = app
        self.ch_audio = audio_pin - 26
        self.ch_batt = batt_pin - 26
        machine.ADC(audio_pin)                  # put pins in analog mode
        machine.ADC(batt_pin)
        self._raw = bytearray(RING * 2)
        a = uctypes.addressof(self._raw)
        off = (-a) & (RING - 1)
        self.ring = memoryview(self._raw)[off:off + RING]
        self.ring_addr = a + off
        self.st = array.array("i", [0] * D.ST_LEN)
        D.init_state(self.st, RING - 1)
        self.work = bytearray(D.WORK_LEN)
        self.dma = rp2.DMA()
        self.rd = 0
        self.level = 0                          # audio peak, % of full scale
        self.batt_v = None
        self.frames = 0
        self.listeners = []                     # web audio streams (lists of chunks)
        self.batt_mode = None
        self._recent = []
        self.start()

    def start(self):
        m = machine.mem32
        m[_ADC + 0x00] = 1                      # EN, stop conversions
        m[_ADC + 0x08] = 0
        for _ in range(8):
            m[_ADC + 0x0C]                      # drain FIFO
        self.dma.active(0)
        ctrl = self.dma.pack_ctrl(size=0, inc_read=False, inc_write=True,
                                  ring_size=RING_BITS, ring_sel=True,
                                  treq_sel=_DREQ_ADC, irq_quiet=True)
        self.dma.config(read=_ADC + 0x0C, write=self.ring_addr, count=_COUNT,
                        ctrl=ctrl, trigger=True)
        m[_ADC + 0x10] = _DIV
        # FCS: EN | SHIFT(8-bit) | DREQ_EN | clear UNDER/OVER | THRESH=1
        m[_ADC + 0x08] = 1 | 2 | 8 | 0xC00 | (1 << 24)
        # Battery channel only when telemetry is on: alternating with an
        # unwired/floating GP27 leaks hum into the audio. Audio-only mode
        # samples GP26 twice per slot (26.4 kHz) and averages the pairs.
        self.batt_mode = bool(self.app.cfg["aprs"]["telem"])
        rrobin = (1 << self.ch_audio) | ((1 << self.ch_batt) if self.batt_mode else 0)
        # CS: EN | START_MANY | AINSEL=audio | RROBIN (audio first -> even bytes)
        m[_ADC + 0x00] = 1 | 8 | (self.ch_audio << 12) | (rrobin << 16)
        self.rd = 0

    def _widx(self):
        return (self.dma.write - self.ring_addr) & (RING - 1) & ~1

    async def run(self):
        st, work = self.st, self.work
        while True:
            await asyncio.sleep_ms(25)
            if self.dma.count < 50000 or self.batt_mode != bool(self.app.cfg["aprs"]["telem"]):
                self.start()
                continue
            w = self._widx()
            if self.app.radio.transmitting:
                self.rd = w                     # skip our own TX period
                continue
            n = ((w - self.rd) & (RING - 1)) >> 1
            if not n:
                continue
            if self.listeners:
                chunk = bytearray(n)
                (D.copy_audio if self.batt_mode else D.copy_audio_avg)(self.ring, chunk, self.rd, n)
                for q in self.listeners:
                    if len(q) < 40:             # ~1 s backlog max per listener
                        q.append(chunk)
            st[D.S_START], st[D.S_COUNT], st[D.S_OUT] = self.rd, n, 0
            D.demod(self.ring, st, work, D.NSL)
            self.rd = w
            if st[D.S_BN] >= 13200:            # once a second
                avg = st[D.S_BSUM] / st[D.S_BN]
                self.batt_v = (avg / 255 * 3.3 * self.app.cfg["aprs"]["batt_divider"]
                               if self.batt_mode else None)
                self.level = st[D.S_PEAK] * 100 // 128
                st[D.S_BSUM] = st[D.S_BN] = st[D.S_PEAK] = 0
            if st[D.S_OUT]:
                self._frames()

    def _frames(self):
        now = time.ticks_ms()
        self._recent = [r for r in self._recent if time.ticks_diff(now, r[0]) < 1500]
        o, end = D.OUT_BASE, D.OUT_BASE + self.st[D.S_OUT]
        while o < end:
            ln = self.work[o] | (self.work[o + 1] << 8)
            data = bytes(self.work[o + 3:o + 3 + ln])
            o += 3 + ln
            if any(r[1] == data for r in self._recent):
                continue                        # same frame from another slicer
            self._recent.append((now, data))
            self.frames += 1
            try:
                if self.app.tnc:
                    self.app.tnc.on_rx(data)
                self.app.station.on_frame(data)
            except Exception as e:
                print("rx frame error:", e)
