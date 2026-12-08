"""Compose the full 800×480 screen."""

from __future__ import annotations

from PIL import Image

from ..config import Theme
from .model import ScreenData
from .palette import quantize
from .panel import render_panel
from .radar import SIZE, render_map

WIDTH, HEIGHT = 800, 480


def render(data: ScreenData, theme: Theme) -> Image.Image:
    img = Image.new("RGB", (WIDTH, HEIGHT), (255, 255, 255))
    img.paste(render_map(data.map, theme), (0, 0))
    img.paste(render_panel(data.panel, theme), (SIZE, 0))
    return quantize(img)
