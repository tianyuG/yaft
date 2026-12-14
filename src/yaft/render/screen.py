"""Compose the full screen for the configured panel profile and orientation."""

from __future__ import annotations

from PIL import Image, ImageDraw

from ..config import Config
from . import fonts
from .model import ScreenData
from .panel import render_panel
from .radar import render_map
from .style import Style


def style_for(cfg: Config) -> Style:
    fonts.configure(cfg.theme.fonts)
    p = cfg.profile
    return Style.build(cfg.theme, p.palette, p.text_scale)


def render(data: ScreenData, cfg: Config) -> Image.Image:
    """Render in the orientation the screen is viewed (landscape: map left, panel
    right; portrait: map on top, panel below), quantized to the panel's colours."""
    profile = cfg.profile
    w, h = profile.canvas_size(cfg.config.display.orientation)
    st = style_for(cfg)
    img = Image.new("RGB", (w, h), st.c.panel_bg)
    if w >= h:  # landscape
        size = h
        img.paste(render_map(data.map, st, size), (0, 0))
        img.paste(render_panel(data.panel, st, w - size, h), (size, 0))
    else:  # portrait
        size = w
        img.paste(render_map(data.map, st, size), (0, 0))
        img.paste(render_panel(data.panel, st, w, h - size), (0, size))
    return profile.palette.quantize(img)


def render_quiet(cfg: Config, until) -> Image.Image:
    """The one frame drawn when quiet hours start: nothing else is fetched or
    drawn until a touch pad (or ymas) wakes yaft, or the window ends."""
    profile = cfg.profile
    w, h = profile.canvas_size(cfg.config.display.orientation)
    st = style_for(cfg)
    img = Image.new("RGB", (w, h), st.c.panel_bg)
    d = ImageDraw.Draw(img)
    lines = [
        ("sans_bold", 64, "Quiet hour"),
        ("sans", 34, "press a key to wake up"),
        ("sans", 22, f"back to normal at {until:%H:%M}" if until else ""),
    ]
    sized = [(fonts.font(role, st.s(size)), text) for role, size, text in lines if text]
    gap = st.s(18)
    total = sum(fonts.line_height(f) for f, _ in sized) + gap * (len(sized) - 1)
    y = (h - total) / 2
    for f, text in sized:
        fonts.text(d, ((w - fonts.text_width(f, text)) / 2, y), text, f, st.c.panel_fg)
        y += fonts.line_height(f) + gap
    return profile.palette.quantize(img)


def to_native(img: Image.Image, cfg: Config) -> Image.Image:
    """Turn a rendered screen into the panel's native landscape orientation."""
    d = cfg.config.display
    if d.orientation == "portrait":
        img = img.rotate(90, expand=True)  # top of the picture ends up on the panel's left edge
    if d.flip:
        img = img.rotate(180)
    return img
