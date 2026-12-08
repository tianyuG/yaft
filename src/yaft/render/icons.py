"""Small weather icons drawn with shapes (crisp at any size, no image files)."""

from __future__ import annotations

import math

from PIL import ImageDraw


def _sun(d: ImageDraw.ImageDraw, cx, cy, r, fg, w):
    d.ellipse((cx - r, cy - r, cx + r, cy + r), outline=fg, width=w)
    for i in range(8):
        a = math.radians(i * 45)
        d.line((cx + math.cos(a) * r * 1.45, cy + math.sin(a) * r * 1.45,
                cx + math.cos(a) * r * 1.9, cy + math.sin(a) * r * 1.9), fill=fg, width=w)


def _moon(d, cx, cy, r, fg, bg, w):
    d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=fg)
    o = r * 0.55
    d.ellipse((cx - r + o, cy - r - o * 0.4, cx + r + o, cy + r - o * 0.4), fill=bg)


def _cloud(d, x, y, s, fg, bg, w):
    """Cloud filling the box (x, y, s wide, s*0.6 tall)."""
    h = s * 0.6
    parts = [
        (x + s * 0.05, y + h * 0.45, x + s * 0.45, y + h * 0.98),
        (x + s * 0.25, y + h * 0.05, x + s * 0.70, y + h * 0.85),
        (x + s * 0.55, y + h * 0.35, x + s * 0.95, y + h * 0.98),
    ]
    for p in parts:  # outline pass
        d.ellipse((p[0] - w, p[1] - w, p[2] + w, p[3] + w), fill=fg)
    for p in parts:  # fill pass leaves only the outer outline
        d.ellipse(p, fill=bg)
    d.rectangle((x + s * 0.25, y + h * 0.7, x + s * 0.75, y + h * 0.98), fill=bg)
    d.line((x + s * 0.22, y + h * 0.98 + w / 2, x + s * 0.78, y + h * 0.98 + w / 2), fill=fg, width=w)


def draw_icon(d: ImageDraw.ImageDraw, kind: str, x: float, y: float, size: float, fg, bg, is_day: bool = True):
    w = max(2, round(size / 14))
    s = size
    if kind == "clear":
        if is_day:
            _sun(d, x + s / 2, y + s / 2, s * 0.24, fg, w)
        else:
            _moon(d, x + s / 2, y + s / 2, s * 0.32, fg, bg, w)
        return
    if kind == "partly":
        if is_day:
            _sun(d, x + s * 0.62, y + s * 0.34, s * 0.16, fg, w)
        else:
            _moon(d, x + s * 0.62, y + s * 0.32, s * 0.2, fg, bg, w)
        _cloud(d, x, y + s * 0.38, s * 0.8, fg, bg, w)
        return
    if kind == "fog":
        for i in range(4):
            yy = y + s * (0.25 + i * 0.17)
            d.line((x + s * (0.1 + 0.08 * (i % 2)), yy, x + s * (0.9 - 0.08 * (i % 2)), yy), fill=fg, width=w)
        return
    if kind == "wind":
        for i, (a, b) in enumerate(((0.1, 0.75), (0.1, 0.9), (0.1, 0.6))):
            yy = y + s * (0.3 + i * 0.2)
            d.line((x + s * a, yy, x + s * b, yy), fill=fg, width=w)
        return
    # cloud-based icons
    _cloud(d, x + s * 0.05, y + s * 0.08, s * 0.9, fg, bg, w)
    base = y + s * 0.68
    if kind == "rain":
        for i in range(3):
            xx = x + s * (0.3 + i * 0.2)
            d.line((xx, base, xx - s * 0.08, base + s * 0.25), fill=fg, width=w)
    elif kind == "snow":
        for i in range(3):
            xx, yy = x + s * (0.3 + i * 0.2), base + s * 0.14
            r = s * 0.055
            d.ellipse((xx - r, yy - r, xx + r, yy + r), fill=fg)
    elif kind == "thunder":
        cx = x + s * 0.5
        pts = [(cx + s * 0.06, base - s * 0.05), (cx - s * 0.1, base + s * 0.15), (cx + s * 0.02, base + s * 0.15),
               (cx - s * 0.08, base + s * 0.32), (cx + s * 0.14, base + s * 0.08), (cx + s * 0.02, base + s * 0.08)]
        d.polygon(pts, fill=fg)
