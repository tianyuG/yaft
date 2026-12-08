#!/usr/bin/env bash
# Install yaft on a Raspberry Pi (Raspberry Pi OS Bookworm, Pi Zero W / Zero 2 W).
#
#   ./deploy/install.sh                     # install + enable the service (serves frames to an Inkplate 10)
#   ./deploy/install.sh --volatile-journal  # also keep system logs in RAM (fewer SD-card writes)
#   ./deploy/install.sh --photopainter      # drive a Waveshare PhotoPainter on this Pi instead
#   ./deploy/install.sh --photopainter --rtc  # ... and enable its PCF85063 real-time clock
#
# For the Inkplate's own Wi-Fi network on a USB dongle, run deploy/hotspot.sh afterwards.
#
# Run from the repository folder as your normal user (it uses sudo where needed).
set -euo pipefail

DIR="$(cd "$(dirname "$0")/.." && pwd)"
USER_NAME="$(id -un)"
VOLATILE=0
RTC=0
PHOTOPAINTER=0
for arg in "$@"; do
  case "$arg" in
    --volatile-journal) VOLATILE=1 ;;
    --rtc) RTC=1 ;;
    --photopainter) PHOTOPAINTER=1 ;;
    *) echo "unknown option $arg" >&2; exit 2 ;;
  esac
done

echo "==> system packages"
sudo apt-get update
sudo apt-get install -y python3-venv python3-dev python3-pil fonts-dejavu-core git
if [ "$PHOTOPAINTER" = 1 ]; then
  sudo apt-get install -y python3-spidev python3-gpiozero python3-lgpio
  echo "==> enable SPI (and I2C for the RTC)"
  sudo raspi-config nonint do_spi 0
  sudo raspi-config nonint do_i2c 0
fi

echo "==> Python environment"
# --system-site-packages reuses the Pi's pre-built Pillow/spidev/gpiozero (building them on a Zero is slow).
python3 -m venv --system-site-packages "$DIR/.venv"
"$DIR/.venv/bin/pip" install --upgrade pip
"$DIR/.venv/bin/pip" install -e "$DIR"

if [ "$PHOTOPAINTER" = 1 ]; then
  echo "==> Waveshare e-paper driver (epd7in3e)"
  WS="$DIR/vendor/waveshare-e-paper"
  if [ ! -d "$WS" ]; then
    git clone --depth 1 --filter=blob:none --sparse https://github.com/waveshareteam/e-Paper.git "$WS"
    git -C "$WS" sparse-checkout set RaspberryPi_JetsonNano/python/lib/waveshare_epd
  fi
  SITE="$("$DIR/.venv/bin/python" -c 'import site; print(site.getsitepackages()[0])')"
  echo "$WS/RaspberryPi_JetsonNano/python/lib" > "$SITE/waveshare_epd.pth"
  "$DIR/.venv/bin/python" -c "import waveshare_epd.epd7in3e" && echo "driver OK"
fi

if [ ! -f "$DIR/config.toml" ]; then
  cp "$DIR/config.example.toml" "$DIR/config.toml"
  if [ "$PHOTOPAINTER" = 1 ]; then
    sed -i -e 's/^profile = "inkplate10_bw"/profile = "e6_7in3"/' -e 's/^driver = "http"/driver = "epd7in3e"/' "$DIR/config.toml"
  fi
  echo "==> created config.toml (edit it, then: sudo systemctl restart yaft)"
fi

if [ "$RTC" = 1 ]; then
  echo "==> real-time clock"
  grep -q "i2c-rtc,pcf85063a" /boot/firmware/config.txt || \
    echo "dtoverlay=i2c-rtc,pcf85063a" | sudo tee -a /boot/firmware/config.txt
  echo "   reboot to activate; the system keeps the RTC set once NTP has synced"
fi

if [ "$VOLATILE" = 1 ]; then
  echo "==> keep the journal in RAM"
  sudo mkdir -p /etc/systemd/journald.conf.d
  printf '[Journal]\nStorage=volatile\nRuntimeMaxUse=16M\n' | sudo tee /etc/systemd/journald.conf.d/yaft.conf >/dev/null
  sudo systemctl restart systemd-journald
fi

echo "==> systemd service"
sed -e "s|@USER@|$USER_NAME|g" -e "s|@DIR@|$DIR|g" "$DIR/deploy/yaft.service" | sudo tee /etc/systemd/system/yaft.service >/dev/null
sudo systemctl daemon-reload
sudo systemctl enable yaft
echo
echo "Done. Next:"
echo "  1. edit $DIR/config.toml (and secrets.toml for NOTAMs)"
echo "  2. copy map outlines from your computer:  scp -r cache/ pi@<host>:$DIR/   (or run: .venv/bin/python -m yaft prefetch)"
echo "  3. test once:  .venv/bin/python -m yaft render --out /tmp/test.png"
echo "  4. start:      sudo systemctl start yaft    logs: journalctl -u yaft -f"
if [ "$PHOTOPAINTER" = 0 ]; then
  echo "  5. check the frame at http://<this Pi>:8080/frame.png, then flash firmware/inkplate10"
fi
