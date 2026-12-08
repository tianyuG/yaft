"""The right-hand panel: clock box, alerts, airport, METAR, NOTAM."""

from __future__ import annotations

from PIL import Image, ImageDraw

from ..config import Theme
from ..timefmt import clock_text
from . import fonts
from .icons import draw_icon
from .model import PanelData
from .palette import rgb

W, H = 320, 480
CLOCK_H = 96
PAD = 8

_CAT_COLOURS = {"VFR": ("green", "black"), "MVFR": ("blue", "white"), "IFR": ("red", "white"),
                "LIFR": ("yellow", "black")}


def _temp(f: float | None, unit: str) -> str:
    if f is None:
        return "--"
    return f"{round(f if unit == 'F' else (f - 32) * 5 / 9)}°"


def _wind(p: PanelData) -> str:
    w = p.weather
    if w is None or w.wind_kt is None:
        return ""
    factor = {"kt": 1.0, "mph": 1.150779, "kmh": 1.852}[p.units_wind]
    unit = {"kt": "kt", "mph": "mph", "kmh": "km/h"}[p.units_wind]
    spd = round(w.wind_kt * factor)
    if spd == 0:
        return "calm"
    d = f"{round(w.wind_dir_deg) % 360:03d}°" if w.wind_dir_deg is not None else "VRB"
    g = f"G{round(w.gust_kt * factor)}" if w.gust_kt and w.gust_kt > w.wind_kt + 3 else ""
    return f"{d} {spd}{g}{unit}"


def _clock_box(d: ImageDraw.ImageDraw, p: PanelData, theme: Theme):
    if p.alert_level == "severe":
        bg, fg = theme.clock_bg_severe, theme.clock_fg_severe
    elif p.alert_level == "moderate":
        bg, fg = theme.clock_bg_moderate, theme.clock_fg_moderate
    else:
        bg, fg = theme.clock_bg, theme.clock_fg
    bg, fg = rgb(bg), rgb(fg)
    d.rectangle((0, 0, W, CLOCK_H), fill=bg)

    big = fonts.font("clock", 70)
    if p.clock is None:
        text, ampm = "--:--", ""
    else:
        text, ampm = clock_text(p.clock, p.clock_24h)
    tw = fonts.tabular_width(text, big)
    side = fonts.font("sans_bold", 17)
    side_w = max(side.getlength(p.zulu), side.getlength("PM"))
    x0 = (W - tw - side_w - 10) / 2
    # vertically: put cap height of digits in the top ~62 px
    bbox = big.getbbox("0")
    digit_top = bbox[1]
    digit_h = bbox[3] - bbox[1]
    y0 = 6 - digit_top + (56 - digit_h) / 2
    fonts.draw_tabular(d, (x0, y0), text, big, fg)
    sx = x0 + tw + 10
    d.text((sx, 10), p.zulu, font=side, fill=fg)
    if ampm:
        d.text((sx, 36), ampm, font=side, fill=fg)

    # weather row
    row_y = 66
    f = fonts.font("sans", 17)
    w = p.weather
    x = PAD
    if w:
        draw_icon(d, w.icon, x, row_y - 1, 26, fg, bg, w.is_day)
        x += 32
        hl = f"H {_temp(w.high_f, p.units_temp)}  L {_temp(w.low_f, p.units_temp)}"
        d.text((x, row_y + 3), hl, font=f, fill=fg)
        wind = _wind(p)
        if wind:
            d.text((W - PAD - f.getlength(wind), row_y + 3), wind, font=f, fill=fg)
    else:
        d.text((x, row_y + 3), "weather unavailable", font=f, fill=fg)


def _alert_block(d: ImageDraw.ImageDraw, p: PanelData, theme: Theme, y: int) -> int:
    a = p.alerts[0]
    bg, fg = rgb(theme.alert_bg), rgb(theme.alert_fg)
    title_f = fonts.font("sans_bold", 16)
    body_f = fonts.font("sans", 13)
    title = fonts.wrap(a.event.upper(), title_f, W - 2 * PAD)[:2]
    body: list[str] = []
    for ln in a.lines:
        body += fonts.wrap(ln, body_f, W - 2 * PAD)
    extra = []
    if a.ends:
        extra.append(f"until {a.ends.astimezone():%a %H:%M}")
    if len(p.alerts) > 1:
        extra.append(f"+{len(p.alerts) - 1} more")
    if extra:
        body.append(" · ".join(extra))
    body = body[:3]
    h = 6 + len(title) * fonts.line_height(title_f) + len(body) * fonts.line_height(body_f) + 6
    d.rectangle((0, y, W, y + h), fill=bg)
    yy = y + 5
    for ln in title:
        d.text((PAD, yy), ln, font=title_f, fill=fg)
        yy += fonts.line_height(title_f)
    for ln in body:
        d.text((PAD, yy), ln, font=body_f, fill=fg)
        yy += fonts.line_height(body_f)
    return y + h


def _heading(d, theme: Theme, y: int, text: str, right: str = "") -> int:
    f = fonts.font("sans_bold", 13)
    d.text((PAD, y), text, font=f, fill=rgb(theme.heading_fg))
    if right:
        d.text((W - PAD - f.getlength(right), y), right, font=f, fill=rgb(theme.heading_fg))
    return y + fonts.line_height(f) + 2


def render_panel(p: PanelData, theme: Theme) -> Image.Image:
    img = Image.new("RGB", (W, H), rgb(theme.panel_bg))
    d = ImageDraw.Draw(img)
    fg = rgb(theme.panel_fg)
    _clock_box(d, p, theme)
    y = CLOCK_H
    if p.alerts:
        y = _alert_block(d, p, theme, y)
    y += 8

    # ---- airport
    code_f = fonts.font("sans_bold", 20)
    name_f = fonts.font("sans", 15)
    if p.airport:
        code = p.airport.code_pair
        d.text((PAD, y), code, font=code_f, fill=fg)
        x = PAD + code_f.getlength(code) + 8
        name_lines = fonts.wrap(p.airport.short_name, name_f, W - PAD - x)
        if len(name_lines) > 1:  # put the name under the code instead
            name_lines = fonts.wrap(p.airport.short_name, name_f, W - 2 * PAD)[:2]
            y += fonts.line_height(code_f)
            for ln in name_lines:
                d.text((PAD, y), ln, font=name_f, fill=fg)
                y += fonts.line_height(name_f)
        else:
            d.text((x, y + 4), name_lines[0], font=name_f, fill=fg)
            y += fonts.line_height(code_f)
    elif p.place_label:
        d.text((PAD, y), fonts.ellipsize(p.place_label, code_f, W - 2 * PAD), font=code_f, fill=fg)
        y += fonts.line_height(code_f)
    y += 4
    d.line((PAD, y, W - PAD, y), fill=fg, width=1)
    y += 6

    # ---- METAR
    if p.airport:
        m = p.metar
        y = _heading(d, theme, y, "METAR")
        if m and m.flight_category in _CAT_COLOURS:
            cf = fonts.font("sans_bold", 12)
            bgc, fgc = _CAT_COLOURS[m.flight_category]
            cw = cf.getlength(m.flight_category) + 10
            top = y - fonts.line_height(fonts.font("sans_bold", 13)) - 2
            d.rectangle((W - PAD - cw, top, W - PAD, top + 16), fill=rgb(bgc))
            d.text((W - PAD - cw + 5, top + 1), m.flight_category, font=cf, fill=rgb(fgc))
        if m is None:
            d.text((PAD, y), "no METAR available", font=name_f, fill=fg)
            y += fonts.line_height(name_f)
        elif p.metar_style == "decoded" and m.decoded:
            f = fonts.font("sans", 14)
            for ln in m.decoded[:6]:
                d.text((PAD, y), fonts.ellipsize(ln, f, W - 2 * PAD), font=f, fill=fg)
                y += fonts.line_height(f)
        else:
            f = fonts.font("mono", 13)
            for ln in fonts.wrap(m.raw, f, W - 2 * PAD)[:6]:
                d.text((PAD, y), ln, font=f, fill=fg)
                y += fonts.line_height(f)
        y += 4
        d.line((PAD, y, W - PAD, y), fill=fg, width=1)
        y += 6

    # ---- NOTAM
    if p.airport and p.notams_enabled:
        y = _heading(d, theme, y, "NOTAM", p.notam.number if p.notam else "")
        footer_f = fonts.font("sans_bold", 12)
        footer_h = fonts.line_height(footer_f) + 4
        bottom = H - PAD - footer_h
        if p.notam_error:
            d.text((PAD, y), "NOTAMs unavailable", font=name_f, fill=fg)
        elif not p.notam:
            d.text((PAD, y), "No active NOTAMs", font=name_f, fill=fg)
        else:
            _notam_text(d, p, fg, y, bottom)
            pager = f"{p.notam_index + 1} of {p.notam_count}"
            d.text((W - PAD - footer_f.getlength(pager), H - PAD - footer_h + 4), pager, font=footer_f,
                   fill=rgb(theme.heading_fg))
            n = p.notam
            if n.end:
                until = f"until {n.end:%d %b %H:%MZ}"
                d.text((PAD, H - PAD - footer_h + 4), until, font=fonts.font("sans", 12), fill=fg)
    return img


def _notam_text(d, p: PanelData, fg, top: int, bottom: int):
    width = W - 2 * PAD
    size = 13
    min_size = 10 if p.notam_overflow == "shrink" else size
    while True:
        f = fonts.font("mono", size)
        lh = fonts.line_height(f)
        lines = fonts.wrap(p.notam.text, f, width)
        fit = max(1, (bottom - top) // lh)
        if len(lines) <= fit or size <= min_size:
            break
        size -= 1
    if len(lines) > fit:
        lines = lines[:fit]
        lines[-1] = fonts.ellipsize(lines[-1] + " …", f, width) if not lines[-1].endswith("…") else lines[-1]
    for i, ln in enumerate(lines):
        d.text((PAD, top + i * lh), ln, font=f, fill=fg)
