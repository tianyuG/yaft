"""Display backends."""

from __future__ import annotations

from PIL import Image


class Display:
    name = "base"
    native = True  # wants images in the panel's native orientation (see screen.to_native)

    def show(self, image: Image.Image) -> None:
        raise NotImplementedError

    def close(self) -> None:
        pass
