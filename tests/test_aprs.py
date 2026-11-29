# Run on a PC: python3 tests/test_aprs.py
import asyncio
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
_t0 = [0]
time.ticks_ms = lambda: _t0[0]
time.ticks_add = lambda a, b: a + b
time.ticks_diff = lambda a, b: a - b
asyncio.sleep_ms = lambda ms: asyncio.sleep(0)

import ax25  # noqa: E402
import aprs  # noqa: E402
import config  # noqa: E402
import station  # noqa: E402

# ---- compressed position: APRS 1.01 spec example (49 30'N 72 45'W, 088/36.2kn)
c = aprs.position_compressed(49.5, -72.75, "/", ">", "", 88, 36.2)
assert c[2:10] == "5L!!<*e7", c
assert c[11:13] == "7P", c
r = aprs.parse(c)
assert abs(r["lat"] - 49.5) < 1e-4 and abs(r["lon"] + 72.75) < 1e-4
assert r["course"] == 88 and abs(r["speed"] - 36.2) < 1.5, r
print("compressed:", c, "->", round(r["lat"], 4), round(r["lon"], 4), r["course"], r["speed"])

# ---- uncompressed with course/speed/altitude, round trip
u = aprs.position_uncompressed(18.4655, -66.1057, "/", ">", "Mobile", 271, 35.4, 120, messaging=True)
assert u == "=1827.93N/06606.34W>271/035/A=000394Mobile", u
r = aprs.parse(u)
assert r["course"] == 271 and r["speed"] == 35 and abs(r["alt"] - 120) < 1 and r["comment"] == "Mobile"

# ---- with timestamp, and ambiguity spaces
r = aprs.parse("@092345z4903.5 N/07201.7 W-Test")
assert abs(r["lat"] - (49 + 3.5 / 60)) < 1e-3 and r["sym"] == "-", r


# ---- Mic-E: encode with a tiny reference encoder, decode with ours
def mice_encode(lat, lon, speed, course, sym=">", table="/"):
    la = abs(lat)
    d, m = int(la), (la - int(la)) * 60
    digits = "%02d%02d%02d" % (d, int(m), round((m - int(m)) * 100))
    lo = abs(lon)
    ld, lm = int(lo), (lo - int(lo)) * 60
    off = ld >= 100 or ld < 10
    dest = ""
    for i, ch in enumerate(digits):
        flag = (i == 3 and lat >= 0) or (i == 4 and off) or (i == 5 and lon < 0)
        dest += chr(ord(ch) + 32) if flag else ch            # '0'->'P'
    dd = ld - 100 if ld >= 110 else (ld + 80 if 100 <= ld <= 109 else (ld + 90 if ld < 10 else ld))
    info = "`" + chr(dd + 28) + chr(int(lm) + 28) + chr(round((lm - int(lm)) * 100) + 28)
    info += chr(speed // 10 + 28) + chr((speed % 10) * 10 + course // 100 + 28) + chr(course % 100 + 28)
    return dest, info + sym + table + "\"4T}Kenwood"


for lat, lon, spd, crs in ((33.4273, -112.129, 20, 251), (18.4655, -66.1057, 0, 0), (-33.86, 151.21, 55, 90)):
    dest, info = mice_encode(lat, lon, spd, crs)
    r = aprs.parse(info, dest + "-1")
    assert abs(r["lat"] - lat) < 0.001 and abs(r["lon"] - lon) < 0.001, (lat, lon, r)
    assert r["speed"] == spd and r["course"] == crs and r["comment"] == "Kenwood", r
print("Mic-E ok, e.g.", dest, info, "->", round(r["lat"], 4), round(r["lon"], 4), "alt", r.get("alt"))

# ---- messages
r = aprs.parse(":KP4XYZ-7 :Hello there{42")
assert r == {"type": "message", "to": "KP4XYZ-7", "text": "Hello there", "id": "42"}, r
r = aprs.parse(":KP4XYZ-7 :ack42")
assert r["text"] == "ack42" and "id" not in r
r = aprs.parse(":KP4XYZ-7 :Reply-ack{MM}AA")
assert r["id"] == "MM"
assert aprs.message("N0B", "hi", "7") == ":N0B      :hi{7"
r = aprs.parse(";LEADER   *092345z4903.50N/07201.75W>088/036")
assert r["type"] == "object" and r["name"] == "LEADER" and r["course"] == 88
km, brg = aprs.distance_bearing(18.4655, -66.1057, 18.2011, -67.1396)
assert 110 < km < 115 and 250 < brg < 260, (km, brg)


# ---- station engine with a fake app
class Radio:
    transmitting = False
    def busy(self): return False
class Disp:
    last = None
    def flash(self, t, ms=0): Disp.last = t
class App:
    pass
app = App()
app.cfg = config._copy(config.DEFAULTS)
app.cfg["aprs"].update(callsign="KP4XYZ", ssid=7, digi=True, lat=18.4655, lon=-66.1057)
app.cfg["radio"]["channel"] = 1                    # APRS channel -> listening
app.channel = lambda: app.cfg["channels"][app.cfg["radio"]["channel"]]
app.radio, app.display, app.gps, app.modem, app.voice_tx, app.t_boot = Radio(), Disp(), None, None, False, 0
sent = []
app.transmit_tones = lambda tones, freq, label="": sent.append((freq, label))
st = station.Station(app)


def rx(src, path, info, dest="APRS"):
    f = ax25.build_ui_frame(src, dest, path, info)
    st.on_frame(bytes(f[:-2]))


# incoming message to us -> ACK queued, inbox, popup
rx("KP4ABC-9", ["WIDE1-1"], ":KP4XYZ-7 :Testing 123{17")
q = [ax25.tnc2(ax25.decode_frame(i["frame"])) for i in st.q]
assert any(":KP4ABC-9 :ack17" in x for x in q), q
assert st.inbox[-1]["text"] == "Testing 123" and st.unread == 1 and "MSG KP4ABC-9" in Disp.last
# same message again (retry) -> ACK again, but no duplicate inbox entry
rx("KP4ABC-9", ["WIDE1-1"], ":KP4XYZ-7 :Testing 123{17")
assert len(st.inbox) == 1
# digipeat: the WIDE1-1 message was digipeated once (dupe suppressed the second)
digis = [ax25.tnc2(ax25.decode_frame(i["frame"])) for i in st.q if i["kind"] == "digi"]
assert digis == ["KP4ABC-9>APRS,KP4XYZ-7,WIDE1*::KP4XYZ-7 :Testing 123{17"], digis
# WIDE2-1 only is not digipeated by a fill-in digi
n = len(st.q)
rx("KP4DEF", ["WIDE2-1"], "!1800.00N/06600.00W-hi")
assert len(st.q) == n
# heard list with distance via digi
rx("KP4GHI-5", ["KP3RPT*", "WIDE2-1"], "!1812.07N/06708.38W>moving")
e = st.heard["KP4GHI-5"]
assert e["via"] == "KP3RPT" and 100 < e["km"] < 120, e
# our own beacon heard digipeated
rx("KP4XYZ-7", ["KP3RPT*", "WIDE2-1"], "!1827.93N/06606.34W[")
assert st.digi_echo == "KP3RPT"

# outgoing message: send, retry, ACK stops it
st.q.clear()
st.send_message("KP4ABC-9", "Hola")
asyncio.run(asyncio.wait_for(st.msg_loop(), 0.05)) if False else None
async def tick():
    task = asyncio.ensure_future(st.msg_loop())
    await asyncio.sleep(0.01)
    task.cancel()
asyncio.run(tick())
mid = st.outbox[-1]["id"]
assert st.outbox[-1]["tries"] == 1 and any(":KP4ABC-9 :Hola{%s" % mid in ax25.tnc2(ax25.decode_frame(i["frame"])) for i in st.q)
rx("KP4ABC-9", [], ":KP4XYZ-7 :ack" + mid)
assert st.outbox[-1]["state"] == "acked"

# TX worker sends the queue on the APRS frequency
async def work():
    t = asyncio.ensure_future(st.tx_worker())
    for _ in range(50):
        await asyncio.sleep(0)
    t.cancel()
asyncio.run(work())
assert sent and sent[0][0] == 144.39, sent
print("station engine ok: ack, dedupe, digi rules, heard/km, digi echo, msg retry+ack, tx queue")
print("APRS TESTS PASSED")
