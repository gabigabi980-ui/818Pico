# ssd1306.py - compact SSD1306 I2C OLED driver (128x64 / 128x32)
import framebuf


class SSD1306_I2C(framebuf.FrameBuffer):
    def __init__(self, width, height, i2c, addr=0x3C, flip=False):
        self.width, self.height = width, height
        self.i2c, self.addr = i2c, addr
        self.pages = height // 8
        self.buffer = bytearray(self.pages * width)
        super().__init__(self.buffer, width, height, framebuf.MONO_VLSB)
        seg, com = (0xA0, 0xC0) if flip else (0xA1, 0xC8)
        for c in (0xAE, 0x20, 0x00, 0x40, seg, 0xA8, height - 1, com,
                  0xD3, 0x00, 0xDA, 0x12 if height == 64 else 0x02,
                  0xD5, 0x80, 0xD9, 0xF1, 0xDB, 0x30, 0x81, 0xCF,
                  0xA4, 0xA6, 0x8D, 0x14, 0xAF):
            self.cmd(c)
        self.fill(0)
        self.show()

    def cmd(self, c):
        self.i2c.writeto(self.addr, bytes((0x80, c)))

    def contrast(self, v):
        self.cmd(0x81)
        self.cmd(v & 0xFF)

    def power(self, on):
        self.cmd(0xAF if on else 0xAE)

    def show(self):
        for c in (0x21, 0, self.width - 1, 0x22, 0, self.pages - 1):
            self.cmd(c)
        self.i2c.writevto(self.addr, (b"\x40", self.buffer))
