"""The PhotoPainter's 7.3" E6 (Spectra 6) panel, via Waveshare's epd7in3e driver.

The driver comes from Waveshare's e-Paper repository (deploy/install.sh puts it
on the Python path as the `waveshare_epd` package). It needs SPI enabled.
"""

from __future__ import annotations

import logging

from PIL import Image

from .base import Display

log = logging.getLogger(__name__)


class Epd7in3eDisplay(Display):
    name = "epd7in3e"

    def __init__(self):
        try:
            from waveshare_epd import epd7in3e  # type: ignore
        except ImportError as e:
            raise RuntimeError(
                "Waveshare driver not found: run deploy/install.sh on the Pi "
                "(it installs the `waveshare_epd` package)"
            ) from e
        self._mod = epd7in3e
        self.epd = epd7in3e.EPD()

    def show(self, image: Image.Image) -> None:
        epd = self.epd
        if image.size != (epd.width, epd.height):
            if image.size == (epd.height, epd.width):
                image = image.rotate(90, expand=True)
            else:
                raise ValueError(f"image is {image.size}, panel is {(epd.width, epd.height)}")
        # Wake, draw (a full ~12 s refresh), then put the panel back to sleep:
        # leaving it powered can damage e-paper over time.
        epd.init()
        epd.display(epd.getbuffer(image.convert("RGB")))
        epd.sleep()

    def close(self) -> None:
        try:
            self._mod.epdconfig.module_exit(cleanup=True)
        except Exception:  # noqa: BLE001 - best effort on shutdown
            pass
