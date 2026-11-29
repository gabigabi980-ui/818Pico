# kiss.py - KISS framing (pure Python)
FEND = 0xC0
FESC = 0xDB
TFEND = 0xDC
TFESC = 0xDD

CMD_DATA = 0x00
CMD_TXDELAY = 0x01
CMD_PERSIST = 0x02
CMD_SLOTTIME = 0x03
CMD_TXTAIL = 0x04
CMD_FULLDUP = 0x05
CMD_SETHW = 0x06
CMD_RETURN = 0x0F


def encode(data, port=0, cmd=CMD_DATA):
    out = bytearray((FEND, ((port & 0x0F) << 4) | (cmd & 0x0F)))
    for b in data:
        if b == FEND:
            out += b"\xdb\xdc"
        elif b == FESC:
            out += b"\xdb\xdd"
        else:
            out.append(b)
    out.append(FEND)
    return out


class Decoder:
    """Feed arbitrary byte chunks; returns list of (cmd, port, payload)."""

    def __init__(self):
        self.buf = bytearray()
        self.esc = False

    def feed(self, data):
        out = []
        for b in data:
            if b == FEND:
                if self.buf:
                    t = self.buf[0]
                    out.append((t & 0x0F, t >> 4, bytes(self.buf[1:])))
                self.buf = bytearray()
                self.esc = False
            elif self.esc:
                self.buf.append(FEND if b == TFEND else (FESC if b == TFESC else b))
                self.esc = False
            elif b == FESC:
                self.esc = True
            else:
                self.buf.append(b)
                if len(self.buf) > 1100:          # runaway / garbage
                    self.buf = bytearray()
        return out
