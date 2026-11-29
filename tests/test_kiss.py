# Run on a PC: python3 tests/test_kiss.py
# KISS codec, TNC hub (host -> TX queue, RX -> hosts) and the BLE transport
# against a mock `bluetooth` module that mimics MicroPython's BLE API.
import asyncio
import os
import sys
import time
import types

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
time.ticks_ms = lambda: 0
time.ticks_add = lambda a, b: a + b
time.ticks_diff = lambda a, b: a - b
asyncio.sleep_ms = lambda ms: asyncio.sleep(0)

# ---- mock MicroPython bluetooth + micropython
mp = types.ModuleType("micropython"); mp.const = lambda x: x; mp.viper = mp.native = lambda f: f; sys.modules["micropython"] = mp
import builtins; builtins.ptr8 = builtins.ptr16 = builtins.ptr32 = object
bt = types.ModuleType("bluetooth")
class UUID:
    def __init__(self, s): self.s = s
    def __bytes__(self): return bytes.fromhex(self.s.replace("-", ""))[::-1]
class BLE:
    def __init__(self): self.notified, self.adv, self.written = [], 0, b""
    def active(self, on): pass
    def config(self, **kw): self.cfg = kw
    def irq(self, h): self.h = h
    def gatts_register_services(self, svcs):
        self.svcs = svcs
        return tuple((10 + 2 * i, 11 + 2 * i) for i in range(len(svcs)))
    def gatts_set_buffer(self, h, n, append): self.append = append
    def gap_advertise(self, interval, adv_data=None, resp_data=None):
        self.adv += 1; self.adv_data, self.resp = adv_data, resp_data
    def gatts_read(self, h):
        d, self.written = self.written, b""
        return d
    def gatts_notify(self, conn, h, data):
        self.notified.append(bytes(data)) if h == 11 else self.cfg_notified.append(bytes(data))
    cfg_notified = []
bt.UUID, bt.BLE = UUID, BLE
sys.modules["machine"] = types.SimpleNamespace(reset=lambda: None)
sys.modules["bluetooth"] = bt

import ax25, kiss, config, station, tnc, ble_link, web  # noqa: E402

# ---- codec
frame = bytes(ax25.build_ui_frame("KP4XYZ-7", "APZPIC", ["WIDE1-1"], b"!1827.93N/06606.34W[\xc0\xdb test")[:-2])
enc = kiss.encode(frame)
assert enc[0] == 0xC0 and enc[1] == 0 and enc[-1] == 0xC0 and b"\xdb\xdc" in enc and b"\xdb\xdd" in enc
d = kiss.Decoder()
out = []
for i in range(0, len(enc), 7):                     # arbitrary chunking
    out += d.feed(enc[i:i + 7])
assert out == [(0, 0, frame)], out
assert d.feed(b"\xc0\xc0\x01\x28\xc0") == [(1, 0, b"\x28")]        # TXDELAY, empty frames ignored
assert ax25.valid_frame(frame) and not ax25.valid_frame(b"garbage-garbage-garbage")


# ---- fake app
class Radio:
    transmitting = False
    def busy(self): return False
class App: pass
app = App()
app.cfg = config._copy(config.DEFAULTS)
app.channel = lambda: app.cfg["channels"][app.cfg["radio"]["channel"]]
app.radio, app.gps, app.modem, app.voice_tx, app.t_boot = Radio(), None, None, False, 0
app.display = types.SimpleNamespace(flash=lambda *a, **k: None)
sent = []
app.transmit_tones = lambda tones, freq, label="": sent.append((len(tones), freq, label))
app.tnc = None
app.station = station.Station(app)
app.status = lambda: {"radio": {"ok": True}, "uptime": 5}
app.afsk = types.SimpleNamespace(set_level=lambda x: None)
app.ble = ble_link.BLELink(app, "SA818 TNC", True, True)
app.web = web.WebServer(app)
t = tnc.TNC(app)
app.tnc = t
b = t.ble
assert b and b.ble.adv == 1 and bytes(UUID("00000001-ba2a-46c9-ae49-01b0961f68bb")) in b.ble.adv_data
assert b.ble.append and b.ble.resp.endswith(b"SA818 TNC")
assert bytes(UUID("6e5a8180-4a1c-4d6e-9f2b-1c7d3e8a5b00")) in b.ble.resp and len(b.ble.resp) <= 31 and len(b.ble.adv_data) <= 31
props = {s[0].s[7]: s[1] for s in b.ble.svcs[0][1]}
assert props["2"] & 0x0C and props["3"] & 0x10       # 0002 write(+NR), 0003 notify

# phone connects, negotiates MTU, writes a KISS frame (split across writes)
b._irq(1, (5, 0, b"\x11\x22\x33\x44\x55\x66"))
b._irq(21, (5, 185))
assert t.clients() == 1 and b.mtu == 185
host_frame = bytes(ax25.build_ui_frame("KP4XYZ-9", "APDR16", ["WIDE1-1", "WIDE2-1"], ">from phone")[:-2])
pkt = kiss.encode(host_frame) + kiss.encode(b"\x1e", cmd=kiss.CMD_TXDELAY)
for i in range(0, len(pkt), 20):
    b.ble.written += pkt[i:i + 20]
    b._irq(3, (5, 10))


async def spin(n=40):
    tasks = [asyncio.ensure_future(c) for c in (app.ble.run(), app.station.tx_worker())]
    for _ in range(n):
        await asyncio.sleep(0)
    for x in tasks:
        x.cancel()
asyncio.run(spin())
assert app.cfg["aprs"]["txdelay"] == 300
assert t.tx == 1 if hasattr(t, "tx") else t.tx_frames == 1
assert sent and sent[0][1] == 144.39, sent             # transmitted on APRS freq (N0CALL ok for KISS)
assert app.station.last_packet == "KP4XYZ-9>APDR16,WIDE1-1,WIDE2-1:>from phone", app.station.last_packet

# RX: a decoded frame is pushed to the phone in MTU-sized notifications
rx = bytes(ax25.build_ui_frame("KP4ABC-9", "APRS", ["KP3RPT*"], "!1823.10N/06603.20W>" + "x" * 250)[:-2])
t.on_rx(rx)
asyncio.run(spin())
got = b"".join(b.ble.notified)
assert kiss.Decoder().feed(got) == [(0, 0, rx)]
assert max(len(n) for n in b.ble.notified) <= 182 and len(b.ble.notified) == 2
# beacons pause while a host is connected
assert app.station.status()["paused"] is True
b._irq(2, (5, 0, b""))
assert t.clients() == 0 and b.ble.adv >= 3 and app.station.status()["paused"] is False


# ---- BLE config service (Android app protocol)
b._irq(1, (7, 0, b"\xaa\xbb\xcc\xdd\xee\xff"))          # app connects
b._irq(21, (7, 64))
def cfg_call(req):
    b.ble.cfg_notified.clear()
    raw = (__import__("json").dumps(req) + "\n").encode()
    for i in range(0, len(raw), 20):                      # app writes in MTU chunks
        b.ble.written += raw[i:i + 20]
        b._irq(3, (7, 12))
    asyncio.run(spin(60))
    assert all(len(n) <= 61 for n in b.ble.cfg_notified)
    line = b"".join(b.ble.cfg_notified)
    assert line.endswith(b"\n"), line[-40:]
    return __import__("json").loads(line)
r = cfg_call({"i": 1, "m": "GET", "p": "/api/config"})
assert r["i"] == 1 and r["c"] == 200 and r["d"]["channels"][0]["name"] == "2M CALL" and r["d"]["web"]["password"] == ""
assert t.clients() == 0, "config app must not count as a KISS client"
new = r["d"]["channels"] + [{"name": "PR RPTR", "rx": 146.71, "tx": 146.11, "ctcss_tx": 100.0, "ctcss_rx": 0}]
config.save = lambda c: None
app.apply_radio = lambda: None
app.radio.error = ""
r = cfg_call({"i": 2, "m": "POST", "p": "/api/channels", "b": {"channels": new}})
assert r["c"] == 200 and app.cfg["channels"][2]["name"] == "PR RPTR", r
r = cfg_call({"i": 3, "m": "POST", "p": "/api/channels", "b": {"channels": [{"name": "X", "rx": 446.0, "tx": 446.0}]}})
assert r["c"] == 400 and "out of band" in r["d"]["error"], r
r = cfg_call({"i": 4, "m": "POST", "p": "/api/aprs", "b": {"callsign": "kp4xyz", "ssid": 9, "smart": True}})
assert r["c"] == 200 and app.cfg["aprs"]["callsign"] == "KP4XYZ" and app.cfg["aprs"]["smart"] is True
app.cfg["web"]["password"] = "s3cret"
assert cfg_call({"i": 5, "m": "GET", "p": "/api/status"})["c"] == 401
r = cfg_call({"i": 6, "m": "GET", "p": "/api/status", "k": "s3cret"})
assert r["c"] == 200 and r["d"]["uptime"] == 5
app.cfg["web"]["password"] = ""
b._irq(2, (7, 0, b""))
print("BLE config protocol ok: chunked request/response, channels, band check, APRS, password")

# ---- TCP KISS end to end on localhost
async def tcp_test():
    app.cfg["kiss"]["tcp_port"] = 18001
    srv = await asyncio.start_server(t._tcp_client, "127.0.0.1", 18001)
    r, w = await asyncio.open_connection("127.0.0.1", 18001)
    await asyncio.sleep(0.05)
    assert len(t.tcp) == 1
    t.on_rx(rx)
    data = b""
    while len(data) < len(kiss.encode(rx)):
        data += await asyncio.wait_for(r.read(1024), 1)
    assert kiss.Decoder().feed(data) == [(0, 0, rx)]
    n = len(app.station.q)
    w.write(kiss.encode(host_frame))
    await w.drain()
    await asyncio.sleep(0.05)
    assert len(app.station.q) == n + 1
    w.close()
    await asyncio.sleep(0.05)
    assert len(t.tcp) == 0
    srv.close()
asyncio.run(tcp_test())
print("KISS TESTS PASSED (codec, BLE GATT/MTU/fragmentation, TCP, TX queue, beacon pause)")
