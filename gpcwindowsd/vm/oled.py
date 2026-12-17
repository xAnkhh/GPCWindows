"""Virtual 128×64 1-bit OLED (directions Phase 6.9, emulator-behavior-proposals §6).

Drawing changes the framebuffer at once; the GUI takes a snapshot per completed
main iteration. Anything outside the screen is clipped (AF-22). Text draws only
the glyph's set pixels (transparent background, D-037).

Fonts: one original 5×7 glyph set drawn for GPCWindows (not copied from any font),
scaled by nearest neighbour into the documented cells: SMALL 7×10, MEDIUM 11×18,
LARGE 16×26 (OLED_FONT_*_WIDTH/HEIGHT). Codes 0x7F..0x88 are button icons; the
LARGE font has no bitmaps for them and draws them blank (ZL diag-6027).
"""
from __future__ import annotations

from math import isqrt

W, H = 128, 64
CELLS = {0: (7, 10, 1), 1: (11, 18, 2), 2: (16, 26, 3)}   # font → (cell w, cell h, scale)

# 5×7 glyphs, one int per row, bit 4 = leftmost column.
GLYPHS = {
    " ": (0, 0, 0, 0, 0, 0, 0), "!": (4, 4, 4, 4, 4, 0, 4), '"': (10, 10, 0, 0, 0, 0, 0),
    "#": (10, 31, 10, 10, 10, 31, 10), "$": (4, 15, 20, 14, 5, 30, 4), "%": (25, 26, 2, 4, 8, 11, 19),
    "&": (12, 18, 20, 8, 21, 18, 13), "'": (4, 4, 0, 0, 0, 0, 0), "(": (2, 4, 8, 8, 8, 4, 2),
    ")": (8, 4, 2, 2, 2, 4, 8), "*": (0, 4, 21, 14, 21, 4, 0), "+": (0, 4, 4, 31, 4, 4, 0),
    ",": (0, 0, 0, 0, 6, 4, 8), "-": (0, 0, 0, 31, 0, 0, 0), ".": (0, 0, 0, 0, 0, 6, 6),
    "/": (1, 1, 2, 4, 8, 16, 16), "0": (14, 17, 19, 21, 25, 17, 14), "1": (4, 12, 4, 4, 4, 4, 14),
    "2": (14, 17, 1, 6, 8, 16, 31), "3": (30, 1, 1, 14, 1, 1, 30), "4": (2, 6, 10, 18, 31, 2, 2),
    "5": (31, 16, 30, 1, 1, 17, 14), "6": (6, 8, 16, 30, 17, 17, 14), "7": (31, 1, 2, 4, 8, 8, 8),
    "8": (14, 17, 17, 14, 17, 17, 14), "9": (14, 17, 17, 15, 1, 2, 12), ":": (0, 6, 6, 0, 6, 6, 0),
    ";": (0, 6, 6, 0, 6, 4, 8), "<": (2, 4, 8, 16, 8, 4, 2), "=": (0, 0, 31, 0, 31, 0, 0),
    ">": (8, 4, 2, 1, 2, 4, 8), "?": (14, 17, 1, 2, 4, 0, 4), "@": (14, 17, 23, 21, 23, 16, 14),
    "A": (4, 10, 17, 17, 31, 17, 17), "B": (30, 17, 17, 30, 17, 17, 30), "C": (14, 17, 16, 16, 16, 17, 14),
    "D": (28, 18, 17, 17, 17, 18, 28), "E": (31, 16, 16, 30, 16, 16, 31), "F": (31, 16, 16, 30, 16, 16, 16),
    "G": (14, 17, 16, 23, 17, 17, 15), "H": (17, 17, 17, 31, 17, 17, 17), "I": (14, 4, 4, 4, 4, 4, 14),
    "J": (7, 2, 2, 2, 2, 18, 12), "K": (17, 18, 20, 24, 20, 18, 17), "L": (16, 16, 16, 16, 16, 16, 31),
    "M": (17, 27, 21, 21, 17, 17, 17), "N": (17, 25, 21, 19, 17, 17, 17), "O": (14, 17, 17, 17, 17, 17, 14),
    "P": (30, 17, 17, 30, 16, 16, 16), "Q": (14, 17, 17, 17, 21, 18, 13), "R": (30, 17, 17, 30, 20, 18, 17),
    "S": (15, 16, 16, 14, 1, 1, 30), "T": (31, 4, 4, 4, 4, 4, 4), "U": (17, 17, 17, 17, 17, 17, 14),
    "V": (17, 17, 17, 17, 17, 10, 4), "W": (17, 17, 17, 21, 21, 21, 10), "X": (17, 17, 10, 4, 10, 17, 17),
    "Y": (17, 17, 10, 4, 4, 4, 4), "Z": (31, 1, 2, 4, 8, 16, 31), "[": (14, 8, 8, 8, 8, 8, 14),
    "\\": (16, 16, 8, 4, 2, 1, 1), "]": (14, 2, 2, 2, 2, 2, 14), "^": (4, 10, 17, 0, 0, 0, 0),
    "_": (0, 0, 0, 0, 0, 0, 31), "`": (8, 4, 0, 0, 0, 0, 0), "a": (0, 0, 14, 1, 15, 17, 15),
    "b": (16, 16, 22, 25, 17, 17, 30), "c": (0, 0, 14, 16, 16, 17, 14), "d": (1, 1, 13, 19, 17, 17, 15),
    "e": (0, 0, 14, 17, 31, 16, 14), "f": (6, 9, 8, 28, 8, 8, 8), "g": (0, 15, 17, 17, 15, 1, 14),
    "h": (16, 16, 22, 25, 17, 17, 17), "i": (4, 0, 12, 4, 4, 4, 14), "j": (2, 0, 6, 2, 2, 18, 12),
    "k": (16, 16, 18, 20, 24, 20, 18), "l": (12, 4, 4, 4, 4, 4, 14), "m": (0, 0, 26, 21, 21, 17, 17),
    "n": (0, 0, 22, 25, 17, 17, 17), "o": (0, 0, 14, 17, 17, 17, 14), "p": (0, 0, 30, 17, 30, 16, 16),
    "q": (0, 0, 13, 19, 15, 1, 1), "r": (0, 0, 22, 25, 16, 16, 16), "s": (0, 0, 15, 16, 14, 1, 30),
    "t": (8, 8, 28, 8, 8, 9, 6), "u": (0, 0, 17, 17, 17, 19, 13), "v": (0, 0, 17, 17, 17, 10, 4),
    "w": (0, 0, 17, 17, 21, 21, 10), "x": (0, 0, 17, 10, 4, 10, 17), "y": (0, 0, 17, 17, 15, 1, 14),
    "z": (0, 0, 31, 2, 4, 8, 31), "{": (2, 4, 4, 8, 4, 4, 2), "|": (4, 4, 4, 4, 4, 4, 4),
    "}": (8, 4, 4, 2, 4, 4, 8), "~": (0, 0, 8, 21, 2, 0, 0),
}
ICONS = {   # OLED_CROSS 127 … OLED_MENU 136 (Z:gpc-scripting-oled-constants)
    127: (0, 17, 10, 4, 10, 17, 0),    # cross
    128: (0, 14, 17, 17, 17, 14, 0),   # circle
    129: (0, 31, 17, 17, 17, 31, 0),   # square
    130: (0, 4, 10, 10, 17, 31, 0),    # triangle
    131: (4, 14, 31, 4, 4, 4, 0),      # up
    132: (0, 4, 4, 4, 31, 14, 4),      # down
    133: (0, 4, 12, 31, 12, 4, 0),     # left
    134: (0, 4, 6, 31, 6, 4, 0),       # right
    135: (0, 31, 17, 31, 17, 31, 0),   # view (two windows)
    136: (0, 31, 0, 31, 0, 31, 0),     # menu (three bars)
}


def glyph(code: int, font: int):
    """Rows of the scaled glyph as lists of bools, or None for a blank cell."""
    if code >= 127:
        if font == 2:
            return None
        rows = ICONS.get(code)
    else:
        rows = GLYPHS.get(chr(code)) if 32 <= code < 127 else None
    if rows is None:
        return None
    s = CELLS[font][2]
    out = []
    for r in rows:
        bits = [bool(r >> (4 - c) & 1) for c in range(5) for _ in range(s)]
        out += [bits] * s
    return out


class Oled:
    def __init__(self):
        self.px = bytearray(W * H)
        self.dirty = True

    def set(self, x: int, y: int, c: int):
        if 0 <= x < W and 0 <= y < H:
            self.px[y * W + x] = 1 if c else 0

    def cls(self, c: int):
        self.px[:] = bytes([1 if c else 0]) * (W * H)
        self.dirty = True

    def pixel(self, x, y, c):
        self.set(x, y, c)
        self.dirty = True

    def fill(self, x0, y0, x1, y1, c):
        """Fill the half-open box [x0,x1)×[y0,y1), clipped to the screen (AF-22)."""
        x0, x1 = max(0, x0), min(W, x1)
        y0, y1 = max(0, y0), min(H, y1)
        if x0 >= x1 or y0 >= y1:
            return
        row = bytes([1 if c else 0]) * (x1 - x0)
        px = self.px
        for y in range(y0, y1):
            px[y * W + x0:y * W + x1] = row

    def line(self, x0, y0, x1, y1, thick, c):
        t = max(1, min(thick, 127))
        off = (t - 1) // 2
        dx, dy = abs(x1 - x0), -abs(y1 - y0)
        sx, sy = (1 if x0 < x1 else -1), (1 if y0 < y1 else -1)
        err = dx + dy
        v = 1 if c else 0
        px = self.px
        for _ in range(1024):                 # a line longer than this is clipped anyway
            if t == 1:
                if 0 <= x0 < W and 0 <= y0 < H:
                    px[y0 * W + x0] = v
            elif -t < x0 - off < W and -t < y0 - off < H:
                self.fill(x0 - off, y0 - off, x0 - off + t, y0 - off + t, c)
            if x0 == x1 and y0 == y1:
                break
            e2 = 2 * err
            if e2 >= dy:
                err += dy
                x0 += sx
            if e2 <= dx:
                err += dx
                y0 += sy
        self.dirty = True

    def rect(self, x, y, w, h, fill, c):
        if w <= 0 or h <= 0:
            return
        if fill:
            self.fill(x, y, x + w, y + h, c)
        else:
            self.fill(x, y, x + w, y + 1, c)
            self.fill(x, y + h - 1, x + w, y + h, c)
            self.fill(x, y, x + 1, y + h, c)
            self.fill(x + w - 1, y, x + w, y + h, c)
        self.dirty = True

    def circle(self, cx, cy, r, fill, c):
        r = max(0, min(r, 127))
        v = 1 if c else 0
        px = self.px
        lo_x, hi_x = max(-r, -cx), min(r, W - 1 - cx)
        outer, inner = r * r + r, r * r - r
        # per row: |xx| <= a is inside the outer ring; the outline also needs |xx| >= b
        for yy in range(max(-r, -cy), min(r, H - 1 - cy) + 1):
            rest = outer - yy * yy
            if rest < 0:
                continue
            a = isqrt(rest)
            need = inner - yy * yy
            b = 0 if fill or need <= 0 else isqrt(need - 1) + 1     # ceil(sqrt(need))
            base = (cy + yy) * W + cx
            for x0, x1 in ((max(b, lo_x), min(a, hi_x)), (max(-a, lo_x), min(-b, hi_x))):
                if x0 <= x1:
                    px[base + x0:base + x1 + 1] = bytes([v]) * (x1 - x0 + 1)
        self.dirty = True

    def text(self, x, y, font, s: bytes, c):
        if font not in CELLS:
            font = 0
        cw, ch, scale = CELLS[font]
        ox, oy = (cw - 5 * scale) // 2, (ch - 7 * scale) // 2
        if y >= H or y + ch <= 0:
            return
        first = max(0, -x // cw)
        for i in range(first, len(s)):
            bx = x + i * cw + ox
            if bx >= W:
                break
            g = glyph(s[i], font)
            if g is None:
                continue
            for ry, row in enumerate(g):
                for rx, on in enumerate(row):
                    if on:
                        self.set(bx + rx, y + oy + ry, c)
        self.dirty = True

    def image(self, x, y, w, h, bits: bytes, c, clear):
        for yy in range(max(0, -y), min(h, H - y)):
            for xx in range(max(0, -x), min(w, W - x)):
                i = yy * w + xx
                byte = bits[i >> 3] if (i >> 3) < len(bits) else 0
                if byte >> (7 - (i & 7)) & 1:
                    self.px[(y + yy) * W + x + xx] = 1 if c else 0
                elif clear:
                    self.px[(y + yy) * W + x + xx] = 0 if c else 1
        self.dirty = True

    def snapshot(self) -> bytes:
        """Packed 1-bit rows (16 bytes per row, MSB = leftmost pixel) for the GUI."""
        out = bytearray(W * H // 8)
        px = self.px
        for i in range(W * H):
            if px[i]:
                out[i >> 3] |= 0x80 >> (i & 7)
        self.dirty = False
        return bytes(out)
