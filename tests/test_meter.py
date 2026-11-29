# Run on a PC: python3 tests/test_meter.py
# Measures meter latency: squelch opens -> RSSI read + OLED redraw, and
# -> web Server-Sent Event, using the real main.App methods and web server.
import asyncio
import json
import os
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
import builtins  # noqa: E402
builtins.ptr8 = builtins.ptr16 = builtins.ptr32 = object
for name in ("machine", "sa818", "afsk", "station", "display", "net"):
    m = types.ModuleType(name)
    m.Pin = m.SA818 = m.AFSK = m.Station = m.Display = object
    m.reset = lambda: None
    sys.modules[name] = m
import config  # noqa: E402
import web  # noqa: E402

src = open(os.path.join(ROOT, "main.py")).read().split("\napp = App()")[0]
ns = {}
exec(compile(src, "main.py", "exec"), ns)
App = ns["App"]


class Radio:
    transmitting = False
    rssi = 35
    _busy = False
    reads = []
    def busy(self): return self._busy
    def read_rssi(self):
        self.reads.append(time.ticks_ms())
        self.rssi = 100 if self._busy else 35
        return self.rssi


app = App.__new__(App)
app.cfg = config._copy(config.DEFAULTS)
app.radio = Radio()
renders = []
app.display = types.SimpleNamespace(render=lambda: renders.append(time.ticks_ms()))
srv = web.WebServer(app, port=18081)


async def main():
    server = await asyncio.start_server(srv._handle, "127.0.0.1", 18081)
    poller = asyncio.ensure_future(app.poll_radio())
    r, w = await asyncio.open_connection("127.0.0.1", 18081)
    w.write(b"GET /api/live HTTP/1.1\r\n\r\n")
    await w.drain()
    await r.readuntil(b"\r\n\r\n")
    events = []

    async def reader():
        while True:
            line = await r.readline()
            if line.startswith(b"data: "):
                events.append((time.ticks_ms(), json.loads(line[6:])))
    rd = asyncio.ensure_future(reader())
    await asyncio.sleep(2.5)                       # idle: slow polling, meter blank
    assert all(e[1]["s"] == 0 for e in events)
    n_reads, n_events = len(app.radio.reads), len(events)
    t_open = time.ticks_ms()
    app.radio._busy = True                         # signal arrives
    await asyncio.sleep(1.0)
    read_lat = app.radio.reads[n_reads] - t_open
    oled_lat = [x for x in renders if x >= t_open][0] - t_open
    ev = [e for e in events[n_events:] if e[1]["s"] > 0][0]
    sse_lat = ev[0] - t_open
    print("squelch open -> RSSI read %d ms, OLED redraw %d ms, web meter S%d after %d ms"
          % (read_lat, oled_lat, ev[1]["s"], sse_lat))
    reads_open = [x for x in app.radio.reads if x > t_open]
    assert read_lat < 100 and oled_lat < 100 and sse_lat < 250, (read_lat, oled_lat, sse_lat)
    assert len(reads_open) >= 3                    # ~250 ms refresh while open
    t_close = time.ticks_ms()
    app.radio._busy = False
    await asyncio.sleep(0.5)
    ev = [e for e in events if e[0] >= t_close and e[1]["s"] == 0][0]
    print("squelch close -> web meter blank after %d ms" % (ev[0] - t_close))
    assert ev[0] - t_close < 250
    code, d = await srv.api("GET", "/api/meter", {})
    assert code == 200 and set(d) == {"s", "busy", "tx", "rssi", "ch"}
    assert (await srv.api("GET", "/api/live", {}))[0] == 400     # not over BLE
    for t in (rd, poller):
        t.cancel()
    w.close()
    server.close()

asyncio.run(main())
print("METER TESTS PASSED")
