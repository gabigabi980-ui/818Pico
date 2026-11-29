# gps.py - minimal NMEA reader (RMC + GGA) for an optional GPS module
import asyncio
from machine import UART, Pin


def _coord(v, h):
    if not v:
        return None
    dot = v.find(".")
    deg = float(v[:dot - 2])
    mins = float(v[dot - 2:])
    c = deg + mins / 60
    return -c if h in ("S", "W") else c


class GPS:
    def __init__(self, uart_id, tx, rx, baud=9600):
        self.uart = UART(uart_id, baud, tx=Pin(tx), rx=Pin(rx), timeout=10)
        self.fix = False
        self.lat = None
        self.lon = None
        self.sats = 0
        self.utc = ""
        self.speed_kn = 0.0
        self.course = None
        self.alt = None

    def _parse(self, line):
        if not line.startswith("$") or "*" not in line:
            return
        body, cs = line[1:].split("*", 1)
        x = 0
        for ch in body:
            x ^= ord(ch)
        try:
            if x != int(cs[:2], 16):
                return
        except ValueError:
            return
        f = body.split(",")
        t = f[0][2:]
        if t == "RMC" and len(f) > 7:
            self.utc = f[1][:6]
            self.fix = f[2] == "A"
            if self.fix:
                self.lat = _coord(f[3], f[4])
                self.lon = _coord(f[5], f[6])
                self.speed_kn = float(f[7] or 0)
                self.course = float(f[8]) if len(f) > 8 and f[8] else self.course
        elif t == "GGA" and len(f) > 7:
            self.sats = int(f[7] or 0)
            if len(f) > 9 and f[9]:
                self.alt = float(f[9])

    async def run(self):
        buf = b""
        while True:
            if self.uart.any():
                buf += self.uart.read()
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    try:
                        self._parse(line.decode().strip())
                    except Exception:
                        pass
                if len(buf) > 200:
                    buf = b""
            await asyncio.sleep_ms(50)

    def status(self):
        return {"fix": self.fix, "lat": self.lat, "lon": self.lon,
                "sats": self.sats, "utc": self.utc,
                "speed_kmh": round(self.speed_kn * 1.852, 1), "course": self.course, "alt": self.alt}
