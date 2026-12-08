from __future__ import annotations

from ..config import Config
from .base import Display


def make_display(cfg: Config, driver: str | None = None, png_path: str | None = None) -> Display:
    driver = driver or cfg.config.display.driver
    if driver == "png":
        from .png import PngDisplay
        return PngDisplay(cfg.path(png_path or cfg.config.display.png_path))
    if driver == "epd7in3e":
        from .waveshare import Epd7in3eDisplay
        return Epd7in3eDisplay()
    raise ValueError(f"unknown display driver {driver!r}")
