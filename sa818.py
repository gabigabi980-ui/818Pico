# sa818.py - driver for the NiceRF SA818 (V/U) FM transceiver module
from machine import UART, Pin
import time


class SA818:
    def __init__(self, uart_id, tx, rx, ptt, pd, hl, sq):
        self.uart = UART(uart_id, 9600, tx=Pin(tx), rx=Pin(rx), timeout=20)
        self.ptt = Pin(ptt, Pin.OUT, value=1)      # idle = receive
        self.pd = Pin(pd, Pin.OUT, value=1)        # module awake
        self.hl_num = hl
        self.sq = Pin(sq, Pin.IN, Pin.PULL_UP)
        self.transmitting = False
        self.ok = False
        self.version = ""
        self.rssi = None
        self.error = ""
        self.set_power(True)

    # ---------------------------------------------------------- low level
    def _cmd(self, cmd, expect, timeout_ms=1200):
        if self.transmitting:
            return None                             # module ignores serial in TX
        while self.uart.any():
            self.uart.read()
        self.uart.write(cmd + "\r\n")
        t0 = time.ticks_ms()
        buf = b""
        while time.ticks_diff(time.ticks_ms(), t0) < timeout_ms:
            if self.uart.any():
                buf += self.uart.read()
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    s = line.decode("ascii", "ignore").strip()
                    if s.startswith(expect):
                        return s
            else:
                time.sleep_ms(5)
        return None

    # ---------------------------------------------------------- commands
    def connect(self, retries=3):
        for _ in range(retries):
            if self._cmd("AT+DMOCONNECT", "+DMOCONNECT") == "+DMOCONNECT:0":
                self.ok = True
                v = self._cmd("AT+VERSION", "+VERSION")
                self.version = v.split(":", 1)[1] if v else "?"
                return True
            time.sleep_ms(300)
        self.ok = False
        self.error = "no reply from SA818"
        return False

    def set_group(self, bw, tx_mhz, rx_mhz, tx_tone="0000", squelch=4, rx_tone="0000"):
        cmd = "AT+DMOSETGROUP=%d,%.4f,%.4f,%s,%d,%s" % (
            bw, tx_mhz, rx_mhz, tx_tone, squelch, rx_tone)
        r = self._cmd(cmd, "+DMOSETGROUP")
        ok = r == "+DMOSETGROUP:0"
        self.error = "" if ok else "SETGROUP failed (%s)" % r
        return ok

    def set_volume(self, vol):
        vol = max(1, min(8, int(vol)))
        return self._cmd("AT+DMOSETVOLUME=%d" % vol, "+DMOSETVOLUME") == "+DMOSETVOLUME:0"

    def set_filter(self, emphasis=True, highpass=True, lowpass=True):
        # SA818: 0 = filter active, 1 = bypassed
        cmd = "AT+SETFILTER=%d,%d,%d" % (0 if emphasis else 1,
                                         0 if highpass else 1,
                                         0 if lowpass else 1)
        return self._cmd(cmd, "+DMOSETFILTER") == "+DMOSETFILTER:0"

    def set_tail(self, on):
        return self._cmd("AT+SETTAIL=%d" % (1 if on else 0), "+DMOSETTAIL") == "+DMOSETTAIL:0"

    def read_rssi(self):
        """Fresh RSSI reading, or None if the module didn't answer."""
        r = self._cmd("RSSI?", "RSSI", 150)
        if r:
            try:
                self.rssi = int(r.split("=", 1)[1])
                return self.rssi
            except (IndexError, ValueError):
                pass
        return None

    # ---------------------------------------------------------- pins
    def set_power(self, high):
        if high:
            Pin(self.hl_num, Pin.IN)               # floating = 1 W
        else:
            Pin(self.hl_num, Pin.OUT, value=0)     # low = 0.5 W

    def sleep(self, on):
        self.pd.value(0 if on else 1)

    def busy(self):
        return self.sq.value() == 0

    def tx(self, on):
        self.transmitting = bool(on)
        self.ptt.value(0 if on else 1)
