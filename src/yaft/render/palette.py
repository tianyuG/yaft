"""The colours the E6 (Spectra 6) panel can show, and quantizing to them."""

from __future__ import annotations

from PIL import Image

# Exact RGB values used by Waveshare's epd7in3e driver. Drawing with exactly
# these values means the driver's own quantization changes nothing.
COLOURS: dict[str, tuple[int, int, int]] = {
    "black": (0, 0, 0),
    "white": (255, 255, 255),
    "yellow": (255, 255, 0),
    "red": (255, 0, 0),
    "blue": (0, 0, 255),
    "green": (0, 255, 0),
}

# Approximate relative luminance of each ink as it looks on the panel (the
# real inks are much more muted than the RGB values above). Used only to warn
# about hard-to-read colour pairs.
_APPARENT_LUMINANCE = {
    "black": 0.02,
    "white": 0.85,
    "yellow": 0.70,
    "red": 0.20,
    "blue": 0.07,
    "green": 0.25,
}


def rgb(name: str) -> tuple[int, int, int]:
    return COLOURS[name]


def contrast_ratio(a: str, b: str) -> float:
    la, lb = _APPARENT_LUMINANCE[a], _APPARENT_LUMINANCE[b]
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def quantize(image: Image.Image) -> Image.Image:
    """Snap every pixel to the nearest panel colour, without dithering.

    Anti-aliased text edges would otherwise be dithered into speckles.
    """
    pal = Image.new("P", (1, 1))
    flat: list[int] = []
    for c in COLOURS.values():
        flat.extend(c)
    flat.extend(COLOURS["black"] * (256 - len(COLOURS)))
    pal.putpalette(flat)
    q = image.convert("RGB").quantize(palette=pal, dither=Image.Dither.NONE)
    return q.convert("RGB")
