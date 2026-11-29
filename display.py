# display.py - status screens on the 0.96" 128x64 OLED
import asyncio
import framebuf
import time
from machine import I2C, Pin
from ssd1306 import SSD1306_I2C

PAGES = ("radio", "aprs", "heard", "msgs", "network")
HY = 4          # header text row inside the yellow band (rows 0-15)


def fmt_freq(f):
    s = "%.4f" % f
    return s[:-1] if s.endswith("0") else s


def fmt_age(s):
    if s < 60:
        return "%ds" % s
    if s < 3600:
        return "%dm" % (s // 60)
    return "%dh" % min(99, s // 3600)


class Display:
    def __init__(self, app, i2c_id, sda, scl):
        self.app = app
        self.page = 0
        self.oled = None
        self.msg = None
        self.msg_until = 0
        self.scroll = 0
        self._tmp = framebuf.FrameBuffer(bytearray(8), 8, 8, framebuf.MONO_VLSB)
        try:
            i2c = I2C(i2c_id, sda=Pin(sda), scl=Pin(scl), freq=400000)
            addr = 0x3C if 0x3C in i2c.scan() else 0x3D
            self.oled = SSD1306_I2C(128, 64, i2c, addr)
        except Exception as e:
            print("OLED not found:", e)

    def big(self, s, x, y, scale=2, bold=False):
        """Scaled text; bold widens every stroke by one pixel."""
        o, t = self.oled, self._tmp
        wpx = scale + (1 if bold else 0)
        for ch in s:
            if -16 < x < 128:
                t.fill(0)
                t.text(ch, 0, 0, 1)
                for yy in range(8):
                    for xx in range(8):
                        if t.pixel(xx, yy):
                            o.fill_rect(x + xx * scale, y + yy * scale, wpx, scale, 1)
            x += 8 * scale

    def flash(self, text, ms=1500):
        self.msg = text
        self.msg_until = time.ticks_add(time.ticks_ms(), ms)
        self.render()

    def next_page(self):
        self.page = (self.page + 1) % len(PAGES)
        if PAGES[self.page] == "msgs":
            self.app.station.unread = 0
        self.render()

    # ------------------------------------------------------------ screens
    # Layout respects two-colour 0.96" OLEDs: rows 0-15 are yellow (headers
    # only, text at HY), rows 16-63 are blue (content). Nothing crosses row 15/16,
    # and the same layout looks clean on single-colour displays too.
    def _header(self, left, right=""):
        o = self.oled
        o.text(left[:16], 0, HY)
        if right:
            o.text(right, 128 - len(right) * 8, HY)

    def _radio(self):
        o, app = self.oled, self.app
        ch = app.channel()
        r = app.radio
        # yellow band: channel number, link badge, frequency
        f = fmt_freq(ch["rx"])
        self._header("CH%d" % (app.cfg["radio"]["channel"] + 1), f)
        t = app.tnc
        if t and t.clients():
            o.fill_rect(34, 3, 18, 10, 1)
            o.text("BT" if t.ble and t.ble.connected else "KS", 35, HY, 0)
        # blue area: channel name large + bold (rows 17-32), scrolls if > 8 chars
        name = ch["name"]
        if len(name) <= 8:
            self.big(name, (128 - len(name) * 16) // 2, 17, 2, True)
        else:
            text = name + "   "
            span = len(text) * 16
            x = -(self.scroll * 4 % span)
            self.big(text + name[:8], x, 17, 2, True)
        sub = "TX" + fmt_freq(ch["tx"]) if ch["tx"] != ch["rx"] else "SIMPLEX"
        if ch["ctcss_tx"]:
            sub += " T%.1f" % ch["ctcss_tx"]
        o.text(sub[:16], 0, 35)
        if r.transmitting:
            o.fill_rect(0, 45, 30, 9, 1)
            o.text("TX", 7, 46, 0)
        elif r.busy():
            o.text("RX", 7, 46)
        else:
            o.text("--", 7, 46)
        # S-meter: 9 rising segments, only while receiving (blank when idle)
        s = app.s_meter()
        if s:
            for i in range(9):
                x = 33 + i * 6
                if i < s:
                    h = 3 + i * 5 // 8                  # 3..8 px, rising
                    o.fill_rect(x, 54 - h, 5, h, 1)
                else:
                    o.hline(x, 53, 5, 1)                # baseline for unlit steps
        o.text("HI" if app.cfg["radio"]["power"] == "high" else "LO", 92, 46)
        o.text("V%d" % app.cfg["radio"]["volume"], 112, 46)
        st = app.station
        if st.unread:
            o.fill_rect(0, 56, 128, 8, 1)
            o.text("%d NEW MSG" % st.unread, 2, 56, 0)
        else:
            o.text(app.net.get("ip", "")[:16], 0, 56)

    def _aprs(self):
        o, st = self.oled, self.app.station
        a = self.app.cfg["aprs"]
        s = st.status()
        g = self.app.gps
        self._header("APRS " + ("ON" if a["enabled"] else "OFF"),
                     ("GPS" if g.fix else "gps") if g else "")
        o.text(st.mycall()[:16], 0, 17)
        o.text("TX%d RX%d D%d" % (s["tx_count"], s["rx_count"], s["digi_count"])[:16], 0, 27)
        if s["last_age"] is not None:
            o.text("Bcn %s ago" % fmt_age(s["last_age"]), 0, 37)
        if s["error"]:
            o.text(s["error"][:16], 0, 47)
        elif a["smart"] and g and g.fix:
            o.text("Smart %dkm/h" % int(g.speed_kn * 1.852), 0, 47)
        elif s["next_in"] is not None:
            o.text("Next %s" % fmt_age(s["next_in"]), 0, 47)
        if s["rx"] and not s["listening"]:
            o.text("RX: tune APRS ch", 0, 56)
        elif s["digi_echo"]:
            o.text("Digi'd " + s["digi_echo"][:9], 0, 56)
        elif s["battery"]:
            o.text("Batt %.2fV" % s["battery"], 0, 56)

    def _heard(self):
        o, st = self.oled, self.app.station
        m = self.app.modem
        self._header("HEARD %d" % len(st.heard))
        if m:
            o.rect(86, 4, 42, 8, 1)
            o.fill_rect(88, 6, min(38, m.level * 38 // 60), 4, 1)
        lst = st.heard_list()[:5]
        if not lst:
            o.text("nothing yet", 0, 34)
        for i, e in enumerate(lst):
            y = 17 + i * 9
            o.text(e["call"][:9], 0, y)
            right = fmt_age(e["age"])
            if "km" in e:
                km = e["km"]
                right = ("%d" % km if km < 100 else "99+") + "k " + right
            o.text(right, 128 - len(right) * 8, y)

    def _msgs(self):
        o, st = self.oled, self.app.station
        self._header("MESSAGES %d" % len(st.inbox))
        if not st.inbox:
            o.text("no messages", 0, 30)
            out = [m for m in st.outbox if m["state"] == "pending"]
            if out:
                o.text("%d sending..." % len(out), 0, 44)
            return
        m = st.inbox[-1]
        o.fill_rect(0, 17, 128, 9, 1)
        o.text(("%s %s" % (m["bln"] or "fr", m["from"]))[:16], 0, 18, 0)
        t = m["text"]
        for i in range(4):
            o.text(t[i * 16:(i + 1) * 16], 0, 28 + i * 9)

    def _network(self):
        o, n = self.oled, self.app.net
        self._header("NETWORK", n.get("mode", ""))
        o.text(n.get("ssid", "")[:16], 0, 17)
        o.text(n.get("ip", "")[:16], 0, 27)
        t = self.app.tnc
        if t:
            s = t.status()
            if s["ble"]:
                o.text("BLE " + ("LINKED" if s["ble_connected"] else "advertising")[:12], 0, 37)
            if s["tcp"]:
                o.text("TCP %d conn:%d" % (s["tcp_port"], s["tcp_clients"]), 0, 47)
        r = self.app.radio
        o.text(("SA818 " + ("OK " if r.ok else "ERR ") + (r.version or r.error).replace("SA818_", ""))[:16], 0, 56)

    def _popup(self):
        """First line = header (yellow); the rest in a framed blue box.
        A single short body line is drawn large."""
        o = self.oled
        lines = self.msg.split("\n")
        head, body = (lines[0], lines[1:]) if len(lines) > 1 else ("", lines)
        if head:
            o.text(head[:16], max(0, (128 - len(head[:16]) * 8) // 2), HY)
        o.rect(0, 16, 128, 48, 1)
        if len(body) == 1 and len(body[0]) <= 7:
            w = len(body[0]) * 16
            self.big(body[0], (128 - w) // 2, 32, 2, True)
        else:
            body = body[:4]
            y0 = 40 - len(body) * 5 + 1
            for i, ln in enumerate(body):
                o.text(ln[:15], max(4, (128 - len(ln[:15]) * 8) // 2), y0 + i * 10)

    def render(self):
        o = self.oled
        if not o:
            return
        o.fill(0)
        if self.msg and time.ticks_diff(self.msg_until, time.ticks_ms()) > 0:
            self._popup()
        else:
            self.msg = None
            getattr(self, "_" + PAGES[self.page])()
        o.show()

    async def run(self):
        while True:
            try:
                self.scroll += 1
                self.render()
            except Exception as e:
                print("display:", e)
            r = self.app.radio
            await asyncio.sleep_ms(120 if (r.transmitting or r.busy()) else 300)
