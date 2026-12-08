"""The left-hand ATC-style map."""

from __future__ import annotations

import math

from PIL import Image, ImageDraw

from .. import geo
from ..config import Theme
from ..providers.aircraft import Aircraft
from . import fonts
from .model import MapData
from .palette import rgb

SIZE = 480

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
    """A datablock: lines of segments, measured before placement."""

    def __init__(self, ac: Aircraft, full: bool, theme: Theme):
        self.ac, self.full = ac, full
        fs = theme.datablock_font_size
        self.font = fonts.font("mono_bold" if full else "mono", fs)
        self.chip_font = fonts.font("mono_bold", max(8, fs - 2))
        self.lh = fonts.line_height(self.font)
        self.pad = 2
        emergency = ac.is_emergency
        if emergency:
            self.bg, self.fg = rgb(theme.emergency_bg), rgb(theme.emergency_fg)
            self.chip_bg, self.chip_fg = rgb(theme.emergency_fg), rgb(theme.emergency_bg)
        else:
            self.bg = rgb(theme.map_bg)
            self.fg = rgb(theme.target_fg if full else theme.target_reduced_fg)
            self.chip_bg, self.chip_fg = rgb(theme.chip_bg), rgb(theme.chip_fg)
        self.emergency = emergency
        chips = []
        if full and ac.type:
            chips.append(ac.type)
        if emergency:
            chips.append("EM")
        self.chips = chips
        self.lines: list[str] = [ac.label]
        if full:
            if ac.route:
                self.lines.append(ac.route)
            gs = f"{round(ac.ground_speed_kt):03d}" if ac.ground_speed_kt is not None else "---"
            hdg = f"{round(ac.track_deg) % 360:03d}" if ac.track_deg is not None else "---"
            self.lines.append(f"{ac.flight_level}  {gs} {hdg}")
        widths = [self.font.getlength(self.lines[0]) + sum(self.chip_font.getlength(c) + 8 for c in chips)]
        widths += [self.font.getlength(s) for s in self.lines[1:]]
        self.w = max(widths) + 2 * self.pad
        self.h = self.lh * len(self.lines) + 2 * self.pad

    def draw(self, d: ImageDraw.ImageDraw, x: float, y: float):
        if self.emergency or self.full:
            d.rectangle((x, y, x + self.w, y + self.h), fill=self.bg)
        cx, cy = x + self.pad, y + self.pad
        d.text((cx, cy), self.lines[0], font=self.font, fill=self.fg)
        cx += self.font.getlength(self.lines[0]) + 4
        for chip in self.chips:
            cw = self.chip_font.getlength(chip) + 4
            top = cy + 1
            d.rectangle((cx, top, cx + cw, top + self.lh - 2), fill=self.chip_bg)
            d.text((cx + 2, top + (self.lh - 2 - fonts.line_height(self.chip_font)) / 2), chip,
                   font=self.chip_font, fill=self.chip_fg)
            cx += cw + 4
        for i, line in enumerate(self.lines[1:], start=1):
            d.text((x + self.pad, cy + i * self.lh), line, font=self.font, fill=self.fg)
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


def render_map(data: MapData, theme: Theme) -> Image.Image:
    img = Image.new("RGB", (SIZE, SIZE), rgb(theme.map_bg))
    d = ImageDraw.Draw(img)
    proj = geo.Projection(data.center[0], data.center[1], data.radius_nm, SIZE, up_deg=data.up_deg)
    small = fonts.font("sans", 11)
    ring_c = rgb(theme.map_rings)

    def px(line):
        return [proj.nm_to_px(x, y) for x, y in line]

    # ---- basemap
    if data.layer:
        L = data.layer
        for ln in L.water_areas:
            d.line(px(ln), fill=rgb(theme.map_water), width=1)
        for ln in L.water_lines:
            d.line(px(ln), fill=rgb(theme.map_water), width=1)
        for ln in L.roads:
            d.line(px(ln), fill=rgb(theme.map_roads), width=1)
        rw = max(2, min(5, round(proj.px_per_nm * 0.05)))
        for ln in L.runways:
            d.line(px(ln), fill=rgb(theme.map_runways), width=rw)

    # ---- range rings (in the configured unit)
    radius_u = geo.from_nm(data.radius_nm, data.radius_unit)
    step = _ring_step(radius_u)
    k = 1
    while step * k <= radius_u * 1.42:
        r = geo.to_nm(step * k, data.radius_unit) * proj.px_per_nm
        c = SIZE / 2
        d.ellipse((c - r, c - r, c + r, c + r), outline=ring_c, width=1)
        label = f"{step * k:g}"
        a = math.radians(-50)
        lx, ly = c + r * math.cos(a) + 2, c + r * math.sin(a) - 12
        if 0 < lx < SIZE - 20 and 14 < ly < SIZE - 14:
            d.text((lx, ly), label, font=small, fill=ring_c)
        k += 1

    # ---- compass ticks
    if theme.compass_ticks:
        c = SIZE / 2
        r_out = SIZE / 2 - 1
        for deg in range(0, 360, 10):
            a = math.radians(proj.screen_angle(deg) - 90)
            ln = 10 if deg % 30 == 0 else 5
            d.line((c + math.cos(a) * r_out, c + math.sin(a) * r_out,
                    c + math.cos(a) * (r_out - ln), c + math.sin(a) * (r_out - ln)), fill=ring_c, width=1)
        for deg, name in ((0, "N"), (90, "E"), (180, "S"), (270, "W")):
            a = math.radians(proj.screen_angle(deg) - 90)
            rr = r_out - 20
            f = fonts.font("sans_bold", 13)
            w = f.getlength(name)
            d.text((c + math.cos(a) * rr - w / 2, c + math.sin(a) * rr - 8), name, font=f, fill=ring_c)

    # ---- centre marker
    c = SIZE / 2
    if data.is_home:
        s = 6
        d.polygon([(c - s, c), (c, c - s - 2), (c + s, c)], outline=ring_c)
        d.rectangle((c - s + 2, c, c + s - 2, c + s), outline=ring_c)
    elif not (data.layer and data.layer.runways):
        d.ellipse((c - 5, c - 5, c + 5, c + 5), outline=rgb(theme.map_runways), width=2)

    if data.epicenter:
        ex, ey = proj.project(*data.epicenter)
        for rr in (4, 9, 14):
            d.ellipse((ex - rr, ey - rr, ex + rr, ey + rr), outline=rgb(theme.emergency_bg), width=2)

    # ---- aircraft
    placed: list[tuple[float, float, float, float]] = []
    reserved = [(0, SIZE - 34, 150, SIZE), (0, 0, 140, 18), (SIZE - 120, 0, SIZE, 18)]
    targets = []
    for ac in data.aircraft:
        x, y = proj.project(ac.lat, ac.lon)
        if not (2 <= x <= SIZE - 2 and 2 <= y <= SIZE - 2):
            continue
        targets.append((ac, x, y))

    for ac, x, y in targets:
        full = ac.hex in data.full
        col = rgb(theme.emergency_bg if ac.is_emergency else theme.target_fg if full else theme.target_reduced_fg)
        if ac.track_deg is not None and ac.ground_speed_kt and not ac.on_ground:
            a = math.radians(proj.screen_angle(ac.track_deg) - 90)
            ln = max(6, min(40, ac.ground_speed_kt / 60 * proj.px_per_nm))
            d.line((x, y, x + math.cos(a) * ln, y + math.sin(a) * ln), fill=col, width=1)
        if full or ac.is_emergency:
            s = 3
            d.rectangle((x - s, y - s, x + s, y + s), fill=col)
        else:
            s = 3
            d.line((x - s, y, x + s, y), fill=col, width=1)
            d.line((x, y - s, x, y + s), fill=col, width=1)
        placed.append((x - 4, y - 4, x + 4, y + 4))

    order = sorted(targets, key=lambda t: (not t[0].is_emergency, t[0].hex not in data.full, t[0].distance_nm))
    for ac, x, y in order:
        block = _Block(ac, ac.hex in data.full, theme)
        best = None
        for dist in (6, 18, 34):
            for dx, dy in _DIRS:
                bx = x + dx * dist + (0 if dx > 0 else -block.w if dx < 0 else -block.w / 2)
                by = y + dy * dist + (0 if dy > 0 else -block.h if dy < 0 else -block.h / 2)
                rect = (bx, by, bx + block.w, by + block.h)
                if rect[0] < 1 or rect[1] < 1 or rect[2] > SIZE - 1 or rect[3] > SIZE - 1:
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
        if dist > 6:
            # leader line from the target to the nearest point of the block
            nx = min(max(x, rect[0]), rect[2])
            ny = min(max(y, rect[1]), rect[3])
            d.line((x, y, nx, ny), fill=block.fg if not block.emergency else block.bg, width=1)
        block.draw(d, rect[0], rect[1])
        placed.append(rect)

    # ---- overlays
    bold = fonts.font("sans_bold", 20)
    label = data.corner_label
    w = bold.getlength(label)
    d.rectangle((0, SIZE - 32, w + 16, SIZE), fill=rgb(theme.map_bg), outline=ring_c)
    d.text((8, SIZE - 29), label, font=bold, fill=rgb(theme.target_fg))

    tiny = fonts.font("sans", 11)
    d.text((4, 3), f"as of {data.as_of:%H:%M}Z" + ("  (old data)" if data.stale else ""), font=tiny,
           fill=rgb(theme.emergency_bg) if data.stale else ring_c)
    rtxt = f"R {radius_u:g} {data.radius_unit.upper()}  ·  {len(data.aircraft)} ac"
    d.text((SIZE - 4 - tiny.getlength(rtxt), 3), rtxt, font=tiny, fill=ring_c)
    credit = "© OpenStreetMap · adsb.lol"
    d.text((SIZE - 4 - tiny.getlength(credit), SIZE - 15), credit, font=tiny, fill=ring_c)
    return img
