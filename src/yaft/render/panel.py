"""The info panel: clock box, alerts, airport, METAR, NOTAM.

Two layouts, chosen from the panel's shape:
  stack   - a tall panel (beside the map in landscape): sections top to bottom
  columns - a wide, short panel (under the map in portrait): clock | airport + METAR | NOTAM
Sizes are design pixels for an 800×480 screen, scaled by `Style.k`.
"""

from __future__ import annotations

from PIL import Image, ImageDraw

from ..timefmt import clock_text, date_text
from . import fonts
from .icons import draw_icon
from ..providers.airports import surface_text
from .model import PanelData
from .style import Style

BASE_W = 320  # design width of the stacked panel
CLOCK_H = 96
DATE_H = 24  # added to the clock box when the date line is shown
PAD = 8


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


# --------------------------------------------------------------------------- sections
# Each draws inside x..x+w starting at y and returns the y below what it drew.


def clock_box(d: ImageDraw.ImageDraw, p: PanelData, st: Style, x: int, y: int, w: int) -> int:
    c, s = st.c, st.s
    if p.alert_level == "severe":
        bg, fg = c.clock_bg_severe, c.clock_fg_severe
    elif p.alert_level == "moderate":
        bg, fg = c.clock_bg_moderate, c.clock_fg_moderate
    else:
        bg, fg = c.clock_bg, c.clock_fg
    date_h = s(DATE_H) if p.date_format else 0
    h = s(CLOCK_H) + date_h
    d.rectangle((x, y, x + w, y + h), fill=bg)
    if p.alert_level and st.pal.greyscale and bg == c.panel_bg:
        d.rectangle((x, y, x + w, y + h), outline=fg, width=s(4))  # no colour change to rely on

    big = fonts.font("clock", s(70))
    text, ampm = ("--:--", "") if p.clock is None else clock_text(p.clock, p.clock_24h)
    tw = fonts.tabular_width(text, big)
    side = fonts.font("sans_bold", s(17))
    side_w = max(side.getlength(p.zulu), side.getlength("PM"))
    x0 = x + (w - tw - side_w - s(10)) / 2
    bbox = big.getbbox("0")
    y0 = y + s(6) - bbox[1] + (s(56) - (bbox[3] - bbox[1])) / 2
    fonts.draw_tabular(d, (x0, y0), text, big, fg)
    sx = x0 + tw + s(10)
    fonts.text(d, (sx, y + s(10)), p.zulu, font=side, fill=fg)
    if ampm:
        fonts.text(d, (sx, y + s(36)), ampm, font=side, fill=fg)

    if date_h:
        # Kept even while the time isn't synced (blank then), so the layout doesn't jump.
        date = "" if p.clock is None else date_text(p.clock, p.date_format)
        df = fonts.font("sans_bold", s(17))  # same as the weather row below
        fonts.text(d, (x + (w - df.getlength(date)) / 2, y + s(67)), date, font=df, fill=fg)

    row_y = y + s(66) + date_h
    f = fonts.font("sans_bold", s(17))
    wx = p.weather
    xx = x + s(PAD)
    if wx:
        draw_icon(d, wx.icon, xx, row_y - s(1), s(26), fg, bg, wx.is_day)
        xx += s(32)
        fonts.text(d, (xx, row_y + s(3)), f"H {_temp(wx.high_f, p.units_temp)}  L {_temp(wx.low_f, p.units_temp)}",
               font=f, fill=fg)
        wind = _wind(p)
        if wind:
            fonts.text(d, (x + w - s(PAD) - f.getlength(wind), row_y + s(3)), wind, font=f, fill=fg)
    else:
        fonts.text(d, (xx, row_y + s(3)), "weather unavailable", font=f, fill=fg)
    return y + h


def alert_block(d, p: PanelData, st: Style, x: int, y: int, w: int) -> int:
    if not p.alerts:
        return y
    c, s = st.c, st.s
    a = p.alerts[0]
    title_f = fonts.font("sans_bold", s(16))
    body_f = fonts.font("sans", s(13))
    inner = w - 2 * s(PAD)
    title = fonts.wrap(a.event.upper(), title_f, inner)[:2]
    body: list[str] = []
    for ln in a.lines:
        body += fonts.wrap(ln, body_f, inner)
    extra = []
    if a.ends:
        extra.append(f"until {a.ends.astimezone():%a %H:%M}")
    if len(p.alerts) > 1:
        extra.append(f"+{len(p.alerts) - 1} more")
    if extra:
        body.append(" · ".join(extra))
    body = body[:3]
    h = s(6) + len(title) * fonts.line_height(title_f) + len(body) * fonts.line_height(body_f) + s(6)
    d.rectangle((x, y, x + w, y + h), fill=c.alert_bg)
    yy = y + s(5)
    for ln in title:
        fonts.text(d, (x + s(PAD), yy), ln, font=title_f, fill=c.alert_fg)
        yy += fonts.line_height(title_f)
    for ln in body:
        fonts.text(d, (x + s(PAD), yy), ln, font=body_f, fill=c.alert_fg)
        yy += fonts.line_height(body_f)
    return y + h


def airport_header(d, p: PanelData, st: Style, x: int, y: int, w: int) -> int:
    c, s = st.c, st.s
    code_f = fonts.font("sans_bold", s(20))
    name_f = fonts.font("sans", s(15))
    left, inner = x + s(PAD), w - 2 * s(PAD)
    if p.airport:
        code = p.airport.code_pair
        fonts.text(d, (left, y), code, font=code_f, fill=c.panel_fg)
        nx = left + code_f.getlength(code) + s(8)
        lines = fonts.wrap(p.airport.short_name, name_f, x + w - s(PAD) - nx)
        if len(lines) > 1:  # name goes under the code instead
            y += fonts.line_height(code_f)
            for ln in fonts.wrap(p.airport.short_name, name_f, inner)[:2]:
                fonts.text(d, (left, y), ln, font=name_f, fill=c.panel_fg)
                y += fonts.line_height(name_f)
        else:
            fonts.text(d, (nx, y + s(4)), lines[0], font=name_f, fill=c.panel_fg)
            y += fonts.line_height(code_f)
    elif p.place_label:
        fonts.text(d, (left, y), fonts.ellipsize(p.place_label, code_f, inner), font=code_f, fill=c.panel_fg)
        y += fonts.line_height(code_f)
    return y


def rule(d, st: Style, x: int, y: int, w: int) -> int:
    y += st.s(4)
    d.line((x + st.s(PAD), y, x + w - st.s(PAD), y), fill=st.c.panel_fg, width=st.s(1))
    return y + st.s(6)


def heading(d, st: Style, x: int, y: int, w: int, text: str, right: str = "") -> int:
    f = fonts.font("sans_bold", st.s(13))
    fonts.text(d, (x + st.s(PAD), y), text, font=f, fill=st.c.heading_fg)
    if right:
        fonts.text(d, (x + w - st.s(PAD) - f.getlength(right), y), right, font=f, fill=st.c.heading_fg)
    return y + fonts.line_height(f) + st.s(2)


def runway_text(rw) -> str:
    """'6,800 × 150 ft · asphalt, grooved · lit'"""
    parts = []
    if rw.length_ft:
        parts.append(f"{rw.length_ft:,.0f} × {rw.width_ft:,.0f} ft")
    if rw.surface:
        parts.append(surface_text(rw.surface))
    if rw.lighted:
        parts.append("lit")
    return " · ".join(parts)


def runway_section(d, p: PanelData, st: Style, x: int, y: int, w: int, max_rows: int = 4) -> int:
    """One line per runway, longest first: '06/24  6,800 × 150 ft · asphalt, grooved · lit'."""
    if not p.runways:
        return y
    c, s = st.c, st.s
    y = heading(d, st, x, y, w, "RUNWAYS" if len(p.runways) > 1 else "RUNWAY")
    name_f, info_f = fonts.font("sans_bold", s(14)), fonts.font("sans", s(14))
    left, right = x + s(PAD), x + w - s(PAD)
    rows = p.runways if len(p.runways) <= max_rows else p.runways[:max_rows - 1]
    name_w = max(name_f.getlength(rw.name) for rw in rows) + s(8)
    for rw in rows:
        fonts.text(d, (left, y), rw.name, font=name_f, fill=c.panel_fg)
        info = fonts.ellipsize(runway_text(rw), info_f, right - left - name_w)
        fonts.text(d, (left + name_w, y), info, font=info_f, fill=c.panel_fg)
        y += fonts.line_height(info_f)
    if len(rows) < len(p.runways):
        fonts.text(d, (left, y), f"+{len(p.runways) - len(rows)} more", font=info_f, fill=c.panel_fg)
        y += fonts.line_height(info_f)
    return y


def decoded_sentence(parts: list[str]) -> str:
    """['Wind 310° 10 kt', 'Vis 10+ SM', 'Sky clear'] -> 'Wind 310° 10 kt, vis 10+ SM, sky clear'.
    Only an ordinary capitalised word is lowered, so 'VRB' or 'SM' stay as they are."""
    out = []
    for i, part in enumerate(parts):
        if i and len(part) > 1 and part[0].isupper() and part[1].islower():
            part = part[0].lower() + part[1:]
        out.append(part)
    return ", ".join(out)


def metar_section(d, p: PanelData, st: Style, x: int, y: int, w: int, max_lines: int = 10) -> int:
    c, s = st.c, st.s
    m = p.metar
    top = y
    y = heading(d, st, x, y, w, "METAR")
    cat = st.flight_category(m.flight_category) if m else None
    if cat:
        cf = fonts.font("sans_bold", s(12))
        cw = cf.getlength(m.flight_category) + s(10)
        right = x + w - s(PAD)
        d.rectangle((right - cw, top, right, top + s(16)), fill=cat[0], outline=c.panel_fg, width=s(1))
        fonts.text(d, (right - cw + s(5), top + s(1)), m.flight_category, font=cf, fill=cat[1])
    inner = w - 2 * s(PAD)
    if m is None:
        f = fonts.font("sans", s(15))
        fonts.text(d, (x + s(PAD), y), "no METAR available", font=f, fill=c.panel_fg)
        return y + fonts.line_height(f)
    decoded = p.metar_style in ("decoded", "both") and bool(m.decoded)
    lines: list[tuple[str, object]] = []
    rf = None
    if p.metar_style in ("raw", "both") or not decoded:
        rf = fonts.font("mono", s(13))
        lines += [(ln, rf) for ln in fonts.wrap(m.raw, rf, inner)[:4]]
    if decoded:
        df = fonts.font("sans_italic", s(14))
        if lines:
            lines.append(("", None))  # a little space between the raw report and its decoding
        lines += [(ln, df) for ln in fonts.wrap(decoded_sentence(m.decoded), df, inner)]
    for ln, f in lines[:max_lines]:
        if f is None:
            y += s(4)
            continue
        fonts.text(d, (x + s(PAD), y), ln, font=f, fill=c.panel_fg)
        y += st.spaced(fonts.line_height(f), st.panel_mono_line_spacing) if f is rf else fonts.line_height(f)
    return y


NOTAM_GAP = 8  # design pixels between two NOTAMs on a page


def _notam_fonts(st: Style):
    return fonts.font("sans_bold", st.s(12)), fonts.font("sans", st.s(12)), fonts.font("mono", st.s(13))


def notam_pages(notams, st: Style, width: int, height: int) -> list[list[int]]:
    """Split NOTAMs into pages: as many whole NOTAMs, in order, as fit in
    width × height at the normal text size. One too long for a page of its own
    gets a page to itself (and is cut short or shrunk when drawn)."""
    head_f, _, body_f = _notam_fonts(st)
    head_h, gap = fonts.line_height(head_f), st.s(NOTAM_GAP)
    line_h = st.spaced(fonts.line_height(body_f), st.panel_mono_line_spacing)
    pages: list[list[int]] = []
    page: list[int] = []
    used = 0
    for i, n in enumerate(notams):
        h = head_h + len(fonts.wrap(n.text, body_f, width)) * line_h
        need = used + gap + h if page else h
        if page and need > height:
            pages.append(page)
            page, used = [i], h
        else:
            page.append(i)
            used = need
    if page:
        pages.append(page)
    return pages


def notam_section(d, p: PanelData, st: Style, x: int, y: int, w: int, bottom: int) -> int:
    c, s = st.c, st.s
    msg_f = fonts.font("sans", s(15))
    if p.notam_error or not p.notams:
        y = heading(d, st, x, y, w, "NOTAM")
        message = ("NOTAMs unavailable" if p.notam_error else
                   "NOTAMs in a few minutes" if p.notam_waiting else "No active NOTAMs")
        fonts.text(d, (x + s(PAD), y), message, font=msg_f, fill=c.panel_fg)
        return bottom
    footer_f = fonts.font("sans_bold", s(12))
    footer_y = bottom - s(PAD) - fonts.line_height(footer_f)
    head_h = fonts.line_height(fonts.font("sans_bold", s(13))) + s(2)
    left, inner = x + s(PAD), w - 2 * s(PAD)
    top, avail_bottom = y + head_h, footer_y - s(4)
    pages = notam_pages(p.notams, st, inner, avail_bottom - top)
    page_no = p.notam_page % len(pages)
    page = pages[page_no]
    p.notam_shown = list(page)

    total = len(p.notams)
    span = f"{page[0] + 1} of {total}" if len(page) == 1 else f"{page[0] + 1}–{page[-1] + 1} of {total}"
    heading(d, st, x, y, w, "NOTAMs" if total > 1 else "NOTAM", span)

    head_f, small_f, body_f = _notam_fonts(st)
    yy = top
    for i in page:
        n = p.notams[i]
        fonts.text(d, (left, yy), n.number, font=head_f, fill=c.heading_fg)
        until = ""
        if n.end:
            this_year = p.clock is not None and n.end.year == p.clock.year
            until = f"until {n.end:%d %b %H:%MZ}" if this_year else f"until {n.end:%d %b %Y}"
        if until:
            fonts.text(d, (left + inner - small_f.getlength(until), yy), until, font=small_f, fill=c.panel_fg)
        yy += fonts.line_height(head_f)
        yy = _notam_text(d, n.text, p.notam_overflow, st, left, yy, inner, avail_bottom)
        yy += s(NOTAM_GAP)

    if len(pages) > 1:
        pager = f"page {page_no + 1} of {len(pages)}"
        fonts.text(d, (x + w - s(PAD) - footer_f.getlength(pager), footer_y), pager, font=footer_f, fill=c.heading_fg)
    return bottom


def _notam_text(d, text: str, overflow: str, st: Style, x: int, top: int, width: int, bottom: int) -> int:
    """Draw wrapped NOTAM text; returns the y below it. Text that doesn't fit is
    shrunk (overflow = "shrink", down to a minimum) and then cut short with "…"."""
    size = st.s(13)
    min_size = st.s(10) if overflow == "shrink" else size
    while True:
        f = fonts.font("mono", size)
        lh = st.spaced(fonts.line_height(f), st.panel_mono_line_spacing)
        lines = fonts.wrap(text, f, width)
        fit = max(1, (bottom - top) // lh)
        if len(lines) <= fit or size <= min_size:
            break
        size -= 1
    if len(lines) > fit:
        lines = lines[:fit]
        lines[-1] = fonts.ellipsize(lines[-1] + " …", f, width)
    for i, ln in enumerate(lines):
        fonts.text(d, (x, top + i * lh), ln, font=f, fill=st.c.panel_fg)
    return top + len(lines) * lh


# --------------------------------------------------------------------------- layouts


def render_panel(p: PanelData, st: Style, w: int, h: int) -> Image.Image:
    img = Image.new("RGB", (w, h), st.c.panel_bg)
    d = ImageDraw.Draw(img)
    if w >= h * 1.6:
        _columns(d, p, st.scaled(min(st.k, h / 300)), w, h)
    else:
        _stack(d, p, st.scaled(min(st.k, w / BASE_W)), w, h)
    return img


def _stack(d, p: PanelData, st: Style, w: int, h: int):
    y = clock_box(d, p, st, 0, 0, w)
    y = alert_block(d, p, st, 0, y, w) + st.s(8)
    y = airport_header(d, p, st, 0, y, w)
    y = rule(d, st, 0, y, w)
    if p.airport:
        if p.runways:
            y = rule(d, st, 0, runway_section(d, p, st, 0, y, w), w)
        y = metar_section(d, p, st, 0, y, w)
        y = rule(d, st, 0, y, w)
        if p.notams_enabled:
            notam_section(d, p, st, 0, y, w, h)


def _columns(d, p: PanelData, st: Style, w: int, h: int):
    s = st.s
    col1 = min(s(BASE_W), w // 2)
    rest = w - col1
    three = p.notams_enabled and rest >= 2 * s(260)
    col2 = rest // 2 if three else rest
    gap = s(6)

    # column 1: clock, alert, and the airport name if it fits
    y = clock_box(d, p, st, 0, 0, col1)
    y = alert_block(d, p, st, 0, y, col1) + s(8)
    airport_in_col1 = y + s(60) <= h
    if airport_in_col1:
        airport_header(d, p, st, 0, y, col1)

    def divider(x):
        d.line((x, s(PAD), x, h - s(PAD)), fill=st.c.panel_fg, width=s(1))

    # column 2: (airport), METAR, and NOTAM when there's no third column
    x2 = col1 + gap
    divider(x2)
    y = s(PAD)
    if not airport_in_col1:
        y = rule(d, st, x2, airport_header(d, p, st, x2, y, col2 - gap), col2 - gap)
    if p.airport:
        if p.runways:
            y = rule(d, st, x2, runway_section(d, p, st, x2, y, col2 - gap, max_rows=3), col2 - gap)
        y = metar_section(d, p, st, x2, y, col2 - gap, max_lines=8)
        if p.notams_enabled and not three:
            notam_section(d, p, st, x2, rule(d, st, x2, y, col2 - gap), col2 - gap, h)
    if three and p.airport:
        x3 = col1 + col2 + gap
        divider(x3)
        notam_section(d, p, st, x3, s(PAD), w - x3, h)
