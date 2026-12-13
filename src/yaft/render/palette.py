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
    # Panel-native level for each colour (e.g. 0-7 on the Inkplate's 3-bit mode);
    # used by drivers that send raw pixel values. Defaults to the order of `colours`.
    levels: int = 0

    @property
    def two_tone(self) -> bool:
        """Only black and white: lines are told apart by dash patterns instead."""
        return len(set(self.colours.values())) == 2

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


# --------------------------------------------------------------------------- 8 greys (Inkplate 3-bit)

_grey8 = {f"grey{i}": (round(i * 255 / 7),) * 3 for i in range(8)}
GREY8 = Palette(
    name="grey8",
    colours={"black": _grey8["grey0"], "dark": _grey8["grey2"], "grey": _grey8["grey4"],
             "light": _grey8["grey6"], "white": _grey8["grey7"], **_grey8},
    apparent={"black": 0.0, "dark": 2 / 7 * 0.8, "grey": 4 / 7 * 0.8, "light": 6 / 7 * 0.8, "white": 0.8,
              **{f"grey{i}": i / 7 * 0.8 for i in range(8)}},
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
    levels=8,
)

# --------------------------------------------------------------------------- black and white only

BW = Palette(
    name="bw",
    colours={"black": (0, 0, 0), "white": (255, 255, 255)},
    apparent={"black": 0.0, "white": 0.8},
    flight_categories={"VFR": ("white", "black"), "MVFR": ("white", "black"), "IFR": ("black", "white"),
                       "LIFR": ("black", "white")},
    default_theme={
        **GREY8.default_theme,
        "clock_bg_moderate": "white", "map_water": "white", "map_roads": "white", "map_rings": "white",
        "target_reduced_fg": "white",
    },
    greyscale=True,
    levels=2,
)

PALETTES = {p.name: p for p in (GREY8, BW)}


# --------------------------------------------------------------------------- panel profiles


@dataclass(frozen=True)
class Profile:
    name: str
    description: str
    width: int  # native landscape size, pixels
    height: int
    palette: Palette
    text_scale: float  # text/line size relative to an 800×480 design
    partial_refresh: bool = False
    drivers: tuple[str, ...] = field(default_factory=tuple)

    def canvas_size(self, orientation: str) -> tuple[int, int]:
        return (self.width, self.height) if orientation == "landscape" else (self.height, self.width)


PROFILES = {p.name: p for p in (
    Profile("inkplate10_bw", 'Inkplate 10, 9.7" 1200×825, black and white with fast partial updates',
            1200, 825, BW, 1.2, partial_refresh=True, drivers=("png", "http")),
    Profile("inkplate10_grey", 'Inkplate 10, 9.7" 1200×825, 8 greys (full refresh only)',
            1200, 825, GREY8, 1.2, drivers=("png", "http")),
)}
