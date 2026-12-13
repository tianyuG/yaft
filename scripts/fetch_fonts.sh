#!/usr/bin/env bash
# Download the open-licensed (SIL OFL) sans font yaft is designed around into assets/fonts.
# Without it yaft falls back to DejaVu (Raspberry Pi OS) or Arial (macOS).
#   Inter - clock and panel text
# The mono font, Iosevka Term (aircraft labels, METAR, NOTAM), is bundled in assets/fonts.
set -euo pipefail
DEST="$(cd "$(dirname "$0")/.." && pwd)/assets/fonts"
mkdir -p "$DEST"
TMP="$(mktemp -d)"
curl -fsSL https://github.com/rsms/inter/releases/download/v4.1/Inter-4.1.zip -o "$TMP/inter.zip"
for f in Inter-Regular Inter-SemiBold Inter-Bold; do
  unzip -p "$TMP/inter.zip" "extras/ttf/$f.ttf" > "$DEST/$f.ttf"
done
rm -rf "$TMP"
ls -l "$DEST"
