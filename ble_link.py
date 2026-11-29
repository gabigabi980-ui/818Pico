# ble_link.py - Bluetooth LE peripheral with two GATT services:
#
# 1) KISS TNC (standard "AX.25 KISS over BLE" profile, aprs.fi / Mobilinkd):
#      service 00000001-ba2a-46c9-ae49-01b0961f68bb
#      0002 write (app -> TNC), 0003 notify (TNC -> app)
# 2) Config (used by the Pico SA818 Android app):
#      service 6e5a8180-4a1c-4d6e-9f2b-1c7d3e8a5b00
#      ...5b01 write  : JSON request lines  {"i":1,"m":"GET","p":"/api/status","b":{},"k":"pw"}\n
#      ...5b02 notify : JSON response lines {"i":1,"c":200,"d":{...}}\n  (split to MTU)
#    Requests go to the same handlers as the web API. If a web password is
#    set, "k" must match it.
import asyncio
import bluetooth
import json
from micropython import const
import kiss

_IRQ_CONNECT = const(1)
_IRQ_DISCONNECT = const(2)
_IRQ_WRITE = const(3)
_IRQ_MTU = const(21)
_F_READ = const(0x0002)
_F_WRITE_NR = const(0x0004)
_F_WRITE = const(0x0008)
_F_NOTIFY = const(0x0010)

KISS_SVC = bluetooth.UUID("00000001-ba2a-46c9-ae49-01b0961f68bb")
KISS_TX = bluetooth.UUID("00000002-ba2a-46c9-ae49-01b0961f68bb")
KISS_RX = bluetooth.UUID("00000003-ba2a-46c9-ae49-01b0961f68bb")
CFG_SVC = bluetooth.UUID("6e5a8180-4a1c-4d6e-9f2b-1c7d3e8a5b00")
CFG_REQ = bluetooth.UUID("6e5a8180-4a1c-4d6e-9f2b-1c7d3e8a5b01")
CFG_RSP = bluetooth.UUID("6e5a8180-4a1c-4d6e-9f2b-1c7d3e8a5b02")
MAX_CONN = 2


class BLELink:
    def __init__(self, app, name, kiss_on=True, config_on=True):
        self.app = app
        self.name = name[:20]
        self.kiss_on, self.config_on = kiss_on, config_on
        self.conns = {}        # conn -> {"mtu", "peer", "cfg": bool, "buf": bytearray}
        self.kiss_in = bytearray()
        self.kiss_out = []
        self.dec = kiss.Decoder()
        self.h_ktx = self.h_krx = self.h_req = self.h_rsp = None
        self.ble = bluetooth.BLE()
        self.ble.active(True)
        try:
            self.ble.config(gap_name=self.name, mtu=247)
        except Exception:
            self.ble.config(gap_name=self.name)
        self.ble.irq(self._irq)
        svcs = []
        if kiss_on:
            svcs.append((KISS_SVC, ((KISS_TX, _F_WRITE | _F_WRITE_NR), (KISS_RX, _F_READ | _F_NOTIFY))))
        if config_on:
            svcs.append((CFG_SVC, ((CFG_REQ, _F_WRITE | _F_WRITE_NR), (CFG_RSP, _F_READ | _F_NOTIFY))))
        handles = self.ble.gatts_register_services(svcs)
        i = 0
        if kiss_on:
            self.h_ktx, self.h_krx = handles[i]
            self.ble.gatts_set_buffer(self.h_ktx, 512, True)
            i += 1
        if config_on:
            self.h_req, self.h_rsp = handles[i]
            self.ble.gatts_set_buffer(self.h_req, 512, True)
        self._advertise()

    # ------------------------------------------------------------ GAP
    def _advertise(self):
        adv = bytearray(b"\x02\x01\x06")
        main = KISS_SVC if self.kiss_on else CFG_SVC
        u = bytes(main)
        adv += bytes((len(u) + 1, 0x07)) + u
        resp = bytearray()
        if self.kiss_on and self.config_on:
            u2 = bytes(CFG_SVC)
            resp += bytes((len(u2) + 1, 0x07)) + u2
        n = self.name.encode()[:29 - len(resp)]
        resp += bytes((len(n) + 1, 0x09)) + n
        try:
            self.ble.gap_advertise(100000, adv_data=adv, resp_data=resp)
        except OSError:
            pass

    def _irq(self, event, data):
        if event == _IRQ_CONNECT:
            conn, _, addr = data
            self.conns[conn] = {"mtu": 23, "cfg": False, "buf": bytearray(),
                                "peer": ":".join("%02X" % b for b in bytes(addr))}
            if len(self.conns) < MAX_CONN:
                self._advertise()            # allow a second phone/app
        elif event == _IRQ_DISCONNECT:
            self.conns.pop(data[0], None)
            if not self.kiss_clients():
                self.kiss_out = []
                self.dec = kiss.Decoder()
            self._advertise()
        elif event == _IRQ_WRITE:
            conn, h = data
            if h == self.h_ktx:
                self.kiss_in += self.ble.gatts_read(h)
            elif h == self.h_req and conn in self.conns:
                c = self.conns[conn]
                c["cfg"] = True
                c["buf"] += self.ble.gatts_read(h)
        elif event == _IRQ_MTU:
            if data[0] in self.conns:
                self.conns[data[0]]["mtu"] = data[1]

    # ------------------------------------------------------------ KISS side
    def kiss_clients(self):
        return [k for k, c in self.conns.items() if not c["cfg"]]

    @property
    def connected(self):
        return bool(self.kiss_on and self.kiss_clients())

    @property
    def peer(self):
        k = self.kiss_clients()
        return self.conns[k[0]]["peer"] if k else ""

    @property
    def mtu(self):
        k = self.kiss_clients()
        return self.conns[k[0]]["mtu"] if k else 23

    def send(self, pkt):
        if self.connected and len(self.kiss_out) < 30:
            self.kiss_out.append(pkt)

    async def _notify(self, conn, handle, data):
        c = self.conns.get(conn)
        if not c:
            return
        n = max(20, c["mtu"] - 3)
        for i in range(0, len(data), n):
            for _ in range(5):
                try:
                    self.ble.gatts_notify(conn, handle, data[i:i + n])
                    break
                except OSError:
                    await asyncio.sleep_ms(30)
            await asyncio.sleep_ms(4)

    # ------------------------------------------------------------ config side
    async def _config_request(self, conn, line):
        rid = 0
        try:
            req = json.loads(line)
            rid = req.get("i", 0)
            pw = self.app.cfg["web"].get("password")
            if pw and req.get("k") != pw:
                code, d = 401, {"error": "password required"}
            else:
                code, d = await self.app.web.api(req.get("m", "GET"), req.get("p", "/api/status"),
                                                 req.get("b") or {})
        except Exception as e:
            code, d = 400, {"error": str(e)}
        out = json.dumps({"i": rid, "c": code, "d": d}) + "\n"
        await self._notify(conn, self.h_rsp, out.encode())

    # ------------------------------------------------------------ main loop
    async def run(self):
        while True:
            if self.kiss_in:
                data, self.kiss_in = self.kiss_in, bytearray()
                for cmd, port, payload in self.dec.feed(data):
                    if self.app.tnc:
                        self.app.tnc.on_host(cmd, port, payload, "BLE")
            while self.kiss_out and self.connected:
                pkt = self.kiss_out.pop(0)
                for conn in self.kiss_clients():
                    await self._notify(conn, self.h_krx, pkt)
            for conn, c in list(self.conns.items()):
                if not c["buf"]:
                    continue
                b = bytes(c["buf"])
                i = b.find(b"\n")
                if i >= 0:
                    line, c["buf"] = b[:i], bytearray(b[i + 1:])
                    await self._config_request(conn, line)
                elif len(b) > 4096:
                    c["buf"] = bytearray()
            await asyncio.sleep_ms(20)

    def status(self):
        return {"connections": len(self.conns),
                "config_clients": len([1 for c in self.conns.values() if c["cfg"]]),
                "kiss_clients": len(self.kiss_clients())}
