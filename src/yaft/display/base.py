"""Display backends."""

from __future__ import annotations

from PIL import Image


class Display:
    name = "base"

    def show(self, image: Image.Image) -> None:
        raise NotImplementedError

    def close(self) -> None:
        pass
