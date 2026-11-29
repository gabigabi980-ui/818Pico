# ws.py - minimal WebSocket server helpers (RFC 6455) for MicroPython
import binascii
import micropython

GUID = b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
OP_CONT, OP_TEXT, OP_BIN, OP_CLOSE, OP_PING, OP_PONG = 0, 1, 2, 8, 9, 10
MAX_FRAME = 8192


def _sha1_py(msg):
    """Pure-Python SHA-1 fallback (only used once per connection)."""
    M = 0xFFFFFFFF
    h = [0x67452301, 0xEFCDAB89, 0x98BADCFE, 0x10325476, 0xC3D2E1F0]
    ml = len(msg) * 8
    msg = bytearray(msg) + b"\x80"
    while len(msg) % 64 != 56:
        msg.append(0)
    msg += ml.to_bytes(8, "big")
    for i in range(0, len(msg), 64):
        w = [int.from_bytes(msg[i + j * 4:i + j * 4 + 4], "big") for j in range(16)]
        for j in range(16, 80):
            x = w[j - 3] ^ w[j - 8] ^ w[j - 14] ^ w[j - 16]
            w.append(((x << 1) | (x >> 31)) & M)
        a, b, c, d, e = h
        for j in range(80):
            if j < 20:
                f, k = (b & c) | ((~b) & d), 0x5A827999
            elif j < 40:
                f, k = b ^ c ^ d, 0x6ED9EBA1
            elif j < 60:
                f, k = (b & c) | (b & d) | (c & d), 0x8F1BBCDC
            else:
                f, k = b ^ c ^ d, 0xCA62C1D6
            t = (((a << 5) | (a >> 27)) + f + e + k + w[j]) & M
            e, d, c, b, a = d, c, ((b << 30) | (b >> 2)) & M, a, t
        h = [(x + y) & M for x, y in zip(h, (a, b, c, d, e))]
    return b"".join(x.to_bytes(4, "big") for x in h)


def _sha1(data):
    try:
        import hashlib
        return hashlib.sha1(data).digest()
    except (ImportError, AttributeError, ValueError):
        return _sha1_py(data)


def accept_key(key):
    return binascii.b2a_base64(_sha1(key.encode() + GUID)).strip()


@micropython.viper
def unmask(buf: ptr8, n: int, m: ptr8):
    i = 0
    while i < n:
        buf[i] = buf[i] ^ m[i & 3]
        i += 1


async def read_frame(r):
    """-> (opcode, bytearray payload). Client frames are always masked."""
    h = await r.readexactly(2)
    op, n = h[0] & 0x0F, h[1] & 0x7F
    masked = h[1] & 0x80
    if n == 126:
        e = await r.readexactly(2)
        n = (e[0] << 8) | e[1]
    elif n == 127:
        n = int.from_bytes(await r.readexactly(8), "big")
    if n > MAX_FRAME:
        raise ValueError("frame too big")
    m = await r.readexactly(4) if masked else None
    data = bytearray(await r.readexactly(n)) if n else bytearray()
    if m:
        unmask(data, n, m)
    return op, data


def frame(op, payload=b""):
    n = len(payload)
    if n < 126:
        head = bytes((0x80 | op, n))
    elif n < 65536:
        head = bytes((0x80 | op, 126, n >> 8, n & 0xFF))
    else:
        head = bytes((0x80 | op, 127)) + n.to_bytes(8, "big")
    return head + payload
