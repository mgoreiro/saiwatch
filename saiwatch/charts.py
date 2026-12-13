# Copyright (C) 2026 Miguel González Oreiro <mgoreiro@gmail.com>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Gráfica PNG de la batería sin dependencias (solo zlib/struct).

Línea azul = % de batería. Franjas rojas = tramos funcionando con batería.
"""
from __future__ import annotations

import struct
import zlib
from bisect import bisect_right

# Fuente 3x5 mínima: solo lo necesario para las etiquetas de los ejes.
_FONT = {
    "0": "111101101101111", "1": "010110010010111", "2": "111001111100111",
    "3": "111001111001111", "4": "101101111001001", "5": "111100111001111",
    "6": "111100111101111", "7": "111001001001001", "8": "111101111101111",
    "9": "111101111001111", "%": "101001010100101", "h": "100100110101101",
    "d": "001001111101111", "m": "000000111111101", "-": "000000111000000",
}

BG = (255, 255, 255)
GRID = (226, 226, 226)
AXIS = (130, 130, 130)
LINE = (30, 100, 220)
BAND = (255, 224, 224)
TEXT = (70, 70, 70)


def encode_png(w: int, h: int, rgb: bytearray) -> bytes:
    stride = w * 3
    raw = b"".join(b"\x00" + bytes(rgb[y * stride:(y + 1) * stride]) for y in range(h))

    def chunk(tag: bytes, data: bytes) -> bytes:
        body = tag + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b"")
    )


class _Canvas:
    def __init__(self, w: int, h: int):
        self.w, self.h = w, h
        self.buf = bytearray(bytes(BG) * (w * h))

    def px(self, x: int, y: int, c):
        if 0 <= x < self.w and 0 <= y < self.h:
            i = (y * self.w + x) * 3
            self.buf[i:i + 3] = bytes(c)

    def rect(self, x0, y0, x1, y1, c):
        for y in range(max(0, y0), min(self.h, y1 + 1)):
            for x in range(max(0, x0), min(self.w, x1 + 1)):
                self.px(x, y, c)

    def line(self, x0, y0, x1, y1, c, thick=1):
        dx, dy = abs(x1 - x0), -abs(y1 - y0)
        sx, sy = (1 if x0 < x1 else -1), (1 if y0 < y1 else -1)
        err = dx + dy
        while True:
            for ox in range(-(thick // 2), thick - thick // 2):
                for oy in range(-(thick // 2), thick - thick // 2):
                    self.px(x0 + ox, y0 + oy, c)
            if x0 == x1 and y0 == y1:
                break
            e2 = 2 * err
            if e2 >= dy:
                err += dy
                x0 += sx
            if e2 <= dx:
                err += dx
                y0 += sy

    def text_width(self, s: str, scale: int) -> int:
        return len(s) * 4 * scale - scale

    def text(self, x: int, y: int, s: str, c=TEXT, scale: int = 2):
        for ch in s:
            glyph = _FONT.get(ch)
            if glyph:
                for i, bit in enumerate(glyph):
                    if bit == "1":
                        gx, gy = (i % 3) * scale, (i // 3) * scale
                        self.rect(x + gx, y + gy, x + gx + scale - 1, y + gy + scale - 1, c)
            x += 4 * scale


def _ago_label(seconds: float, span: float) -> str:
    if seconds < 1:
        return "0"
    if span <= 3 * 3600:
        return f"-{round(seconds / 60)}m"
    if span <= 48 * 3600:
        return f"-{round(seconds / 3600)}h"
    return f"-{round(seconds / 86400)}d"


def render(samples, t0: int, t1: int, gap: int = 300, width: int = 640, height: int = 300) -> bytes:
    """samples: [(ts, charge, on_battery)] dentro de [t0, t1]. Devuelve un PNG."""
    c = _Canvas(width, height)
    left, right, top, bottom = 48, width - 12, 12, height - 26
    span = max(1, t1 - t0)

    def xt(t):
        return left + round((t - t0) / span * (right - left))

    def yv(v):
        return bottom - round(max(0.0, min(100.0, v)) / 100 * (bottom - top))

    pts = [(ts, ch, ob) for ts, ch, ob in samples if ch is not None]
    ts_list = [p[0] for p in pts]

    # Franjas "con batería"
    for x in range(left, right + 1):
        t = t0 + (x - left) / (right - left) * span
        i = bisect_right(ts_list, t) - 1
        if i >= 0 and t - ts_list[i] <= gap and pts[i][2]:
            c.rect(x, top, x, bottom, BAND)

    # Rejilla y etiquetas Y
    for v in (0, 25, 50, 75, 100):
        y = yv(v)
        c.line(left, y, right, y, GRID if v not in (0, 100) else AXIS)
        if v in (0, 50, 100):
            lbl = f"{v}%"
            c.text(left - 6 - c.text_width(lbl, 2), y - 5, lbl)

    # Ticks y etiquetas X (tiempo atrás)
    for i in range(5):
        t = t0 + span * i / 4
        x = xt(t)
        c.line(x, bottom, x, bottom + 4, AXIS)
        lbl = _ago_label(t1 - t, span)
        lx = min(max(0, x - c.text_width(lbl, 2) // 2), width - c.text_width(lbl, 2) - 1)
        c.text(lx, bottom + 8, lbl)

    # Serie
    for a, b in zip(pts, pts[1:]):
        if b[0] - a[0] <= gap:
            c.line(xt(a[0]), yv(a[1]), xt(b[0]), yv(b[1]), LINE, thick=2)
    if len(pts) == 1 or any(b[0] - a[0] > gap for a, b in zip(pts, pts[1:])):
        for ts, ch, _ in pts:  # puntos aislados (tras huecos)
            c.rect(xt(ts) - 1, yv(ch) - 1, xt(ts) + 1, yv(ch) + 1, LINE)

    return encode_png(width, height, c.buf)
