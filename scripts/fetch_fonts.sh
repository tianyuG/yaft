#!/usr/bin/env bash
# Download the open-licensed (SIL OFL) fonts yaft is designed around into assets/fonts.
# Without them yaft falls back to DejaVu (Raspberry Pi OS) or Arial/Menlo (macOS).
#   B612 / B612 Mono - designed by Airbus for cockpit displays (aircraft labels, METAR, NOTAM)
#   Inter            - clock and panel text
set -euo pipefail
DEST="$(cd "$(dirname "$0")/.." && pwd)/assets/fonts"
mkdir -p "$DEST"
GF=https://raw.githubusercontent.com/google/fonts/main/ofl
for f in B612Mono-Regular B612Mono-Bold; do
  curl -fsSL "$GF/b612mono/$f.ttf" -o "$DEST/$f.ttf"
done
TMP="$(mktemp -d)"
curl -fsSL https://github.com/rsms/inter/releases/download/v4.1/Inter-4.1.zip -o "$TMP/inter.zip"
for f in Inter-Regular Inter-SemiBold Inter-Bold; do
  unzip -p "$TMP/inter.zip" "extras/ttf/$f.ttf" > "$DEST/$f.ttf"
done
rm -rf "$TMP"
ls -l "$DEST"
