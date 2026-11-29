# station.py - APRS station engine: TX queue, beacons (fixed / SmartBeaconing),
# messaging with ACK + retry, heard list, WIDE1-1 fill-in digipeater, telemetry.
import asyncio
import random
import time
import ax25
import aprs

RETRY_S = (30, 60, 120, 240)
MAX_TRIES = 5
HEARD_MAX = 40
BOX_MAX = 25


def _now():
    return time.ticks_ms()


def _age(t):
    return time.ticks_diff(_now(), t) // 1000


class Station:
    def __init__(self, app):
        self.app = app
        self.q = []
        self.heard = {}
        self.inbox = []
        self.outbox = []
        self.unread = 0
        self.msg_seq = random.randint(1, 500)
        self._seen_msgs = {}
        self._dupes = {}
        self.rx_count = self.tx_count = self.digi_count = 0
        self._rx_period = self._digi_period = 0
        self.beacon_count = 0
        self.last_beacon = None
        self.last_course = None
        self.next_beacon = time.ticks_add(_now(), 30000)
        self.next_status = time.ticks_add(_now(), 60000)
        self.next_telem = time.ticks_add(_now(), 90000)
        self.telem_seq = 0
        self.last_packet = ""
        self.last_rx = ""
        self.digi_echo = ""
        self.last_error = ""
        self.request = None

    # ------------------------------------------------------------ helpers
    @property
    def cfg(self):
        return self.app.cfg["aprs"]

    def mycall(self):
        return aprs.source_call(self.cfg)

    def validate(self):
        call = self.cfg["callsign"].upper().strip()
        if not call or call == "N0CALL":
            return "set your callsign first"
        try:
            ax25.split_call(self.mycall())
        except ValueError as e:
            return str(e)
        return ""

    def listening(self):
        """True when the radio is tuned to the APRS frequency."""
        return abs(self.app.channel()["rx"] - self.cfg["freq"]) < 0.0001

    def position(self):
        g = self.app.gps
        if self.cfg["use_gps"] and g and g.fix:
            return g.lat, g.lon
        return self.cfg["lat"], self.cfg["lon"]

    def enqueue(self, info=None, kind="beacon", frame=None, freq=None):
        if kind != "kiss" and self.validate():
            self.last_error = self.validate()
            return False
        a = self.cfg
        if frame is None:
            path = [p.strip() for p in a["path"].split(",") if p.strip()]
            if kind in ("ack", "msg", "telem"):
                path = path[:1] or path
            frame = ax25.build_ui_frame(self.mycall(), a["dest"], path, info)
        if len(self.q) < 12:
            self.q.append({"frame": frame, "kind": kind, "freq": freq})
        return True

    # ------------------------------------------------------------ TX worker
    async def tx_worker(self):
        app = self.app
        while True:
            if not self.q or app.voice_tx:
                await asyncio.sleep_ms(100)
                continue
            item = self.q[0]
            limit = self.cfg["busy_wait"] * 1000
            t0, clear = _now(), False
            while time.ticks_diff(_now(), t0) < limit:
                if not app.radio.busy() and not app.voice_tx:
                    # p-persistence: random slot so digis/acks don't collide
                    await asyncio.sleep_ms(random.randint(0, 6) * 50)
                    if not app.radio.busy() and not app.voice_tx:
                        clear = True
                        break
                await asyncio.sleep_ms(100)
            self.q.pop(0)
            if not clear:
                self.last_error = "channel busy, %s dropped" % item["kind"]
                continue
            p = ax25.decode_frame(item["frame"])
            if p:
                self._dupes[self._dupe_key(p)] = _now()
            tones = ax25.to_tones(item["frame"], ax25.flags_for_ms(self.cfg["txdelay"]), 3)
            freq = item["freq"] if item["freq"] else self.cfg["freq"]
            app.transmit_tones(tones, freq, "APRS TX" if item["kind"] != "digi" else "DIGI TX")
            self.tx_count += 1
            self.last_packet = ax25.tnc2(p) if p else "(KISS non-UI frame)"
            print("APRS TX:", self.last_packet)
            await asyncio.sleep_ms(300)

    # ------------------------------------------------------------ beacons
    def _smart_due(self, since_s):
        a, g = self.cfg, self.app.gps
        sp = g.speed_kn * 1.852
        if sp <= a["sb_slow_speed"]:
            rate = a["sb_slow_rate"]
        elif sp >= a["sb_fast_speed"]:
            rate = a["sb_fast_rate"]
        else:
            rate = a["sb_fast_rate"] * a["sb_fast_speed"] / sp
        if since_s >= rate:
            return True
        if sp > a["sb_slow_speed"] and g.course is not None and self.last_course is not None:
            diff = abs(g.course - self.last_course) % 360
            if diff > 180:
                diff = 360 - diff
            thresh = a["sb_turn_angle"] + a["sb_turn_slope"] / (sp / 1.609)
            if diff > thresh and since_s >= a["sb_turn_time"]:
                return True
        return False

    def position_info(self):
        a, g = self.cfg, self.app.gps
        lat, lon = self.position()
        course = speed = alt = None
        if a["use_gps"] and g and g.fix:
            course, speed, alt = g.course, g.speed_kn, g.alt
        fn = aprs.position_compressed if a["compressed"] else aprs.position_uncompressed
        return fn(lat, lon, a["symbol_table"], a["symbol"], a["comment"],
                  course, speed, alt, messaging=a["rx"])

    def send_position(self):
        if self.enqueue(self.position_info(), "beacon"):
            g = self.app.gps
            self.last_course = g.course if g and g.fix else None
            self.last_beacon = _now()
            self.beacon_count += 1

    async def beacon_loop(self):
        while True:
            await asyncio.sleep_ms(500)
            a, now = self.cfg, _now()
            req, self.request = self.request, None
            if req and req[0] == "status":
                self.enqueue(">" + req[1][:62], "status")
            elif req:
                self.send_position()
                self.next_beacon = time.ticks_add(now, max(60, a["interval"]) * 1000)
            tnc = self.app.tnc
            if not a["enabled"] or (tnc and tnc.clients() and self.app.cfg["kiss"]["pause_beacon"]):
                continue
            g = self.app.gps
            if a["smart"] and a["use_gps"] and g and g.fix:
                since = _age(self.last_beacon) if self.last_beacon is not None else 99999
                if self._smart_due(since):
                    self.send_position()
            elif time.ticks_diff(now, self.next_beacon) >= 0:
                self.send_position()
                self.next_beacon = time.ticks_add(now, max(60, a["interval"]) * 1000)
            if a["status_interval"] and a["status_text"] and time.ticks_diff(now, self.next_status) >= 0:
                self.enqueue(">" + a["status_text"][:62], "status")
                self.next_status = time.ticks_add(now, max(300, a["status_interval"]) * 1000)

    # ------------------------------------------------------------ messaging
    def send_message(self, to, text):
        to = to.upper().strip()
        ax25.split_call(to)
        self.msg_seq = self.msg_seq % 999 + 1
        self.outbox.append({"to": to, "text": text[:67], "id": str(self.msg_seq),
                            "tries": 0, "next": _now(), "state": "pending", "t": _now()})
        del self.outbox[:-BOX_MAX]

    async def msg_loop(self):
        while True:
            await asyncio.sleep_ms(1000)
            now = _now()
            for m in self.outbox:
                if m["state"] != "pending" or time.ticks_diff(now, m["next"]) < 0:
                    continue
                if m["tries"] >= MAX_TRIES:
                    m["state"] = "failed"
                    continue
                if self.enqueue(aprs.message(m["to"], m["text"], m["id"]), "msg"):
                    m["next"] = time.ticks_add(now, RETRY_S[min(m["tries"], 3)] * 1000)
                    m["tries"] += 1
            for k in [k for k, t in self._seen_msgs.items() if time.ticks_diff(now, t) > 600000]:
                del self._seen_msgs[k]
            for k in [k for k, t in self._dupes.items() if time.ticks_diff(now, t) > 30000]:
                del self._dupes[k]

    def _handle_message(self, src, d):
        me, to, text = self.mycall(), d["to"], d["text"]
        if to == me:
            if text[:3] in ("ack", "rej"):
                mid = text[3:].split("}")[0].strip()
                for m in self.outbox:
                    if m["id"] == mid and m["to"] == src and m["state"] == "pending":
                        m["state"] = "acked" if text[:3] == "ack" else "rejected"
                return
            if text[:5] in ("PARM.", "UNIT.", "EQNS.", "BITS."):
                return
            if d.get("id"):
                self.enqueue(aprs.message(src, "ack" + d["id"]), "ack")
            key = src + ":" + (d.get("id") or text)
            if key in self._seen_msgs:
                return
            self._seen_msgs[key] = _now()
            self._inbox_add(src, text, "")
            self.app.display.flash("MSG %s\n%s\n%s" % (src, text[:15], text[15:30]), 5000)
        elif to.startswith("BLN"):
            key = src + to + text
            if key not in self._seen_msgs:
                self._seen_msgs[key] = _now()
                self._inbox_add(src, text, to)

    def _inbox_add(self, src, text, bln):
        self.inbox.append({"from": src, "text": text, "bln": bln, "t": _now()})
        del self.inbox[:-BOX_MAX]
        if not bln:
            self.unread += 1

    # ------------------------------------------------------------ receive
    def _dupe_key(self, p):
        return p["src"] + ">" + p["dest"] + ":" + ax25.to_str(p["info"])

    def on_frame(self, data):
        p = ax25.decode_frame(data, has_fcs=False)
        if not p:
            return
        self.rx_count += 1
        self._rx_period += 1
        self.last_rx = ax25.tnc2(p)
        print("APRS RX:", self.last_rx)
        src, me = p["src"], self.mycall()
        used = [c for c, h in p["path"] if h]
        if src == me:
            if used:
                self.digi_echo = used[-1]          # our packet was repeated
            return
        info = ax25.to_str(p["info"])
        d = aprs.parse(info, p["dest"])
        self._heard(src, used, d, info)
        if d["type"] == "message":
            self._handle_message(src, d)
        self._digipeat(p)

    def _heard(self, src, used, d, info):
        call = d.get("name") or src
        e = self.heard.get(call) or {"call": call, "count": 0}
        e["count"] += 1
        e["t"] = _now()
        e["via"] = used[-1] if used else "direct"
        e["type"] = d["type"]
        e["raw"] = info[:80]
        for k in ("lat", "lon", "sym", "table", "course", "speed", "alt"):
            if k in d:
                e[k] = d[k]
        if d.get("comment"):
            e["comment"] = d["comment"][:60]
        if "lat" in e:
            mlat, mlon = self.position()
            if mlat or mlon:
                e["km"], e["brg"] = aprs.distance_bearing(mlat, mlon, e["lat"], e["lon"])
        self.heard[call] = e
        if len(self.heard) > HEARD_MAX:
            old = min(self.heard.values(), key=lambda x: x["t"])
            del self.heard[old["call"]]

    def _digipeat(self, p):
        a = self.cfg
        if not a["digi"] or not self.listening():
            return
        path, me = p["path"], self.mycall()
        i = -1
        for j in range(len(path)):
            if not path[j][1]:
                i = j
                break
        if i < 0:
            return
        call, new = path[i][0], None
        if call == me:
            new = path[:i] + [[me, True]] + path[i + 1:]
        elif call == "WIDE1-1":
            new = path[:i] + [[me, True], ["WIDE1", True]] + path[i + 1:]
            if len(new) > 8:
                new = path[:i] + [[me, True]] + path[i + 1:]
        elif a["digi_wide"] and call in ("WIDE2-1", "WIDE2-2"):
            n = int(call[6]) - 1
            new = path[:i] + [[me, True], ["WIDE2-%d" % n if n else "WIDE2", n == 0]] + path[i + 1:]
        if not new or len(new) > 8:
            return
        key = self._dupe_key(p)
        if key in self._dupes:
            return
        self._dupes[key] = _now()
        frame = ax25.build_frame([p["dest"], p["src"]] + [c + ("*" if h else "") for c, h in new],
                                 p["info"])
        self.enqueue(kind="digi", frame=frame, freq=self.app.channel()["tx"])
        self.digi_count += 1
        self._digi_period += 1

    # ------------------------------------------------------------ telemetry
    def battery(self):
        m = self.app.modem
        return m.batt_v if m else None

    async def telem_loop(self):
        while True:
            await asyncio.sleep_ms(2000)
            a = self.cfg
            if not a["telem"] or time.ticks_diff(_now(), self.next_telem) < 0:
                continue
            self.next_telem = time.ticks_add(_now(), max(300, a["telem_interval"]) * 1000)
            me = self.mycall()
            if self.telem_seq % 10 == 0:
                for t in ("PARM.Battery,Heard,Digi,RxLvl,UpHr,Digi,Rx,GPS",
                          "UNIT.Volts,Pkts,Pkts,Pct,Hrs,on,on,fix",
                          "EQNS.0,0.05,0,0,1,0,0,1,0,0,1,0,0,1,0",
                          "BITS.11111111,Pico SA818"):
                    self.enqueue(aprs.message(me, t), "telem")
            v = self.battery() or 0
            m, g = self.app.modem, self.app.gps
            vals = (min(255, int(v / 0.05 + 0.5)), min(255, self._rx_period),
                    min(255, self._digi_period), min(255, m.level if m else 0),
                    min(255, time.ticks_diff(_now(), self.app.t_boot) // 3600000))
            bits = "%d%d%d00000" % (a["digi"], a["rx"] and m is not None, bool(g and g.fix))
            self.enqueue("T#%03d,%03d,%03d,%03d,%03d,%03d,%s" % ((self.telem_seq,) + vals + (bits,)), "telem")
            self.telem_seq = (self.telem_seq + 1) % 1000
            self._rx_period = self._digi_period = 0

    # ------------------------------------------------------------ status
    def heard_list(self):
        out = []
        for e in sorted(self.heard.values(), key=lambda x: -time.ticks_diff(x["t"], self.app.t_boot)):
            r = dict(e)
            r["age"] = _age(e["t"])
            del r["t"]
            out.append(r)
        return out

    def status(self):
        now, a = _now(), self.cfg
        m = self.app.modem
        return {
            "enabled": a["enabled"], "count": self.beacon_count,
            "last_age": _age(self.last_beacon) if self.last_beacon is not None else None,
            "next_in": max(0, time.ticks_diff(self.next_beacon, now) // 1000)
                       if a["enabled"] and not a["smart"] else None,
            "last_packet": self.last_packet, "last_rx": self.last_rx,
            "error": self.last_error or self.validate(),
            "rx": a["rx"] and m is not None, "listening": self.listening(),
            "rx_count": self.rx_count, "tx_count": self.tx_count,
            "digi_count": self.digi_count, "digi_echo": self.digi_echo,
            "level": m.level if m else None, "battery": self.battery(),
            "unread": self.unread, "heard": len(self.heard), "queue": len(self.q),
            "paused": bool(self.app.tnc and self.app.tnc.clients() and self.app.cfg["kiss"]["pause_beacon"]),
        }

    def tasks(self):
        return [self.tx_worker(), self.beacon_loop(), self.msg_loop(), self.telem_loop()]
