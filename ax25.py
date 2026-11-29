# ax25.py - AX.25 UI frame building + HDLC/NRZI tone stream (pure Python)


def crc16_x25(data):
    crc = 0xFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            if crc & 1:
                crc = (crc >> 1) ^ 0x8408
            else:
                crc >>= 1
    return crc ^ 0xFFFF


def split_call(call):
    call = call.upper().strip()
    if "-" in call:
        base, ssid = call.split("-", 1)
        ssid = int(ssid)
    else:
        base, ssid = call, 0
    if not (1 <= len(base) <= 6) or not (0 <= ssid <= 15):
        raise ValueError("bad callsign: " + call)
    return base, ssid


def encode_addr(call, last):
    """'WIDE1*' style suffix sets the H (has-been-repeated) bit."""
    h = call.endswith("*")
    base, ssid = split_call(call.rstrip("*"))
    base = base + " " * (6 - len(base))
    out = bytearray(7)
    for i in range(6):
        out[i] = ord(base[i]) << 1
    out[6] = (0x80 if h else 0) | 0x60 | (ssid << 1) | (1 if last else 0)
    return out


def build_frame(addrs, info):
    """addrs = [dest, src, digi1, ...]; info is str or bytes. Adds FCS."""
    frame = bytearray()
    for i, a in enumerate(addrs):
        frame += encode_addr(a, i == len(addrs) - 1)
    frame += b"\x03\xf0"
    frame += info.encode() if isinstance(info, str) else info
    fcs = crc16_x25(frame)
    frame.append(fcs & 0xFF)
    frame.append(fcs >> 8)
    return frame


def add_fcs(frame):
    out = bytearray(frame)
    fcs = crc16_x25(out)
    out.append(fcs & 0xFF)
    out.append(fcs >> 8)
    return out


def valid_frame(f):
    """Sanity check for a host-supplied AX.25 frame (no FCS): any frame type."""
    if len(f) < 15 or len(f) > 400:
        return False
    for i in range(6, min(len(f), 70), 7):
        if f[i] & 1:
            return i >= 13 and i + 1 < len(f)
    return False


def build_ui_frame(src, dest, path, info):
    """src/dest/path entries like 'N0CALL-7'; info is str or bytes."""
    return build_frame([dest, src] + [p for p in path if p], info)


def _decode_addr(b):
    call = "".join(chr(c >> 1) for c in b[:6]).strip()
    ssid = (b[6] >> 1) & 15
    return (call + "-%d" % ssid) if ssid else call, bool(b[6] & 0x80)


def decode_frame(frame, has_fcs=True):
    """-> {'dest','src','path':[[call,h],...],'info':bytes} or None."""
    if has_fcs:
        if len(frame) < 18 or crc16_x25(frame[:-2]) != frame[-2] | (frame[-1] << 8):
            return None
        frame = frame[:-2]
    i, addrs = 0, []
    while i + 7 <= len(frame):
        addrs.append(_decode_addr(frame[i:i + 7]))
        last = frame[i + 6] & 1
        i += 7
        if last:
            break
    if len(addrs) < 2 or len(addrs) > 10 or i + 2 > len(frame):
        return None
    if frame[i] != 0x03 or frame[i + 1] != 0xF0:
        return None
    return {"dest": addrs[0][0], "src": addrs[1][0],
            "path": [[c, h] for c, h in addrs[2:]], "info": bytes(frame[i + 2:])}


def to_str(b):
    """bytes -> str without failing on non-UTF-8 bytes (MicroPython-safe)."""
    try:
        return b.decode()
    except Exception:
        return "".join(chr(c) for c in b)


def tnc2(p):
    path = p["path"]
    last_h = -1
    for i, (c, h) in enumerate(path):
        if h:
            last_h = i
    parts = [c + ("*" if i == last_h else "") for i, (c, h) in enumerate(path)]
    return "%s>%s%s:%s" % (p["src"], p["dest"], "".join("," + x for x in parts),
                           to_str(p["info"]) if isinstance(p["info"], bytes) else p["info"])


def to_tones(frame, pre_flags=40, post_flags=3):
    """Return bytearray of tones per bit: 1 = mark (1200 Hz), 0 = space (2200 Hz).
    HDLC bit stuffing + NRZI (a 0 bit toggles the tone), LSB first."""
    out = bytearray()
    tone = 1

    for _ in range(pre_flags):
        for i in range(8):
            if not (0x7E >> i) & 1:
                tone ^= 1
            out.append(tone)

    ones = 0
    for byte in frame:
        for i in range(8):
            bit = (byte >> i) & 1
            if bit:
                out.append(tone)
                ones += 1
                if ones == 5:            # stuff a zero
                    tone ^= 1
                    out.append(tone)
                    ones = 0
            else:
                tone ^= 1
                out.append(tone)
                ones = 0

    for _ in range(post_flags):
        for i in range(8):
            if not (0x7E >> i) & 1:
                tone ^= 1
            out.append(tone)
    return out


def flags_for_ms(ms):
    return max(4, int(ms * 1200 // 8000))
