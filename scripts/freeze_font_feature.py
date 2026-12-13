#!/usr/bin/env python3
"""Bake an OpenType character variant into fonts, so it shows without feature support.

Pillow can only apply OpenType features with libraqm, which the Pi's Pillow may lack.
This rewrites each font's character map so that the characters the feature changes
point straight at their alternate glyphs, the same as CSS
`font-feature-settings: "cv10" 37`.

    pip install fonttools
    python scripts/freeze_font_feature.py cv10=37 assets/fonts/IosevkaTerm-*.ttf

The files are changed in place. Only single (type 1) and alternate (type 3)
substitutions, which is what Iosevka's cvNN features use, are handled.
"""

from __future__ import annotations

import sys

from fontTools.ttLib import TTFont


def _subtables(lookup):
    for st in lookup.SubTable:
        if lookup.LookupType == 7:  # extension: unwrap
            yield st.ExtSubTable.LookupType, st.ExtSubTable
        else:
            yield lookup.LookupType, st


def substitutions(font: TTFont, tag: str, value: int) -> dict[str, str]:
    """Glyph -> glyph map that feature `tag` set to `value` applies."""
    gsub = font["GSUB"].table
    out: dict[str, str] = {}
    for rec in gsub.FeatureList.FeatureRecord:
        if rec.FeatureTag != tag:
            continue
        for index in rec.Feature.LookupListIndex:
            for kind, st in _subtables(gsub.LookupList.Lookup[index]):
                if kind == 1 and value == 1:
                    out.update(st.mapping)
                elif kind == 3:
                    for glyph, alts in st.alternates.items():
                        if 1 <= value <= len(alts):
                            out[glyph] = alts[value - 1]
    return out


def freeze(path: str, tag: str, value: int) -> list[str]:
    font = TTFont(path)
    subs = substitutions(font, tag, value)
    if not subs:
        raise SystemExit(f"{path}: {tag}={value} changes nothing (feature missing, or value out of range)")
    changed: set[str] = set()
    for table in font["cmap"].tables:
        for code, glyph in list(table.cmap.items()):
            if glyph in subs:
                table.cmap[code] = subs[glyph]
                changed.add(chr(code))
    font.save(path)
    return sorted(changed)


def main(argv: list[str]) -> None:
    if len(argv) < 2 or "=" not in argv[0]:
        raise SystemExit(__doc__)
    tag, value = argv[0].split("=", 1)
    for path in argv[1:]:
        print(f"{path}: {tag}={value} applied to {' '.join(freeze(path, tag, int(value))) or 'nothing'}")


if __name__ == "__main__":
    main(sys.argv[1:])
