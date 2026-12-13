#!/usr/bin/env bash
# Give the Inkplate its own Wi-Fi network, served by a USB Wi-Fi dongle on the Pi.
# This is the backup to deploy/hotspot-builtin.sh (no dongle), for when sharing the built-in
# radio proves flaky. Run ./deploy/hotspot-builtin.sh --remove first.
#
# The Pi's built-in Wi-Fi stays on your home network (for flight, weather and NOTAM data);
# the dongle runs a small access point that only the screen joins. The Pi is 10.42.0.1 on
# that network and hands out addresses to whatever joins it.
#
#   ./deploy/hotspot.sh                         # SSID "yaft-screen", random password, channel picked for you
#   ./deploy/hotspot.sh --ssid NAME --password PASS --channel 6
#   ./deploy/hotspot.sh --remove                # delete the hotspot again
#
# Safe to re-run: it replaces its own hotspot and keeps the password unless you give a new one.
# Needs Raspberry Pi OS Bookworm or later (NetworkManager). Run as your normal user; it uses sudo.
#
# The dongle must support access-point ("AP") mode in Linux. Known good: Ralink/MediaTek
# RT5370 (2.4 GHz) and MT7610U / MT7612U. Many cheap Realtek dongles don't do AP mode well.
set -euo pipefail

NAME="yaft-hotspot"   # NetworkManager connection name
ADDR="10.42.0.1"
SSID="yaft-screen"
PASS=""
CHANNEL=""
REMOVE=0

while [ $# -gt 0 ]; do
  case "$1" in
    --ssid) SSID="$2"; shift ;;
    --password) PASS="$2"; shift ;;
    --channel) CHANNEL="$2"; shift ;;
    --remove) REMOVE=1 ;;
    -h|--help) sed -n '2,19p' "$0"; exit 0 ;;
    *) echo "unknown option $1" >&2; exit 2 ;;
  esac
  shift
done

die() { echo "error: $*" >&2; exit 1; }

command -v nmcli >/dev/null || die "NetworkManager (nmcli) not found; this needs Raspberry Pi OS Bookworm or later"

if [ "$REMOVE" = 1 ]; then
  sudo nmcli connection delete "$NAME" 2>/dev/null && echo "removed $NAME" || echo "no $NAME to remove"
  exit 0
fi

if nmcli -t -f NAME connection show | grep -qx "yaft-vap"; then
  die "the built-in hotspot (yaft-vap) is set up; both use $ADDR. Run ./deploy/hotspot-builtin.sh --remove first"
fi

echo "==> packages"
# iw checks the dongle can be an access point; dnsmasq-base gives NetworkManager its DHCP server.
sudo apt-get install -y iw dnsmasq-base >/dev/null

echo "==> find the Wi-Fi interfaces"
ONBOARD=""
DONGLE=""
for dev in /sys/class/net/*; do
  [ -d "$dev/wireless" ] || [ -e "$dev/phy80211" ] || continue
  iface="$(basename "$dev")"
  driver="$(basename "$(readlink -f "$dev/device/driver")")"
  if [ "$driver" = "brcmfmac" ]; then
    ONBOARD="$iface"   # the Pi's built-in Broadcom Wi-Fi
  else
    DONGLE="$iface"
    DONGLE_DRIVER="$driver"
  fi
done
[ -n "$ONBOARD" ] || die "couldn't find the Pi's built-in Wi-Fi (brcmfmac)"
[ -n "$DONGLE" ] || die "no USB Wi-Fi dongle found; plug it in (through a micro-USB OTG adapter on a Zero) and re-run"
echo "   built-in: $ONBOARD    dongle: $DONGLE ($DONGLE_DRIVER)"

PHY="$(cat "/sys/class/net/$DONGLE/phy80211/name")"
if ! iw phy "$PHY" info | grep -q '^[[:space:]]*\* AP$'; then
  die "the dongle's driver ($DONGLE_DRIVER) doesn't offer access-point mode; try another dongle (e.g. RT5370)"
fi

echo "==> keep home Wi-Fi on the built-in radio"
# A home Wi-Fi profile that isn't tied to an interface could grab the dongle instead.
# Tie each one to the built-in radio so the two never swap.
while IFS=: read -r con type; do
  [ "$type" = "802-11-wireless" ] || continue
  [ "$con" = "$NAME" ] && continue
  mode="$(nmcli -g 802-11-wireless.mode connection show "$con")"
  [ "$mode" = "ap" ] && continue
  bound="$(nmcli -g connection.interface-name connection show "$con")"
  if [ -z "$bound" ]; then
    sudo nmcli connection modify "$con" connection.interface-name "$ONBOARD"
    echo "   \"$con\" now only uses $ONBOARD"
  fi
done < <(nmcli -t -f NAME,TYPE connection show)

if [ -z "$CHANNEL" ]; then
  # Use one of the non-overlapping 2.4 GHz channels (1, 6, 11), as far from home Wi-Fi as possible.
  HOME_CH="$(nmcli -t -f IN-USE,CHAN device wifi list ifname "$ONBOARD" --rescan no 2>/dev/null | awk -F: '$1=="*"{print $2; exit}')"
  if [ -z "$HOME_CH" ] || [ "$HOME_CH" -gt 14 ]; then CHANNEL=6
  elif [ "$HOME_CH" -le 6 ]; then CHANNEL=11
  else CHANNEL=1
  fi
  echo "==> home Wi-Fi is on channel ${HOME_CH:-?}; the hotspot will use channel $CHANNEL"
fi

if [ -z "$PASS" ]; then
  PASS="$(sudo nmcli -s -g 802-11-wireless-security.psk connection show "$NAME" 2>/dev/null || true)"
fi
if [ -z "$PASS" ]; then
  PASS="$(LC_ALL=C tr -dc 'A-Za-z0-9' </dev/urandom | head -c 16)"
fi
[ "${#PASS}" -ge 8 ] || die "the password must be at least 8 characters"

echo "==> create the hotspot"
sudo nmcli connection delete "$NAME" >/dev/null 2>&1 || true
sudo nmcli connection add type wifi con-name "$NAME" ifname "$DONGLE" autoconnect yes ssid "$SSID" \
  802-11-wireless.mode ap 802-11-wireless.band bg 802-11-wireless.channel "$CHANNEL" \
  wifi-sec.key-mgmt wpa-psk wifi-sec.proto rsn wifi-sec.pairwise ccmp wifi-sec.group ccmp \
  wifi-sec.psk "$PASS" \
  ipv4.method shared ipv4.addresses "$ADDR/24" ipv6.method disabled >/dev/null
# Stop the dongle saving power between packets; it makes the screen's polls slow and patchy.
sudo nmcli connection modify "$NAME" 802-11-wireless.powersave 2
sudo nmcli connection up "$NAME" >/dev/null

echo
echo "Hotspot \"$SSID\" is up on $DONGLE (channel $CHANNEL); the Pi is $ADDR on it."
echo "It starts by itself at boot. Put these in firmware/inkplate10/secrets.h:"
echo
echo "  #define WIFI_SSID \"$SSID\""
echo "  #define WIFI_PASS \"$PASS\""
echo "  #define YAFT_URL  \"http://$ADDR:8080\""
echo
echo "Keep http_bind = \"0.0.0.0\" in config.toml so yaft answers on both networks."
echo "Check: nmcli device status    (the dongle should show as connected to $NAME)"
