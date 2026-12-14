"""Display backends."""

from __future__ import annotations

from PIL import Image


class Display:
    name = "base"
    supports_partial = False  # can do fast partial updates (show(full=False))
    native = True  # wants images in the panel's native orientation (see screen.to_native)

    def show(self, image: Image.Image, full: bool = True) -> None:
        """Draw a frame. `full=False` asks for a fast partial update, if the screen can."""
        raise NotImplementedError

    def set_quiet(self, quiet: bool) -> None:
        """Tell the screen that yaft is asleep for quiet hours (it can poll less often)."""

    def close(self) -> None:
        pass
