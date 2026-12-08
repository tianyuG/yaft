"""Write each frame to a PNG file: the simulator for development on a computer."""

from __future__ import annotations

import logging
from pathlib import Path

from PIL import Image

from .base import Display

log = logging.getLogger(__name__)


class PngDisplay(Display):
    name = "png"
    native = False  # save the screen the way it is viewed

    def __init__(self, path: Path):
        self.path = path

    def show(self, image: Image.Image, full: bool = True) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.stem + ".tmp.png")
        image.save(tmp)
        tmp.replace(self.path)
        log.info("wrote %s", self.path)
