"""The ATC-style map (any square size)."""

from __future__ import annotations

import math

from PIL import Image, ImageDraw

from .. import geo
from ..providers.aircraft import Aircraft
from . import fonts
from .model import MapData
from .style import Style

# candidate label offsets: (dx, dy) direction from the target, tried in order
_DIRS = [(1, -1), (1, 0), (1, 1), (-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1)]


def _ring_step(radius: float) -> float:
    for step in (1, 2, 2.5, 5, 10, 15, 20, 25, 50, 100, 200):
        if radius / step <= 4:
            return step
    return radius / 4


def _overlap(a, b) -> float:
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    return w * h if w > 0 and h > 0 else 0.0


class _Block:
    """A datablock: measured before placement, drawn after."""

    def __init__(self, ac: Aircraft, full: bool, st: Style):
        c = st.c
        self.ac, self.full, self.st = ac, full, st
        fs = st.s(st.datablock_font_size)
        self.font = fonts.font("mono_bold" if full else "mono", fs)
        self.chip_font = fonts.font("mono_bold", max(8, fs - st.s(2)))
        self.lh = fonts.line_height(self.font)
        self.pad = st.s(2)
        self.emergency = ac.is_emergency
        if self.emergency:
            self.bg, self.fg = c.emergency_bg, c.emergency_fg
            self.chip_bg, self.chip_fg = c.emergency_fg, c.emergency_bg
        else:
            self.bg = c.map_bg
            self.fg = c.target_fg if full else c.target_reduced_fg
            self.chip_bg, self.chip_fg = c.chip_bg, c.chip_fg
        self.chips = ([ac.type] if full and ac.type else []) + (["EM"] if self.emergency else [])
        self.lines: list[str] = [ac.label]
        if full:
            if ac.route:
                self.lines.append(ac.route)
            gs = f"{round(ac.ground_speed_kt):03d}" if ac.ground_speed_kt is not None else "---"
            hdg = f"{round(ac.track_deg) % 360:03d}" if ac.track_deg is not None else "---"
            self.lines.append(f"{ac.flight_level}  {gs} {hdg}")
        self.gap = st.s(4)
        widths = [self.font.getlength(self.lines[0])
                  + sum(self.chip_font.getlength(ch) + 2 * self.gap for ch in self.chips)]
        widths += [self.font.getlength(s) for s in self.lines[1:]]
        self.w = max(widths) + 2 * self.pad
        self.h = self.lh * len(self.lines) + 2 * self.pad

    def draw(self, d: ImageDraw.ImageDraw, x: float, y: float):
        if self.emergency or self.full:
            d.rectangle((x, y, x + self.w, y + self.h), fill=self.bg)
            if self.emergency and self.st.pal.greyscale:
                # no colour to stand out with: add a heavy outline
                d.rectangle((x - 2, y - 2, x + self.w + 2, y + self.h + 2), outline=self.fg,
                            width=max(2, self.st.s(2)))
        cx, cy = x + self.pad, y + self.pad
        fonts.text(d, (cx, cy), self.lines[0], font=self.font, fill=self.fg)
        cx += self.font.getlength(self.lines[0]) + self.gap
        for chip in self.chips:
            cw = self.chip_font.getlength(chip) + self.gap
            top = cy + 1
            d.rectangle((cx, top, cx + cw, top + self.lh - 2), fill=self.chip_bg)
            fonts.text(d, (cx + self.gap / 2, top + (self.lh - 2 - fonts.line_height(self.chip_font)) / 2), chip,
                   font=self.chip_font, fill=self.chip_fg)
            cx += cw + self.gap
        for i, line in enumerate(self.lines[1:], start=1):
            fonts.text(d, (x + self.pad, cy + i * self.lh), line, font=self.font, fill=self.fg)
        # climb/descent arrow after the flight level on the last line
        ac = self.ac
        if self.full and ac.vertical_rate_fpm is not None and abs(ac.vertical_rate_fpm) >= 300 and not ac.on_ground:
            fl_w = self.font.getlength(ac.flight_level)
            ax = x + self.pad + fl_w + self.font.getlength(" ") * 0.5 + 1
            ay = cy + (len(self.lines) - 1) * self.lh + self.lh * 0.5
            s = self.lh * 0.28
            if ac.vertical_rate_fpm > 0:
                d.polygon([(ax, ay + s), (ax + 2 * s, ay + s), (ax + s, ay - s)], fill=self.fg)
            else:
                d.polygon([(ax, ay - s), (ax + 2 * s, ay - s), (ax + s, ay + s)], fill=self.fg)


def render_map(data: MapData, st: Style, size: int) -> Image.Image:
    c = st.c
    img = Image.new("RGB", (size, size), c.map_bg)
    d = ImageDraw.Draw(img)
    proj = geo.Projection(data.center[0], data.center[1], data.radius_nm, size, up_deg=data.up_deg)
    small = fonts.font("sans", st.s(11))
    line_w = st.s(1)
    mid = size / 2

    def px(line):
        return [proj.nm_to_px(x, y) for x, y in line]

    def dashed(pts, fill, width, on, off):
        """Polyline with a dash pattern (in pixels) carried across vertices."""
        pos, cycle = 0.0, on + off
        for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
            seg = math.hypot(x2 - x1, y2 - y1)
            t = 0.0
            while t < seg:
                phase = pos % cycle
                step = min(seg - t, (on - phase) if phase < on else (cycle - phase))
                if phase < on and step > 0:
                    a, b = t / seg, (t + step) / seg
                    d.line((x1 + (x2 - x1) * a, y1 + (y2 - y1) * a, x1 + (x2 - x1) * b, y1 + (y2 - y1) * b),
                           fill=fill, width=width)
                t += max(step, 1e-6)
                pos += max(step, 1e-6)

    # ---- basemap
    if data.layer:
        L = data.layer
        two_tone = st.pal.two_tone
        for ln in L.water_areas + L.water_lines:
            if two_tone:
                dashed(px(ln), c.map_water, line_w, st.s(1), st.s(3))  # dotted
            else:
                d.line(px(ln), fill=c.map_water, width=line_w)
        for ln in L.roads:
            if two_tone:
                dashed(px(ln), c.map_roads, line_w, st.s(6), st.s(4))  # dashed
            else:
                d.line(px(ln), fill=c.map_roads, width=line_w)
        rw = max(st.s(2), min(st.s(5), round(proj.px_per_nm * 0.05)))
        for ln in L.runways:
            d.line(px(ln), fill=c.map_runways, width=rw)

    # ---- range rings (in the configured unit)
    radius_u = geo.from_nm(data.radius_nm, data.radius_unit)
    step = _ring_step(radius_u)
    k = 1
    while step * k <= radius_u * 1.42:
        r = geo.to_nm(step * k, data.radius_unit) * proj.px_per_nm
        d.ellipse((mid - r, mid - r, mid + r, mid + r), outline=c.map_rings, width=line_w)
        a = math.radians(-50)
        lx, ly = mid + r * math.cos(a) + st.s(2), mid + r * math.sin(a) - st.s(12)
        if 0 < lx < size - st.s(20) and st.s(14) < ly < size - st.s(14):
            fonts.text(d, (lx, ly), f"{step * k:g}", font=small, fill=c.map_rings)
        k += 1

    # ---- compass ticks
    if st.compass_ticks:
        r_out = mid - 1
        for deg in range(0, 360, 10):
            a = math.radians(proj.screen_angle(deg) - 90)
            ln = st.s(10) if deg % 30 == 0 else st.s(5)
            d.line((mid + math.cos(a) * r_out, mid + math.sin(a) * r_out,
                    mid + math.cos(a) * (r_out - ln), mid + math.sin(a) * (r_out - ln)), fill=c.map_rings, width=line_w)
        f = fonts.font("sans_bold", st.s(13))
        for deg, name in ((0, "N"), (90, "E"), (180, "S"), (270, "W")):
            a = math.radians(proj.screen_angle(deg) - 90)
            rr = r_out - st.s(20)
            fonts.text(d, (mid + math.cos(a) * rr - f.getlength(name) / 2, mid + math.sin(a) * rr - st.s(8)), name,
                   font=f, fill=c.map_rings)

    # ---- centre marker
    if data.is_home:
        s = st.s(6)
        d.polygon([(mid - s, mid), (mid, mid - s - st.s(2)), (mid + s, mid)], outline=c.map_rings)
        d.rectangle((mid - s + st.s(2), mid, mid + s - st.s(2), mid + s), outline=c.map_rings)
    elif not (data.layer and data.layer.runways):
        r = st.s(5)
        d.ellipse((mid - r, mid - r, mid + r, mid + r), outline=c.map_runways, width=st.s(2))

    if data.epicenter:
        ex, ey = proj.project(*data.epicenter)
        for rr in (4, 9, 14):
            rr = st.s(rr)
            d.ellipse((ex - rr, ey - rr, ex + rr, ey + rr), outline=c.emergency_bg, width=st.s(2))

    # ---- aircraft symbols and heading vectors
    placed: list[tuple[float, float, float, float]] = []
    reserved = [(0, size - st.s(34), st.s(150), size), (0, 0, st.s(140), st.s(18)), (size - st.s(120), 0, size, st.s(18))]
    targets = []
    for ac in data.aircraft:
        x, y = proj.project(ac.lat, ac.lon)
        if 2 <= x <= size - 2 and 2 <= y <= size - 2:
            targets.append((ac, x, y))

    sym = st.s(3)
    for ac, x, y in targets:
        full = ac.hex in data.full
        col = c.emergency_bg if ac.is_emergency else c.target_fg if full else c.target_reduced_fg
        if ac.is_emergency and st.pal.greyscale:
            col = c.target_fg
        if ac.track_deg is not None and ac.ground_speed_kt and not ac.on_ground:
            a = math.radians(proj.screen_angle(ac.track_deg) - 90)
            ln = max(st.s(6), min(st.s(40), ac.ground_speed_kt / 60 * proj.px_per_nm))
            d.line((x, y, x + math.cos(a) * ln, y + math.sin(a) * ln), fill=col, width=line_w)
        if full or ac.is_emergency:
            d.rectangle((x - sym, y - sym, x + sym, y + sym), fill=col)
        else:
            d.line((x - sym, y, x + sym, y), fill=col, width=line_w)
            d.line((x, y - sym, x, y + sym), fill=col, width=line_w)
        placed.append((x - sym - 1, y - sym - 1, x + sym + 1, y + sym + 1))

    # ---- datablocks: emergencies first, then full, then reduced; nearest first
    order = sorted(targets, key=lambda t: (not t[0].is_emergency, t[0].hex not in data.full, t[0].distance_nm))
    for ac, x, y in order:
        block = _Block(ac, ac.hex in data.full, st)
        best = None
        for dist in (st.s(6), st.s(18), st.s(34)):
            for dx, dy in _DIRS:
                bx = x + dx * dist + (0 if dx > 0 else -block.w if dx < 0 else -block.w / 2)
                by = y + dy * dist + (0 if dy > 0 else -block.h if dy < 0 else -block.h / 2)
                rect = (bx, by, bx + block.w, by + block.h)
                if rect[0] < 1 or rect[1] < 1 or rect[2] > size - 1 or rect[3] > size - 1:
                    continue
                cost = sum(_overlap(rect, p) for p in placed) + 0.5 * sum(_overlap(rect, r) for r in reserved)
                cost += dist * 0.5
                if best is None or cost < best[0]:
                    best = (cost, rect, dist)
            if best and best[0] <= dist * 0.5:
                break
        if best is None:
            continue
        _, rect, dist = best
        if dist > st.s(6):
            nx = min(max(x, rect[0]), rect[2])
            ny = min(max(y, rect[1]), rect[3])
            d.line((x, y, nx, ny), fill=block.fg if not block.emergency else block.bg, width=line_w)
        block.draw(d, rect[0], rect[1])
        placed.append(rect)

    # ---- overlays
    bold = fonts.font("sans_bold", st.s(20))
    label = data.corner_label
    box_h = st.s(32)
    d.rectangle((0, size - box_h, bold.getlength(label) + st.s(16), size), fill=c.map_bg, outline=c.map_rings,
                width=line_w)
    fonts.text(d, (st.s(8), size - box_h + st.s(3)), label, font=bold, fill=c.target_fg)

    tiny = fonts.font("sans", st.s(11))
    stale_col = c.emergency_bg if not st.pal.greyscale else c.target_fg
    fonts.text(d, (st.s(4), st.s(3)), f"as of {data.as_of:%H:%M}Z" + ("  (old data)" if data.stale else "")
           + (f"  ·  {data.note}" if data.note else ""), font=tiny,
           fill=stale_col if data.stale else c.map_rings)
    rtxt = f"R {radius_u:g} {data.radius_unit.upper()}  ·  {len(data.aircraft)} ac"
    fonts.text(d, (size - st.s(4) - tiny.getlength(rtxt), st.s(3)), rtxt, font=tiny, fill=c.map_rings)
    credit = "© OpenStreetMap · adsb.lol"
    fonts.text(d, (size - st.s(4) - tiny.getlength(credit), size - st.s(15)), credit, font=tiny, fill=c.map_rings)
    return img
