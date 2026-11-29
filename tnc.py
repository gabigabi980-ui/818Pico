# tnc.py - KISS TNC hub: Bluetooth LE + TCP (Wi-Fi) host connections.
# RX: every frame the modem decodes is sent to all connected hosts.
# TX: data frames from a host are queued for transmission (with carrier sense).
import asyncio
import ax25
import kiss


class TNC:
    def __init__(self, app):
        self.app = app
        self.tcp = []                 # list of stream writers
        self.ble = None
        self.rx_frames = 0
        self.tx_frames = 0
        self.last_host = ""
        if app.cfg["kiss"]["ble"] and app.ble:
            self.ble = app.ble

    @property
    def cfg(self):
        return self.app.cfg["kiss"]

    def clients(self):
        return len(self.tcp) + (1 if self.ble and self.ble.connected else 0)

    # ------------------------------------------------------------ RX -> hosts
    def on_rx(self, frame):
        """frame: AX.25 without FCS, as decoded by the modem."""
        if not self.clients():
            return
        pkt = kiss.encode(frame)
        self.rx_frames += 1
        if self.ble and self.ble.connected:
            self.ble.send(pkt)
        for w in self.tcp:
            try:
                w.write(pkt)
            except Exception:
                pass
        if self.tcp:
            asyncio.create_task(self._drain())

    async def _drain(self):
        for w in list(self.tcp):
            try:
                await w.drain()
            except Exception:
                self._drop(w)

    def _drop(self, w):
        if w in self.tcp:
            self.tcp.remove(w)
        try:
            w.close()
        except Exception:
            pass

    # ------------------------------------------------------------ host -> TX
    def on_host(self, cmd, port, data, src=""):
        self.last_host = src
        if cmd == kiss.CMD_DATA:
            if not ax25.valid_frame(data):
                return
            freq = self.app.channel()["tx"] if self.cfg["on_channel"] else None
            if self.app.station.enqueue(kind="kiss", frame=ax25.add_fcs(data), freq=freq):
                self.tx_frames += 1
        elif cmd == kiss.CMD_TXDELAY and data:
            self.app.cfg["aprs"]["txdelay"] = max(100, min(1000, data[0] * 10))
        # persistence / slottime / txtail / fullduplex / sethardware: the
        # station's own carrier sense + random slot is used instead.

    # ------------------------------------------------------------ TCP server
    async def _tcp_client(self, r, w):
        if len(self.tcp) >= 3:
            w.close()
            return
        self.tcp.append(w)
        dec = kiss.Decoder()
        try:
            while True:
                data = await r.read(256)
                if not data:
                    break
                for cmd, port, payload in dec.feed(data):
                    self.on_host(cmd, port, payload, "TCP")
        except Exception:
            pass
        self._drop(w)

    async def _tcp_server(self):
        await asyncio.start_server(self._tcp_client, "0.0.0.0", self.cfg["tcp_port"])
        print("KISS TCP on port", self.cfg["tcp_port"])

    def tasks(self):
        t = []
        if self.cfg["tcp"]:
            t.append(self._tcp_server())
        return t

    def status(self):
        b = self.ble
        return {"ble": b is not None, "ble_connected": bool(b and b.connected),
                "ble_peer": b.peer if b and b.connected else "", "ble_mtu": b.mtu if b else None,
                "tcp": self.cfg["tcp"], "tcp_clients": len(self.tcp), "tcp_port": self.cfg["tcp_port"],
                "rx": self.rx_frames, "tx": self.tx_frames, "clients": self.clients()}
