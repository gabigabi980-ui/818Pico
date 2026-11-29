# Run on a PC: python3 tests/test_ptt.py
# Web push-to-talk: WebSocket handshake/frames, full PTT flow through the real
# web server + main.App.voice_key, safety watchdogs, tokens, and the DMA voice
# player's buffering logic (with a simulated DMA channel).
import asyncio
import builtins
import hashlib
import json
import os
import random
import sys
import time
import types

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, ROOT)
t0 = time.monotonic()
time.ticks_ms = lambda: int((time.monotonic() - t0) * 1000)
time.ticks_add = lambda a, b: a + b
time.ticks_diff = lambda a, b: a - b
asyncio.sleep_ms = lambda ms: asyncio.sleep(ms / 1000)
mp = types.ModuleType("micropython")
mp.viper = mp.native = lambda f: f
mp.const = lambda x: x
sys.modules["micropython"] = mp
builtins.ptr8 = builtins.ptr16 = builtins.ptr32 = object
for name in ("sa818", "afsk", "station", "display", "net"):
    m = types.ModuleType(name)
    m.SA818 = m.AFSK = m.Station = m.Display = object
    sys.modules[name] = m
mach = types.ModuleType("machine")
mach.Pin = object
mach.reset = lambda: None
mach.mem32 = {}
mach.freq = lambda: 125_000_000
sys.modules["machine"] = mach

import ws  # noqa: E402
import config  # noqa: E402
import web  # noqa: E402

# ---- RFC 6455 handshake vector + SHA-1 fallback
assert ws.accept_key("dGhlIHNhbXBsZSBub25jZQ==") == b"s3pPLMBiTxaQ9kYGzzhZRbK+xOo="
for n in (0, 1, 55, 56, 64, 100, 1000):
    d = bytes(random.getrandbits(8) for _ in range(n))
    assert ws._sha1_py(d) == hashlib.sha1(d).digest()

# ---- main.App.voice_key (real code)
src = open(os.path.join(ROOT, "main.py")).read().split("\napp = App()")[0]
ns = {}
exec(compile(src, "main.py", "exec"), ns)
App = ns["App"]


class Radio:
    transmitting = False
    def tx(self, on): self.transmitting = on
    def busy(self): return False


class FakePlayer:
    def __init__(self): self.active, self.fed, self.starts = False, bytearray(), 0
    def start(self): self.active, self.starts = True, self.starts + 1
    def stop(self): self.active = False
    def feed(self, d): self.fed += d
    def buffered_ms(self): return 0
    async def run(self):
        while self.active:
            await asyncio.sleep(0.01)


app = App.__new__(App)
app.cfg = config._copy(config.DEFAULTS)
app.cfg["radio"]["tot"] = 3
app.radio = Radio()
app.voice_tx, app.voice_src, app.tx_start = False, None, 0
app.voice = FakePlayer()
flashes = []
app.display = types.SimpleNamespace(flash=lambda t, ms=0: flashes.append(t), render=lambda: None)
srv = web.WebServer(app, port=18082)


# ---- minimal WebSocket client
async def ws_connect(path="/ws/ptt"):
    r, w = await asyncio.open_connection("127.0.0.1", 18082)
    w.write(("GET %s HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
             "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\n\r\n" % path).encode())
    await w.drain()
    head = await asyncio.wait_for(r.readuntil(b"\r\n\r\n"), 2)
    return r, w, head


def cframe(op, payload):
    mask = os.urandom(4)
    n = len(payload)
    head = bytes((0x80 | op, 0x80 | n)) if n < 126 else bytes((0x80 | op, 0x80 | 126, n >> 8, n & 0xFF))
    return head + mask + bytes(b ^ mask[i & 3] for i, b in enumerate(payload))


async def recv_json(r, timeout=3):
    op, data = await asyncio.wait_for(ws.read_frame(r), timeout)
    assert op == ws.OP_TEXT
    return json.loads(data)


async def main():
    server = await asyncio.start_server(srv._handle, "127.0.0.1", 18082)

    # 1) normal transmission
    r, w, head = await ws_connect()
    assert b"101 Switching Protocols" in head and b"s3pPLMBiTxaQ9kYGzzhZRbK+xOo=" in head, head
    hello = await recv_json(r)
    assert hello == {"tx": False, "rate": 8000, "tot": 3}
    w.write(cframe(ws.OP_TEXT, b"ptt:1"))
    await w.drain()
    assert (await recv_json(r)) == {"tx": True}
    assert app.radio.transmitting and app.voice_src == "web" and app.voice.active
    audio = bytes(range(256)) * 5
    for i in range(0, len(audio), 320):
        w.write(cframe(ws.OP_BIN, audio[i:i + 320]))
    await w.drain()
    await asyncio.sleep(0.1)
    assert bytes(app.voice.fed) == audio
    # hardware button can't steal it; APRS can't key over it
    assert app.voice_key(True, "button").startswith("PTT already in use")
    w.write(cframe(ws.OP_TEXT, b"ptt:0"))
    await w.drain()
    assert (await recv_json(r)) == {"tx": False}
    assert not app.radio.transmitting and app.voice_src is None and not app.voice.active

    # 2) a second browser is refused while the first is connected
    r2, w2, head2 = await ws_connect()
    assert b"409" in head2
    w2.close()

    # 3) audio stall -> automatic unkey
    w.write(cframe(ws.OP_TEXT, b"ptt:1"))
    await w.drain()
    assert (await recv_json(r))["tx"] is True
    t = time.monotonic()
    m = await recv_json(r)
    assert m["tx"] is False and "audio stopped" in m["reason"], m
    assert 0.9 < time.monotonic() - t < 1.6 and not app.radio.transmitting

    # 4) time-out timer (3 s) while audio keeps flowing
    w.write(cframe(ws.OP_TEXT, b"ptt:1"))
    await w.drain()
    assert (await recv_json(r))["tx"] is True
    t = time.monotonic()

    async def talk():
        while True:
            w.write(cframe(ws.OP_BIN, b"\x80" * 320))
            await w.drain()
            await asyncio.sleep(0.04)
    tk = asyncio.ensure_future(talk())
    m = await recv_json(r, 6)
    tk.cancel()
    assert m["reason"] == "time-out timer" and 2.9 < time.monotonic() - t < 3.5, m
    assert not app.radio.transmitting and "TIME OUT" in flashes

    # 5) browser disconnects while keyed -> unkey immediately
    w.write(cframe(ws.OP_TEXT, b"ptt:1"))
    await w.drain()
    assert (await recv_json(r))["tx"] is True
    w.close()
    await asyncio.sleep(0.2)
    assert not app.radio.transmitting and not srv.ptt_busy

    # 6) APRS transmitting -> keying refused with a message
    r, w, _ = await ws_connect()
    await recv_json(r)
    app.radio.transmitting = True
    w.write(cframe(ws.OP_TEXT, b"ptt:1"))
    await w.drain()
    m = await recv_json(r)
    assert m["tx"] is False and "APRS" in m["error"], m
    app.radio.transmitting = False
    w.close()
    await asyncio.sleep(0.1)

    # 7) web password: plain connect refused, one-time token accepted
    app.cfg["web"]["password"] = "pw"
    _, w3, head3 = await ws_connect()
    assert b"401" in head3
    w3.close()
    tok = srv._new_token()
    r4, w4, head4 = await ws_connect("/ws/ptt?t=" + tok)
    assert b"101" in head4
    w4.close()
    await asyncio.sleep(0.1)
    _, w5, head5 = await ws_connect("/ws/ptt?t=" + tok)          # token is single-use
    assert b"401" in head5
    w5.close()
    app.cfg["web"]["password"] = ""
    server.close()

asyncio.run(main())
print("PTT flow ok: handshake, audio relay, arbitration, 409, stall/TOT/disconnect unkey, APRS lockout, tokens")

# ---- VoicePlayer buffering with a simulated DMA channel (8 kHz)
rp2 = types.ModuleType("rp2")
clock = {"t": 0.0}


class FakeDMA:
    def __init__(self): self.on, self.t_start = False, 0.0
    def pack_ctrl(self, **kw): self.kw = kw; return 0
    def active(self, v=None):
        if v is not None:
            self.on = bool(v)
        return self.on
    def config(self, read, write, count, ctrl, trigger):
        self.count0, self.t_start, self.on = count, clock["t"], True
        self.read, self.write = read, write
    @property
    def count(self): return self.count0 - int((clock["t"] - self.t_start) * 8000)
rp2.DMA = FakeDMA
sys.modules["rp2"] = rp2
uct = types.ModuleType("uctypes")
uct.addressof = lambda b: 0x20010123
sys.modules["uctypes"] = uct
sys.implementation._machine = "Raspberry Pi Pico W with RP2040"
import voice  # noqa: E402

idle = []
p = voice.VoicePlayer(0x400500A0, lambda: idle.append(1))
assert p.addr % 4096 == 0 and p.addr >= 0x20010123
p.start()
p.ring = memoryview(p._raw)[p.addr - 0x20010123:][:4096].cast("H")     # u16 view (viper ptr16)
voice.fill_u16(p.ring, 0, voice.NSAMP, 128)
assert p.dma.kw["treq_sel"] == 59 and p.dma.kw["size"] == 1 and p.dma.kw["ring_size"] == 12
assert mach.mem32[0x50000000 + 0x420] == (1 << 16) | 15625            # 125 MHz * 1/15625 = 8 kHz
assert p.dma.write == 0x400500A0
# steady stream: 40 ms chunks arriving on time -> no underruns, latency ~120 ms
for k in range(50):
    clock["t"] += 0.04
    p.feed(bytes([(k * 3) & 0xFF]) * 320)
assert p.underruns == 0 and p.dropped == 0 and 100 <= p.buffered_ms() <= 160, (p.underruns, p.buffered_ms())
# the samples just written sit right ahead of the DMA read position
r = p.played()
last = bytes([(49 * 3) & 0xFF])[0]
assert p.ring[(p.w - 1) & voice.MASK] == last and p.ring[(p.w - 320) & voice.MASK] == last
# network stall of 0.5 s: the background pad keeps silence ahead (no stale replay)
for _ in range(50):
    clock["t"] += 0.01
    p._keep_ahead(p.played())
r = p.played()
assert all(p.ring[(r + i) & voice.MASK] == 128 for i in range(voice.LOW)), "stale audio ahead"
assert p.underruns >= 1
# burst after the stall: excess beyond ~212 ms is dropped to keep latency low
for _ in range(12):
    p.feed(b"\x90" * 320)
assert p.dropped > 0 and p.buffered_ms() <= 215
p.stop()
assert not p.dma.on and idle == [1]
print("voice player ok: 8 kHz DMA pacing, steady latency %d ms, stall padding, overflow drop" % 120)
print("PTT TESTS PASSED")
