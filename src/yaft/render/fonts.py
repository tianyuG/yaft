"""Font lookup.

Text comes in two families, sans (panel, clock) and mono (aircraft labels,
METAR, NOTAM), each in up to four weights (light, regular, bold, extrabold)
with italics. Fonts set in [theme.fonts] come first; a missing weight falls
back to the nearest one (light -> regular, extrabold -> bold, italic ->
upright), then to the bundled Iosevka Term (mono, with italics) or common
system fonts on Raspberry Pi OS and macOS, then to Pillow's built-in font.

Any character the chosen font doesn't have is drawn with [theme.fonts] glyph,
if set. Draw text with `fonts.text()` so that fallback applies.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from PIL import ImageDraw, ImageFont

ASSETS = Path(__file__).resolve().parents[3] / "assets" / "fonts"

# Used when [theme.fonts] doesn't set a family: (family, bold?) -> [(path, ttc index)].
# Iosevka Term (mono) is bundled in assets/fonts; the others are fetched or system fonts.
DEFAULTS: dict[tuple[str, bool], list[tuple[str, int]]] = {
    ("sans", False): [
        (str(ASSETS / "Inter-Regular.ttf"), 0),
        ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 0),
        ("/System/Library/Fonts/Supplemental/Arial.ttf", 0),
    ],
    ("sans", True): [
        (str(ASSETS / "Inter-Bold.ttf"), 0),
        ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 0),
        ("/System/Library/Fonts/Supplemental/Arial Bold.ttf", 0),
    ],
    ("mono", False): [
        (str(ASSETS / "IosevkaTerm-Regular.ttf"), 0),
        ("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf", 0),
        ("/System/Library/Fonts/Menlo.ttc", 0),
    ],
    ("mono", True): [
        (str(ASSETS / "IosevkaTerm-Bold.ttf"), 0),
        ("/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf", 0),
        ("/System/Library/Fonts/Menlo.ttc", 1),
    ],
}
# Tried before DEFAULTS when an italic is asked for and [theme.fonts] doesn't set one.
ITALIC_DEFAULTS: dict[tuple[str, bool], list[tuple[str, int]]] = {
    ("mono", False): [(str(ASSETS / "IosevkaTerm-Italic.ttf"), 0)],
    ("mono", True): [(str(ASSETS / "IosevkaTerm-BoldItalic.ttf"), 0)],
}

# The weights to try, in order, for each weight asked for.
NEAREST = {"light": ("light", "regular"), "regular": ("regular",), "bold": ("bold",),
           "extrabold": ("extrabold", "bold")}
ROLE_ALIASES = {"clock": "sans_extrabold"}

# family -> style ("bold_italic", ...) -> "path" or "path#index"; plus the glyph font
_configured: dict[str, dict[str, str]] = {}
_glyph: str = ""


def _exists(spec: str) -> bool:
    return Path(_split(spec)[0]).is_file()


def configure(fonts_cfg) -> None:
    """Use the fonts from a config.FontsConfig (paths already resolved). Called
    for every frame: files that are missing are skipped, and picked up as soon
    as they appear."""
    global _configured, _glyph
    conf = {fam: {k: v for k, v in vars(getattr(fonts_cfg, fam)).items() if v and _exists(v)}
            for fam in ("sans", "mono")}
    glyph = fonts_cfg.glyph if fonts_cfg.glyph and _exists(fonts_cfg.glyph) else ""
    if conf != _configured or glyph != _glyph:
        _configured, _glyph = conf, glyph
        font.cache_clear()
        _load.cache_clear()


def _split(spec: str) -> tuple[str, int]:
    if "#" in spec:
        path, index = spec.rsplit("#", 1)
        if index.isdigit():
            return path, int(index)
    return spec, 0


@lru_cache(maxsize=128)
def _load(path: str, index: int, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(path, size, index=index)


def _parse_role(role: str) -> tuple[str, str, bool]:
    """'sans_bold_italic' -> ('sans', 'bold', True)."""
    parts = ROLE_ALIASES.get(role, role).split("_")
    family, italic = parts[0], parts[-1] == "italic"
    rest = [x for x in parts[1:] if x != "italic"]
    weight = rest[0] if rest else "regular"
    if family not in ("sans", "mono") or weight not in NEAREST:
        raise KeyError(f"unknown font role {role!r}")
    return family, weight, italic


def _main_font(family: str, weight: str, italic: bool, size: int) -> ImageFont.FreeTypeFont:
    styles = _configured.get(family, {})
    for w in NEAREST[weight]:
        for st in ([f"{w}_italic" if w != "regular" else "italic"] if italic else []) + [w]:
            if st in styles:
                return _load(*_split(styles[st]), size)
    key = (family, weight in ("bold", "extrabold"))
    for path, index in (ITALIC_DEFAULTS.get(key, []) if italic else []) + DEFAULTS[key]:
        if Path(path).exists():
            return _load(path, index, size)
    try:
        return ImageFont.load_default(size)  # Pillow >= 10.1
    except TypeError:
        return ImageFont.load_default()


@lru_cache(maxsize=256)
def font(role: str, size: int) -> "Font":
    """A font by role: family ("sans" / "mono"), then optionally a weight
    ("light", "bold", "extrabold") and "italic", e.g. "mono_bold_italic"."""
    family, weight, italic = _parse_role(role)
    glyph = _load(*_split(_glyph), size) if _glyph else None
    return Font(_main_font(family, weight, italic, size), glyph)


# Characters that render as the font's "missing glyph" box are drawn with the glyph font.
_NOTDEF = "\U000F8FF0"  # a private-use code point no normal font maps
_coverage: dict[tuple, bool] = {}


def _has_glyph(f: ImageFont.FreeTypeFont, ch: str) -> bool:
    if ch.isspace() or " " <= ch <= "~":  # assume printable ASCII is always there
        return True
    key = (getattr(f, "path", id(f)), getattr(f, "index", 0), f.size, ch)
    if key not in _coverage:
        try:
            mask, notdef = f.getmask(ch), f.getmask(_NOTDEF)
            _coverage[key] = (mask.size, bytes(mask)) != (notdef.size, bytes(notdef))
        except Exception:  # noqa: BLE001 - e.g. Pillow's bitmap default font
            _coverage[key] = True
    return _coverage[key]


class Font:
    """A main font plus an optional glyph font for characters the main one lacks."""

    def __init__(self, main: ImageFont.FreeTypeFont, glyph: ImageFont.FreeTypeFont | None = None):
        self.main, self.glyph = main, glyph
        self.size = getattr(main, "size", 10)

    def runs(self, text: str) -> list[tuple[str, ImageFont.FreeTypeFont]]:
        if self.glyph is None or text.isascii():
            return [(text, self.main)]
        out: list[tuple[str, ImageFont.FreeTypeFont]] = []
        for ch in text:
            f = self.main if _has_glyph(self.main, ch) or not _has_glyph(self.glyph, ch) else self.glyph
            if out and out[-1][1] is f:
                out[-1] = (out[-1][0] + ch, f)
            else:
                out.append((ch, f))
        return out

    def getlength(self, text: str) -> float:
        return sum(f.getlength(seg) for seg, f in self.runs(text))

    def getmetrics(self) -> tuple[int, int]:
        return self.main.getmetrics()

    def getbbox(self, text: str):
        return self.main.getbbox(text)

    def draw(self, d: ImageDraw.ImageDraw, xy: tuple[float, float], text: str, fill) -> None:
        runs = self.runs(text)
        if len(runs) == 1:
            d.text(xy, text, font=runs[0][1], fill=fill)
            return
        x, y = xy
        baseline = y + self.main.getmetrics()[0]
        for seg, f in runs:
            d.text((x, baseline), seg, font=f, fill=fill, anchor="ls")
            x += f.getlength(seg)


def text(d: ImageDraw.ImageDraw, xy: tuple[float, float], s: str, font: Font, fill) -> None:
    """Draw text, using the glyph font for characters the font doesn't have."""
    font.draw(d, xy, s, fill)


def text_width(f, text: str) -> float:
    return f.getlength(text)


def line_height(f) -> int:
    ascent, descent = f.getmetrics()
    return ascent + descent


def wrap(text: str, f, width: float) -> list[str]:
    """Wrap text to a pixel width, breaking long words if needed."""
    lines: list[str] = []
    for para in text.split("\n"):
        words = para.split()
        cur = ""
        for w in words:
            trial = f"{cur} {w}" if cur else w
            if f.getlength(trial) <= width:
                cur = trial
                continue
            if cur:
                lines.append(cur)
            while f.getlength(w) > width:  # hard-break a very long token
                cut = len(w)
                while cut > 1 and f.getlength(w[:cut]) > width:
                    cut -= 1
                lines.append(w[:cut])
                w = w[cut:]
            cur = w
        lines.append(cur)
    return lines


def ellipsize(text: str, f, width: float) -> str:
    if f.getlength(text) <= width:
        return text
    while text and f.getlength(text + "…") > width:
        text = text[:-1]
    return text.rstrip() + "…"


def draw_tabular(draw: ImageDraw.ImageDraw, xy: tuple[float, float], text: str, f, fill, *, colon_ratio: float = 0.55) -> float:
    """Draw digits in equal-width cells so the clock never shifts. Returns the width used."""
    digit_w = max(f.getlength(d) for d in "0123456789")
    x, y = xy
    for ch in text:
        w = digit_w if ch.isdigit() or ch == " " or ch == "-" else f.getlength(ch) if ch != ":" else digit_w * colon_ratio
        if ch != " ":
            cw = f.getlength(ch)
            f.draw(draw, (x + (w - cw) / 2, y), ch, fill)
        x += w
    return x - xy[0]


def tabular_width(text: str, f, *, colon_ratio: float = 0.55) -> float:
    digit_w = max(f.getlength(d) for d in "0123456789")
    return sum(digit_w if (c.isdigit() or c in " -") else digit_w * colon_ratio if c == ":" else f.getlength(c) for c in text)
