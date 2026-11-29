# Run on a PC: python3 tests/test_audio.py
# Live audio path: ring extraction (with wrap) + /audio HTTP streaming + cleanup.
import asyncio
import builtins
import os
import sys
import types

mp = types.ModuleType("micropython")
mp.viper = mp.native = lambda f: f
mp.const = lambda x: x
sys.modules["micropython"] = mp
sys.modules["machine"] = types.SimpleNamespace(reset=lambda: None)
builtins.ptr8 = builtins.ptr16 = builtins.ptr32 = object
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import demod_core as D  # noqa: E402
import web  # noqa: E402

asyncio.sleep_ms = lambda ms: asyncio.sleep(ms / 1000)

# ---- copy_audio: even bytes, wrapping around the 8 KB ring
RING = D.RING_MASK + 1
ring = bytearray(RING)
for i in range(0, RING, 2):
    ring[i] = (i // 2) & 0xFF          # audio
    ring[i + 1] = 0xEE                 # battery channel (must be skipped)
start, n = RING - 6, 10                # crosses the end of the ring
out = bytearray(n)
D.copy_audio(ring, out, start, n)
exp = bytes(((start + 2 * k) % RING // 2) & 0xFF for k in range(n))
assert bytes(out) == exp and 0xEE not in out, (bytes(out), exp)
# audio-only mode: both bytes are audio -> averaged pairs (with wrap)
ring2 = bytearray((i * 3) & 0xFF for i in range(RING))
out2 = bytearray(n)
D.copy_audio_avg(ring2, out2, start, n)
exp2 = bytes((ring2[(start + 2 * k) % RING] + ring2[(start + 2 * k + 1) % RING]) >> 1 for k in range(n))
assert bytes(out2) == exp2


# ---- /audio streaming through the real web server
class App:
    pass
app = App()
app.cfg = {"web": {"user": "admin", "password": ""}}
app.modem = types.SimpleNamespace(listeners=[])
srv = web.WebServer(app, port=18080)


async def main():
    server = await asyncio.start_server(srv._handle, "127.0.0.1", 18080)
    r, w = await asyncio.open_connection("127.0.0.1", 18080)
    w.write(b"GET /audio HTTP/1.1\r\nHost: x\r\n\r\n")
    await w.drain()
    head = await asyncio.wait_for(r.readuntil(b"\r\n\r\n"), 2)
    assert b"200 OK" in head and b"X-Sample-Rate: 13200" in head, head
    assert len(app.modem.listeners) == 1
    # modem pushes chunks like modem.run() does
    sent = b""
    for k in range(20):
        chunk = bytearray(bytes([(k * 7 + j) & 0xFF for j in range(330)]))
        for q in app.modem.listeners:
            q.append(chunk)
        sent += chunk
        await asyncio.sleep(0.01)
    got = b""
    while len(got) < len(sent):
        got += await asyncio.wait_for(r.read(4096), 2)
    assert got == sent, (len(got), len(sent))
    # second listener allowed, third refused
    r2, w2 = await asyncio.open_connection("127.0.0.1", 18080)
    w2.write(b"GET /audio HTTP/1.1\r\n\r\n")
    await w2.drain()
    await asyncio.wait_for(r2.readuntil(b"\r\n\r\n"), 2)
    r3, w3 = await asyncio.open_connection("127.0.0.1", 18080)
    w3.write(b"GET /audio HTTP/1.1\r\n\r\n")
    await w3.drain()
    assert b"503" in await asyncio.wait_for(r3.read(200), 2)
    assert len(app.modem.listeners) == 2
    # listener disconnects -> removed (identity, not equality)
    w.close()
    for _ in range(50):
        for q in app.modem.listeners:
            q.append(bytearray(b"x" * 300))
        await asyncio.sleep(0.02)
        if len(app.modem.listeners) == 1:
            break
    assert len(app.modem.listeners) == 1, len(app.modem.listeners)
    w2.close()
    w3.close()
    # receive input off -> clear message
    app.modem = None
    r4, w4 = await asyncio.open_connection("127.0.0.1", 18080)
    w4.write(b"GET /audio HTTP/1.1\r\n\r\n")
    await w4.drain()
    resp = await asyncio.wait_for(r4.read(400), 2)
    assert b"404" in resp and b"AF_OUT" in resp
    # BLE config path refuses /audio instead of hanging
    code, d = await srv.api("GET", "/audio", {})
    assert code == 400
    server.close()

asyncio.run(main())
print("AUDIO TESTS PASSED (ring extraction, HTTP stream, 2-listener limit, cleanup, errors)")
