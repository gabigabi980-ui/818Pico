# web.py - small async HTTP server + JSON API
import asyncio
import binascii
import json
import machine
import os
import time
import config
import ws

_REASON = {200: "OK", 400: "Bad Request", 401: "Unauthorized", 404: "Not Found",
           503: "Service Unavailable"}
AUDIO_RATE = 13200
MAX_LISTENERS = 2
MAX_LIVE = 3
AUDIO_STALL_MS = 1000         # web PTT drops if the browser stops sending audio
TOKEN_MS = 60000


class _Capture:
    def __init__(self):
        self.buf = bytearray()

    def write(self, d):
        self.buf += d.encode() if isinstance(d, str) else d

    async def drain(self):
        pass


class WebServer:
    def __init__(self, app, port=80):
        self.app = app
        self.port = port
        self.live = 0
        self.tokens = {}              # one-time tokens for the PTT WebSocket
        self.ptt_busy = False

    async def start(self):
        await asyncio.start_server(self._handle, "0.0.0.0", self.port)
        print("web: listening on", self.port)

    # ------------------------------------------------------------- http
    def _authorized(self, headers):
        w = self.app.cfg["web"]
        if not w.get("password"):
            return True
        want = binascii.b2a_base64(("%s:%s" % (w["user"], w["password"])).encode()).strip()
        got = headers.get("authorization", "")
        return got.startswith("Basic ") and got[6:].encode() == want

    async def _send(self, w, code, body, ctype="application/json", extra=""):
        if not isinstance(body, (bytes, bytearray)):
            body = body.encode()
        w.write(("HTTP/1.0 %d %s\r\nContent-Type: %s\r\nContent-Length: %d\r\n"
                "Cache-Control: no-store\r\n%sConnection: close\r\n\r\n"
                % (code, _REASON.get(code, ""), ctype, len(body), extra)).encode())
        w.write(body)
        await w.drain()

    async def _json(self, w, obj, code=200):
        await self._send(w, code, json.dumps(obj))

    async def _file(self, w, path, ctype):
        try:
            with open(path, "rb") as f:
                w.write(("HTTP/1.0 200 OK\r\nContent-Type: %s\r\nConnection: close\r\n\r\n" % ctype).encode())
                while True:
                    chunk = f.read(1024)
                    if not chunk:
                        break
                    w.write(chunk)
                    await w.drain()
        except OSError:
            await self._send(w, 404, "not found", "text/plain")

    async def _handle(self, r, w):
        try:
            line = await asyncio.wait_for(r.readline(), 5)
            if not line:
                return
            method, path = line.decode().split(" ")[:2]
            headers = {}
            while True:
                h = await asyncio.wait_for(r.readline(), 5)
                if h in (b"\r\n", b"\n", b""):
                    break
                k, _, v = h.decode().partition(":")
                headers[k.strip().lower()] = v.strip()
            if path.startswith("/ws/ptt"):
                return await self._ws_ptt(r, w, headers, path)
            n = int(headers.get("content-length", 0))
            body = await r.readexactly(n) if n else b""
            if not self._authorized(headers):
                await self._send(w, 401, "login required", "text/plain",
                                 'WWW-Authenticate: Basic realm="SA818"\r\n')
                return
            data = json.loads(body) if body else {}
            await self._route(method, path.split("?")[0], data, w)
        except Exception as e:
            print("web error:", e)
            try:
                await self._json(w, {"ok": False, "error": str(e)}, 400)
            except Exception:
                pass
        finally:
            try:
                w.close()
                await w.wait_closed()
            except Exception:
                pass

    # ------------------------------------------------------------- web PTT
    def _new_token(self):
        now = time.ticks_ms()
        for k in [k for k, t in self.tokens.items() if time.ticks_diff(now, t) > TOKEN_MS]:
            del self.tokens[k]
        t = binascii.hexlify(os.urandom(8)).decode()
        self.tokens[t] = now
        return t

    def _token_ok(self, path):
        q = path.split("?", 1)[1] if "?" in path else ""
        for part in q.split("&"):
            if part.startswith("t="):
                t = part[2:]
                ts = self.tokens.pop(t, None)
                return ts is not None and time.ticks_diff(time.ticks_ms(), ts) < TOKEN_MS
        return False

    async def _ws_ptt(self, r, w, headers, path):
        """Browser push-to-talk. Text "ptt:1"/"ptt:0" keys/unkeys; binary
        frames are u8 mono audio at voice.RATE. Replies are JSON text frames.
        Safety: unkeys on release, disconnect, audio stall and time-out."""
        app = self.app
        if not (self._authorized(headers) or self._token_ok(path)):
            return await self._send(w, 401, "login required", "text/plain")
        key = headers.get("sec-websocket-key")
        if headers.get("upgrade", "").lower() != "websocket" or not key:
            return await self._send(w, 400, "WebSocket expected", "text/plain")
        if app.voice is None:
            return await self._send(w, 503, "web PTT audio unavailable", "text/plain")
        if self.ptt_busy:
            return await self._send(w, 409, "PTT is open in another browser", "text/plain")
        w.write(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n"
                b"Connection: Upgrade\r\nSec-WebSocket-Accept: " + ws.accept_key(key) + b"\r\n\r\n")
        await w.drain()
        self.ptt_busy = True
        st = {"keyed": False, "last": 0, "t0": 0, "player": None}

        async def send(obj):
            try:
                w.write(ws.frame(ws.OP_TEXT, json.dumps(obj).encode()))
                await w.drain()
            except Exception:
                pass

        def unkey():
            if st["keyed"]:
                st["keyed"] = False
                app.voice.stop()
                app.voice_key(False, "web")

        async def watchdog():
            while True:
                await asyncio.sleep_ms(100)
                if not st["keyed"]:
                    continue
                now = time.ticks_ms()
                if time.ticks_diff(now, st["last"]) > AUDIO_STALL_MS:
                    unkey()
                    await send({"tx": False, "reason": "audio stopped (connection?)"})
                elif time.ticks_diff(now, st["t0"]) > app.cfg["radio"]["tot"] * 1000:
                    unkey()
                    app.display.flash("TIME OUT", 2000)
                    await send({"tx": False, "reason": "time-out timer"})

        wd = asyncio.create_task(watchdog())
        try:
            await send({"tx": False, "rate": 8000, "tot": app.cfg["radio"]["tot"]})
            while True:
                op, data = await ws.read_frame(r)
                if op == ws.OP_CLOSE:
                    break
                if op == ws.OP_PING:
                    w.write(ws.frame(ws.OP_PONG, data))
                    await w.drain()
                elif op == ws.OP_TEXT:
                    cmd = bytes(data).decode()
                    if cmd == "ptt:1" and not st["keyed"]:
                        err = app.voice_key(True, "web")
                        if err:
                            await send({"tx": False, "error": err})
                            continue
                        app.voice.start()
                        st["player"] = asyncio.create_task(app.voice.run())
                        st["keyed"], st["t0"], st["last"] = True, time.ticks_ms(), time.ticks_ms()
                        await send({"tx": True})
                    elif cmd == "ptt:0" and st["keyed"]:
                        # let the buffered tail of the transmission play out (<= 300 ms)
                        for _ in range(30):
                            if app.voice.buffered_ms() <= 10:
                                break
                            await asyncio.sleep_ms(10)
                        unkey()
                        await send({"tx": False})
                elif op in (ws.OP_BIN, ws.OP_CONT) and st["keyed"]:
                    st["last"] = time.ticks_ms()
                    app.voice.feed(data)
        except Exception:
            pass                                    # disconnect or bad frame
        finally:
            unkey()
            wd.cancel()
            self.ptt_busy = False

    async def _live(self, w):
        """Server-Sent Events: pushes the meter state within ~80 ms of a change."""
        if self.live >= MAX_LIVE:
            return await self._send(w, 503, "Too many live clients", "text/plain")
        self.live += 1
        try:
            w.write(b"HTTP/1.0 200 OK\r\nContent-Type: text/event-stream\r\n"
                    b"Cache-Control: no-store\r\nConnection: close\r\n\r\nretry: 2000\n\n")
            await w.drain()
            last, t = None, 0
            while True:
                m = self.app.meter()
                now = time.ticks_ms()
                if m != last or time.ticks_diff(now, t) > 10000:   # change or keep-alive
                    w.write(("data: %s\n\n" % json.dumps(m)).encode())
                    await w.drain()
                    last, t = m, now
                await asyncio.sleep_ms(80)
        except Exception:
            pass                                    # client went away
        finally:
            self.live -= 1

    async def _audio(self, w):
        """Live receiver audio: raw unsigned 8-bit mono at 13.2 kHz, until the
        client disconnects. Taken from the APRS receive input (SA818 AF_OUT)."""
        m = self.app.modem
        if not m:
            return await self._send(w, 404, "Receive audio input is off (enable APRS receive and wire AF_OUT to GP26)", "text/plain")
        if len(m.listeners) >= MAX_LISTENERS:
            return await self._send(w, 503, "Too many listeners", "text/plain")
        q = []
        m.listeners.append(q)
        try:
            w.write(("HTTP/1.0 200 OK\r\nContent-Type: application/octet-stream\r\n"
                    "Cache-Control: no-store\r\nX-Sample-Rate: %d\r\nConnection: close\r\n\r\n" % AUDIO_RATE).encode())
            await w.drain()
            while True:
                if q:
                    data = b"".join(q)
                    q.clear()
                    w.write(data)
                    await w.drain()
                else:
                    await asyncio.sleep_ms(20)
        except Exception:
            pass                                # listener went away
        finally:
            m.listeners[:] = [x for x in m.listeners if x is not q]

    # ------------------------------------------------------------- api
    async def api(self, method, path, data):
        """Call an API route without HTTP (used by the BLE config service)."""
        if path in ("/audio", "/api/live"):
            return 400, {"error": "streams only over Wi-Fi; use /api/meter"}
        cap = _Capture()
        await self._route(method, path, data, cap)
        raw = bytes(cap.buf)
        head, _, body = raw.partition(b"\r\n\r\n")
        code = int(head.split(b" ")[1]) if head else 500
        try:
            return code, json.loads(body)
        except ValueError:
            return code, {"text": body.decode()}

    async def _route(self, method, path, d, w):
        app = self.app
        cfg = app.cfg
        if method == "GET":
            if path == "/audio":
                return await self._audio(w)
            if path == "/api/live":
                return await self._live(w)
            if path == "/api/meter":
                return await self._json(w, app.meter())
            if path == "/api/token":
                return await self._json(w, {"t": self._new_token()})
            if path in ("/", "/index.html"):
                return await self._file(w, "www/index.html", "text/html")
            if path == "/api/status":
                return await self._json(w, app.status())
            if path == "/api/config":
                c = json.loads(json.dumps(cfg))
                c["wifi"]["password"] = ""
                c["web"]["password"] = ""
                c["ctcss_list"] = config.CTCSS
                c["bands"] = config.BANDS
                return await self._json(w, c)
            if path == "/api/heard":
                return await self._json(w, app.station.heard_list())
            if path == "/api/messages":
                st = app.station
                now = time.ticks_ms()
                fix = lambda lst: [dict(m, age=time.ticks_diff(now, m["t"]) // 1000) for m in lst]
                st.unread = 0
                return await self._json(w, {"inbox": fix(st.inbox), "outbox": fix(st.outbox)})
            return await self._send(w, 404, "not found", "text/plain")

        if method != "POST":
            return await self._send(w, 404, "not found", "text/plain")

        if path == "/api/channel":
            app.select_channel(int(d["index"]))
            return await self._json(w, {"ok": app.radio.error == "", "error": app.radio.error})

        if path == "/api/channels":
            lo, hi = config.BANDS[cfg["radio"]["band"]]
            chans = []
            for c in d["channels"]:
                ch = {"name": str(c["name"])[:12], "rx": float(c["rx"]), "tx": float(c["tx"]),
                      "ctcss_tx": float(c.get("ctcss_tx") or 0),
                      "ctcss_rx": float(c.get("ctcss_rx") or 0)}
                for f in (ch["rx"], ch["tx"]):
                    if not lo <= f <= hi:
                        return await self._json(w, {"ok": False, "error": "%.4f out of band" % f}, 400)
                chans.append(ch)
            if not chans:
                return await self._json(w, {"ok": False, "error": "need one channel"}, 400)
            cfg["channels"] = chans
            cfg["radio"]["channel"] = min(cfg["radio"]["channel"], len(chans) - 1)
            config.save(cfg)
            app.apply_radio()
            return await self._json(w, {"ok": True})

        if path == "/api/radio":
            r = cfg["radio"]
            for k in ("bandwidth", "squelch", "volume", "tot", "smeter_s1", "smeter_s9"):
                if k in d:
                    r[k] = int(d[k])
            for k in ("emphasis", "highpass", "lowpass", "tail"):
                if k in d:
                    r[k] = bool(d[k])
            if d.get("power") in ("high", "low"):
                r["power"] = d["power"]
            if d.get("band") in config.BANDS:
                r["band"] = d["band"]
            r["squelch"] = max(0, min(8, r["squelch"]))
            r["volume"] = max(1, min(8, r["volume"]))
            config.save(cfg)
            app.apply_radio()
            return await self._json(w, {"ok": app.radio.error == "", "error": app.radio.error})

        if path == "/api/aprs":
            a, ref = cfg["aprs"], config.DEFAULTS["aprs"]
            for k, v in d.items():
                if k not in ref:
                    continue
                t = type(ref[k])
                a[k] = str(v).strip() if t is str else (bool(v) if t is bool else t(v))
            a["callsign"] = a["callsign"].upper()
            a["ssid"] = max(0, min(15, a["ssid"]))
            a["interval"] = max(60, a["interval"])
            app.afsk.set_level(a["level"])
            config.save(cfg)
            return await self._json(w, {"ok": True, "error": app.station.validate(),
                                        "note": "reboot to apply RX on/off" if "rx" in d else ""})

        if path == "/api/kiss":
            k, ref = cfg["kiss"], config.DEFAULTS["kiss"]
            for key, v in d.items():
                if key in ref:
                    t = type(ref[key])
                    k[key] = str(v).strip() if t is str else (bool(v) if t is bool else t(v))
            config.save(cfg)
            return await self._json(w, {"ok": True, "note": "saved – reboot to apply BLE/TCP changes"})

        if path == "/api/message":
            try:
                app.station.send_message(str(d["to"]), str(d["text"]))
            except ValueError as e:
                return await self._json(w, {"ok": False, "error": str(e)}, 400)
            return await self._json(w, {"ok": True})

        if path == "/api/messages/clear":
            app.station.inbox.clear()
            app.station.outbox[:] = [m for m in app.station.outbox if m["state"] == "pending"]
            app.station.unread = 0
            return await self._json(w, {"ok": True})

        if path == "/api/beacon":
            if d.get("status"):
                app.station.request = ("status", str(d["status"]))
            else:
                app.station.request = ("pos",)
            return await self._json(w, {"ok": True})

        if path == "/api/testtone":
            if app.voice_tx or app.station.validate():
                return await self._json(w, {"ok": False, "error": app.station.validate() or "PTT busy"}, 400)
            secs = max(1, min(10, int(d.get("seconds", 5))))
            if d.get("tone") == "alt":
                tones = bytearray([1, 0]) * (600 * secs)
            else:
                tones = bytearray([1 if d.get("tone", "mark") == "mark" else 0]) * (1200 * secs)
            app.transmit_tones(tones, cfg["aprs"]["freq"])
            return await self._json(w, {"ok": True})

        if path == "/api/wifi":
            cfg["wifi"]["ssid"] = str(d.get("ssid", ""))
            if d.get("password"):
                cfg["wifi"]["password"] = str(d["password"])
            config.save(cfg)
            return await self._json(w, {"ok": True, "note": "reboot to apply"})

        if path == "/api/web":
            cfg["web"]["user"] = str(d.get("user", "admin"))
            cfg["web"]["password"] = str(d.get("password", ""))
            config.save(cfg)
            return await self._json(w, {"ok": True})

        if path == "/api/reboot":
            await self._json(w, {"ok": True})
            await asyncio.sleep_ms(300)
            machine.reset()

        await self._send(w, 404, "not found", "text/plain")
