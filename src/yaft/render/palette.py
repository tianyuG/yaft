"""Panel profiles (size, colours, text scale) and the colours each panel can show."""

from __future__ import annotations

from dataclasses import dataclass, field

from PIL import Image


@dataclass(frozen=True)
class Palette:
    name: str
    colours: dict[str, tuple[int, int, int]]
    # How light each ink looks on the real panel (0 = black, 1 = white). E-paper
    # inks are muted, so this is not the RGB luminance. Used for contrast warnings.
    apparent: dict[str, float]
    # METAR flight category chip colours: category -> (background, text)
    flight_categories: dict[str, tuple[str, str]]
    default_theme: dict[str, str]
    greyscale: bool = False

    def rgb(self, name: str) -> tuple[int, int, int]:
        return self.colours[name]

    def contrast_ratio(self, a: str, b: str) -> float:
        la, lb = self.apparent[a], self.apparent[b]
        hi, lo = max(la, lb), min(la, lb)
        return (hi + 0.05) / (lo + 0.05)

    def quantize(self, image: Image.Image) -> Image.Image:
        """Snap every pixel to the nearest panel colour, without dithering
        (anti-aliased text edges would otherwise turn into speckles)."""
        values = list(dict.fromkeys(self.colours.values()))
        pal = Image.new("P", (1, 1))
        flat: list[int] = []
        for c in values:
            flat.extend(c)
        flat.extend(values[0] * (256 - len(values)))
        pal.putpalette(flat)
        return image.convert("RGB").quantize(palette=pal, dither=Image.Dither.NONE).convert("RGB")


# --------------------------------------------------------------------------- E6 (Spectra 6)

E6 = Palette(
    name="e6",
    # exact values used by Waveshare's epd7in3e driver
    colours={
        "black": (0, 0, 0), "white": (255, 255, 255), "yellow": (255, 255, 0),
        "red": (255, 0, 0), "blue": (0, 0, 255), "green": (0, 255, 0),
    },
    apparent={"black": 0.02, "white": 0.85, "yellow": 0.70, "red": 0.20, "blue": 0.07, "green": 0.25},
    flight_categories={"VFR": ("green", "black"), "MVFR": ("blue", "white"), "IFR": ("red", "white"),
                       "LIFR": ("yellow", "black")},
    default_theme={
        "clock_bg": "black", "clock_fg": "white",
        "clock_bg_severe": "red", "clock_fg_severe": "white",
        "clock_bg_moderate": "yellow", "clock_fg_moderate": "black",
        "panel_bg": "white", "panel_fg": "black", "heading_fg": "blue",
        "alert_bg": "red", "alert_fg": "white",
        "map_bg": "black", "map_water": "blue", "map_roads": "yellow", "map_runways": "white",
        "map_rings": "green", "target_fg": "white", "target_reduced_fg": "green",
        "chip_bg": "white", "chip_fg": "black", "emergency_bg": "red", "emergency_fg": "white",
    },
)

# --------------------------------------------------------------------------- 16-level greyscale

_grey = {f"grey{i}": (i * 17,) * 3 for i in range(16)}
GREY16 = Palette(
    name="grey16",
    colours={"black": (0, 0, 0), "dark": (68, 68, 68), "grey": (136, 136, 136), "light": (204, 204, 204),
             "white": (255, 255, 255), **_grey},
    apparent={"black": 0.0, "dark": 4 / 15 * 0.8, "grey": 8 / 15 * 0.8, "light": 12 / 15 * 0.8, "white": 0.8,
              **{f"grey{i}": i / 15 * 0.8 for i in range(16)}},
    flight_categories={"VFR": ("white", "black"), "MVFR": ("light", "black"), "IFR": ("dark", "white"),
                       "LIFR": ("black", "white")},
    default_theme={
        "clock_bg": "black", "clock_fg": "white",
        "clock_bg_severe": "white", "clock_fg_severe": "black",
        "clock_bg_moderate": "light", "clock_fg_moderate": "black",
        "panel_bg": "white", "panel_fg": "black", "heading_fg": "black",
        "alert_bg": "black", "alert_fg": "white",
        "map_bg": "black", "map_water": "dark", "map_roads": "grey", "map_runways": "white",
        "map_rings": "grey", "target_fg": "white", "target_reduced_fg": "light",
        "chip_bg": "white", "chip_fg": "black", "emergency_bg": "white", "emergency_fg": "black",
    },
    greyscale=True,
)

PALETTES = {p.name: p for p in (E6, GREY16)}


# --------------------------------------------------------------------------- panel profiles


@dataclass(frozen=True)
class Profile:
    name: str
    description: str
    width: int  # native landscape size, pixels
    height: int
    palette: Palette
    text_scale: float  # text/line size relative to the 7.3" 800×480 design
    partial_refresh: bool = False
    drivers: tuple[str, ...] = field(default_factory=tuple)

    def canvas_size(self, orientation: str) -> tuple[int, int]:
        return (self.width, self.height) if orientation == "landscape" else (self.height, self.width)


PROFILES = {p.name: p for p in (
    Profile("e6_7in3", 'PhotoPainter: 7.3" E6 (Spectra 6), 800×480, 6 colours', 800, 480, E6, 1.0,
            drivers=("png", "epd7in3e")),
    Profile("grey16_10in3", '10.3" IT8951 e-paper, 1872×1404, 16 greys', 1872, 1404, GREY16, 1.8,
            partial_refresh=True, drivers=("png",)),
)}
