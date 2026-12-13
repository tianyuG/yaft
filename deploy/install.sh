#!/usr/bin/env bash
# Install yaft on a Raspberry Pi (Raspberry Pi OS Bookworm, Pi Zero W / Zero 2 W).
#
#   ./deploy/install.sh                     # install + enable the service (serves frames to an Inkplate 10)
#   ./deploy/install.sh --volatile-journal  # also keep system logs in RAM (fewer SD-card writes)
#
# For the Inkplate's own Wi-Fi network, run deploy/hotspot-builtin.sh afterwards
# (or deploy/hotspot.sh with a USB dongle).
#
# Run from the repository folder as your normal user (it uses sudo where needed).
set -euo pipefail

DIR="$(cd "$(dirname "$0")/.." && pwd)"
USER_NAME="$(id -un)"
VOLATILE=0
for arg in "$@"; do
  case "$arg" in
    --volatile-journal) VOLATILE=1 ;;
    *) echo "unknown option $arg" >&2; exit 2 ;;
  esac
done

echo "==> system packages"
sudo apt-get update
sudo apt-get install -y python3-venv python3-dev python3-pil fonts-dejavu-core git

echo "==> Python environment"
# --system-site-packages reuses the Pi's pre-built Pillow (building it on a Zero is slow).
python3 -m venv --system-site-packages "$DIR/.venv"
"$DIR/.venv/bin/pip" install --upgrade pip
"$DIR/.venv/bin/pip" install -e "$DIR"

if [ ! -f "$DIR/config.toml" ]; then
  cp "$DIR/config.example.toml" "$DIR/config.toml"
  echo "==> created config.toml (edit it, then: sudo systemctl restart yaft)"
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
echo "  5. check the frame at http://<this Pi>:8080/frame.png, then flash firmware/inkplate10"
