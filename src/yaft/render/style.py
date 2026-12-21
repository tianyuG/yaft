"""One panel's colours and the theme's text sizes, plus a size scale."""

from __future__ import annotations

from dataclasses import dataclass

from ..config import Theme
from .palette import Palette


class Colours:
    """Part of the screen -> RGB tuple, e.g. `c.map_bg`."""

    def __init__(self, pal: Palette):
        for role, colour in pal.roles.items():
            setattr(self, role, pal.rgb(colour))


@dataclass
class Style:
    pal: Palette
    c: Colours
    k: float  # scale for text, strokes and spacing (1.0 = the 800×480 design)
    datablock_font_size: int
    compass_ticks: bool
    datablock_line_spacing: int = 0
    panel_mono_line_spacing: int = 0

    @classmethod
    def build(cls, theme: Theme, pal: Palette, k: float) -> "Style":
        return cls(pal, Colours(pal), k, theme.datablock_font_size, theme.compass_ticks,
                   theme.datablock_line_spacing, theme.panel_mono_line_spacing)

    def s(self, v: float) -> int:
        """Scale a design size (pixels at k = 1)."""
        return max(1, round(v * self.k))

    def spaced(self, line_height: int, spacing: int) -> int:
        """A line height plus a spacing in design pixels, which may be negative."""
        return max(1, line_height + round(spacing * self.k))

    def scaled(self, k: float) -> "Style":
        return Style(self.pal, self.c, k, self.datablock_font_size, self.compass_ticks,
                     self.datablock_line_spacing, self.panel_mono_line_spacing)

    def flight_category(self, cat: str) -> tuple[tuple[int, int, int], tuple[int, int, int]] | None:
        pair = self.pal.flight_categories.get(cat)
        return (self.pal.rgb(pair[0]), self.pal.rgb(pair[1])) if pair else None
