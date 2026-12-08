"""Font lookup: bundled fonts first (scripts/fetch_fonts.sh), then common
system fonts on Raspberry Pi OS and macOS, then Pillow's built-in font."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from PIL import ImageDraw, ImageFont

ASSETS = Path(__file__).resolve().parents[3] / "assets" / "fonts"

# role -> list of (path, ttc index)
CANDIDATES: dict[str, list[tuple[str, int]]] = {
    "sans": [
        (str(ASSETS / "Inter-Regular.ttf"), 0),
        ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 0),
        ("/System/Library/Fonts/Supplemental/Arial.ttf", 0),
    ],
    "sans_bold": [
        (str(ASSETS / "Inter-Bold.ttf"), 0),
        ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 0),
        ("/System/Library/Fonts/Supplemental/Arial Bold.ttf", 0),
    ],
    "clock": [
        (str(ASSETS / "Inter-SemiBold.ttf"), 0),
        (str(ASSETS / "Inter-Bold.ttf"), 0),
        ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 0),
        ("/System/Library/Fonts/Supplemental/Arial Bold.ttf", 0),
    ],
    "mono": [
        (str(ASSETS / "B612Mono-Regular.ttf"), 0),
        ("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf", 0),
        ("/System/Library/Fonts/Menlo.ttc", 0),
    ],
    "mono_bold": [
        (str(ASSETS / "B612Mono-Bold.ttf"), 0),
        ("/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf", 0),
        ("/System/Library/Fonts/Menlo.ttc", 1),
    ],
}


@lru_cache(maxsize=64)
def font(role: str, size: int) -> ImageFont.FreeTypeFont:
    for path, index in CANDIDATES[role]:
        if Path(path).exists():
            return ImageFont.truetype(path, size, index=index)
    try:
        return ImageFont.load_default(size)  # Pillow >= 10.1
    except TypeError:
        return ImageFont.load_default()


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
            draw.text((x + (w - cw) / 2, y), ch, font=f, fill=fill)
        x += w
    return x - xy[0]


def tabular_width(text: str, f, *, colon_ratio: float = 0.55) -> float:
    digit_w = max(f.getlength(d) for d in "0123456789")
    return sum(digit_w if (c.isdigit() or c in " -") else digit_w * colon_ratio if c == ":" else f.getlength(c) for c in text)
