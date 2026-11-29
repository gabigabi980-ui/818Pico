# main.py - Pico W + SA818 FM / APRS controller with OLED and web UI
import asyncio
import time
from machine import Pin

import config
from config import PINS
from sa818 import SA818
from afsk import AFSK
from station import Station
from display import Display
from web import WebServer
import net


class App:
    def __init__(self):
        self.cfg = config.load()
        self.net = {}
        self.voice_tx = False
        self.voice_src = None             # "button" or "web" while voice PTT is keyed
        self.tx_start = 0
        self.t_boot = time.ticks_ms()

        self.display = Display(self, PINS["i2c_id"], PINS["i2c_sda"], PINS["i2c_scl"])
        self.display.flash("Pico SA818\nstarting...", 3000)

        self.radio = SA818(PINS["sa818_uart"], PINS["sa818_tx"], PINS["sa818_rx"],
                           PINS["sa818_ptt"], PINS["sa818_pd"], PINS["sa818_hl"],
                           PINS["sa818_sq"])
        time.sleep_ms(500)                      # module boot time
        if self.radio.connect():
            self.apply_radio()
        else:
            self.display.flash("SA818\nnot responding", 3000)

        self.afsk = AFSK(PINS["afsk_out"], self.cfg["aprs"]["level"])
        self.voice = None                 # browser-mic audio -> MIC_IN
        try:
            from voice import VoicePlayer
            self.voice = VoicePlayer(self.afsk.cc_addr, self.afsk.idle)
        except Exception as e:
            print("web PTT audio unavailable:", e)
        self.gps = None
        if self.cfg["gps"]["enabled"]:
            from gps import GPS
            self.gps = GPS(PINS["gps_uart"], PINS["gps_tx"], PINS["gps_rx"],
                           self.cfg["gps"]["baud"])
        self.station = Station(self)
        self.modem = None
        if self.cfg["aprs"]["rx"]:
            try:
                from modem import Modem
                self.modem = Modem(self, PINS["rx_adc"], PINS["batt_adc"])
            except Exception as e:
                print("APRS RX disabled:", e)

        self.ble = None
        k = self.cfg["kiss"]
        if k["ble"] or k["ble_config"]:
            try:
                from ble_link import BLELink
                self.ble = BLELink(self, k["ble_name"], k["ble"], k["ble_config"])
            except Exception as e:
                print("Bluetooth unavailable:", e)
        self.web = WebServer(self)
        self.tnc = None
        try:
            from tnc import TNC
            self.tnc = TNC(self)
        except Exception as e:
            print("KISS TNC disabled:", e)

        self.btn_ptt = Pin(PINS["btn_ptt"], Pin.IN, Pin.PULL_UP)
        self.btn_mode = Pin(PINS["btn_mode"], Pin.IN, Pin.PULL_UP)

    # ------------------------------------------------------------ radio
    def channel(self):
        return self.cfg["channels"][self.cfg["radio"]["channel"]]

    def apply_radio(self):
        r, ch, rd = self.cfg["radio"], self.channel(), self.radio
        if rd.transmitting:
            return
        rd.set_group(r["bandwidth"], ch["tx"], ch["rx"],
                     config.ctcss_code(ch["ctcss_tx"]), r["squelch"],
                     config.ctcss_code(ch["ctcss_rx"]))
        err = rd.error
        rd.set_volume(r["volume"])
        rd.set_filter(r["emphasis"], r["highpass"], r["lowpass"])
        rd.set_tail(r["tail"])
        rd.set_power(r["power"] == "high")
        rd.error = err

    def select_channel(self, idx):
        if 0 <= idx < len(self.cfg["channels"]):
            self.cfg["radio"]["channel"] = idx
            config.save(self.cfg)
            self.apply_radio()
            self.display.flash("CH%d\n%s" % (idx + 1, self.channel()["name"]), 1000)

    def transmit_tones(self, tones, freq, label="APRS TX"):
        """Blocking: retune if needed, key up, play AFSK, unkey, restore."""
        ch, r = self.channel(), self.cfg["radio"]
        retune = abs(freq - ch["tx"]) > 0.00001 or ch["ctcss_tx"]
        if retune:
            self.radio.set_group(r["bandwidth"], freq, freq, "0000", r["squelch"], "0000")
        self.display.flash(label, 2000)
        self.radio.tx(True)
        time.sleep_ms(40)
        try:
            self.afsk.play(tones, self.cfg["aprs"]["disable_irq"])
        finally:
            time.sleep_ms(20)
            self.radio.tx(False)
        if retune:
            time.sleep_ms(100)
            self.apply_radio()

    # ------------------------------------------------------------ tasks
    def voice_key(self, on, src):
        """Single owner for voice PTT (hardware button or web). Returns an
        error string when keying is refused, "" on success."""
        if on:
            if self.voice_tx:
                return "PTT already in use (%s)" % self.voice_src
            if self.radio.transmitting:
                return "radio busy transmitting APRS"
            self.voice_tx, self.voice_src = True, src
            self.tx_start = time.ticks_ms()
            self.radio.tx(True)
            return ""
        if self.voice_tx and self.voice_src == src:
            self.radio.tx(False)
            self.voice_tx, self.voice_src = False, None
        return ""

    async def buttons(self):
        mode_down = None
        while True:
            # hardware push-to-talk with time-out timer
            pressed = self.btn_ptt.value() == 0
            if pressed and not self.voice_tx:
                self.voice_key(True, "button")
            elif self.voice_src == "button" and (not pressed or time.ticks_diff(
                    time.ticks_ms(), self.tx_start) > self.cfg["radio"]["tot"] * 1000):
                self.voice_key(False, "button")
                if pressed:
                    self.display.flash("TIME OUT", 2000)
                    while self.btn_ptt.value() == 0:      # wait for release
                        await asyncio.sleep_ms(50)
            # mode: short = next page, long = next channel
            if self.btn_mode.value() == 0:
                if mode_down is None:
                    mode_down = time.ticks_ms()
            elif mode_down is not None:
                held = time.ticks_diff(time.ticks_ms(), mode_down)
                mode_down = None
                if held > 700 and not self.voice_tx:
                    n = len(self.cfg["channels"])
                    self.select_channel((self.cfg["radio"]["channel"] + 1) % n)
                elif held > 30:
                    self.display.next_page()
            await asyncio.sleep_ms(20)

    def s_meter(self):
        """S-units 1..9 while the squelch is open, 0 when idle or transmitting."""
        rd, r = self.radio, self.cfg["radio"]
        if rd.transmitting or not rd.busy() or rd.rssi is None:
            return 0
        lo, hi = r["smeter_s1"], max(r["smeter_s1"] + 8, r["smeter_s9"])
        return max(1, min(9, 1 + (rd.rssi - lo) * 8 // (hi - lo)))

    def meter(self):
        """Small, fast-changing state for the live S-meter (web SSE, app, OLED)."""
        rd = self.radio
        return {"s": self.s_meter(), "busy": rd.busy(), "tx": rd.transmitting,
                "rssi": rd.rssi, "ch": self.cfg["radio"]["channel"]}

    async def poll_radio(self):
        """Watch the squelch line every 40 ms. The moment it opens, read RSSI
        and redraw; while open, refresh RSSI every 250 ms."""
        was, last, fails = False, 0, 0
        while True:
            rd = self.radio
            busy = rd.busy() and not rd.transmitting
            now = time.ticks_ms()
            every = 5000 if fails >= 5 else (250 if busy else 2000)
            opened = busy and not was
            if not rd.transmitting and (opened or time.ticks_diff(now, last) >= every):
                fails = 0 if rd.read_rssi() is not None else fails + 1
                last = time.ticks_ms()
            if busy != was:
                self.display.render()             # instant OLED update on open/close
            was = busy
            await asyncio.sleep_ms(40)

    def status(self):
        rd = self.radio
        return {
            "uptime": time.ticks_diff(time.ticks_ms(), self.t_boot) // 1000,
            "radio": {"ok": rd.ok, "version": rd.version, "error": rd.error,
                      "tx": rd.transmitting, "busy": rd.busy(), "rssi": rd.rssi, "s": self.s_meter(),
                      "channel": self.cfg["radio"]["channel"], "ch": self.channel(),
                      "power": self.cfg["radio"]["power"]},
            "aprs": self.station.status(),
            "gps": self.gps.status() if self.gps else None,
            "net": self.net,
            "tnc": self.tnc.status() if self.tnc else None,
            "ble": self.ble.status() if self.ble else None,
            "ptt": {"keyed": self.voice_tx, "src": self.voice_src,
                    "web_audio": self.voice is not None,
                    "buffer_ms": self.voice.buffered_ms() if self.voice else 0},
            "audio": {"available": self.modem is not None,
                      "listeners": len(self.modem.listeners) if self.modem else 0},
        }

    async def main(self):
        self.net = net.start(self.cfg["wifi"], lambda m: self.display.flash(m, 1000))
        print("network:", self.net)
        self.display.flash("%s\n%s" % (self.net["mode"], self.net["ip"]), 3000)
        await self.web.start()
        tasks = [self.display.run(), self.buttons(), self.poll_radio()] + self.station.tasks()
        if self.gps:
            tasks.append(self.gps.run())
        if self.modem:
            tasks.append(self.modem.run())
        if self.tnc:
            tasks += self.tnc.tasks()
        if self.ble:
            tasks.append(self.ble.run())
        await asyncio.gather(*tasks)


app = App()
try:
    asyncio.run(app.main())
finally:
    app.radio.tx(False)          # never leave the transmitter keyed
    asyncio.new_event_loop()
