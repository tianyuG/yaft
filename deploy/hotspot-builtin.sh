#!/usr/bin/env bash
# Give the Inkplate its own Wi-Fi network WITHOUT a USB dongle: a virtual access point on
# the Pi's built-in Wi-Fi, running alongside the Pi's connection to your home network.
#
#   ./deploy/hotspot-builtin.sh                     # SSID "yaft-screen", password kept or made up
#   ./deploy/hotspot-builtin.sh --ssid NAME --password PASS
#   ./deploy/hotspot-builtin.sh --status            # show what's running
#   ./deploy/hotspot-builtin.sh --remove            # undo everything, back to plain home Wi-Fi
#
# Why an access point and not an ad-hoc (IBSS) network: the Inkplate's ESP32 can't join
# ad-hoc networks, only access points. The Pi's Broadcom chip can run one station
# (home Wi-Fi) and one access point at once, on a second, virtual interface (uap0).
#
# The catch: one radio means one channel. The screen network always sits on whatever
# channel your home Wi-Fi uses, and follows it when the router changes channel (the screen
# drops off for a few seconds and rejoins). With no home Wi-Fi, the screen network doesn't
# start. If that's too flaky, use deploy/hotspot.sh with a dongle instead.
#
# Works on the Pi Zero W and Zero 2 W (not the plain Zero, which has no Wi-Fi), on
# Raspberry Pi OS Bookworm or later (NetworkManager). Run as your normal user; it uses sudo.
#
# Emergency off switch: if the Pi stops reaching home Wi-Fi after this, put the SD card in
# a computer and create an empty file named "yaft-no-vap" on the boot partition. The access
# point then stays off at every boot until you delete that file (or run --remove).
set -euo pipefail

NAME="yaft-vap"          # NetworkManager connection name
VIF="uap0"               # the virtual access-point interface
ADDR="10.42.0.1"
SSID="yaft-screen"
PASS=""
ACTION="install"

HELPER=/usr/local/sbin/yaft-vap
UNIT=/etc/systemd/system/yaft-vap.service
DISPATCH=/etc/NetworkManager/dispatcher.d/90-yaft-vap

while [ $# -gt 0 ]; do
  case "$1" in
    --ssid) SSID="$2"; shift ;;
    --password) PASS="$2"; shift ;;
    --remove) ACTION="remove" ;;
    --status) ACTION="status" ;;
    -h|--help) sed -n '2,24p' "$0"; exit 0 ;;
    *) echo "unknown option $1" >&2; exit 2 ;;
  esac
  shift
done

die() { echo "error: $*" >&2; exit 1; }

command -v nmcli >/dev/null || die "NetworkManager (nmcli) not found; this needs Raspberry Pi OS Bookworm or later.
On Bullseye or older (dhcpcd + wpa_supplicant), reinstall with a current Raspberry Pi OS Lite."

# ---------------------------------------------------------------------------------------
if [ "$ACTION" = "remove" ]; then
  echo "==> remove the screen network from the built-in Wi-Fi"
  sudo nmcli connection delete "$NAME" >/dev/null 2>&1 && echo "   deleted connection $NAME" || true
  sudo rm -f "$DISPATCH"
  if [ -f "$UNIT" ]; then
    sudo systemctl disable --now yaft-vap.service >/dev/null 2>&1 || true
    sudo rm -f "$UNIT"
    sudo systemctl daemon-reload
  fi
  [ -e "/sys/class/net/$VIF" ] && sudo iw dev "$VIF" del 2>/dev/null || true
  sudo rm -f "$HELPER"
  echo "Done. The built-in Wi-Fi is back to just your home network."
  exit 0
fi

if [ "$ACTION" = "status" ]; then
  nmcli device status
  echo
  for dev in /sys/class/net/*; do
    [ -e "$dev/phy80211" ] || continue
    iw dev "$(basename "$dev")" info | sed -n '1p;/type/p;/channel/p'
  done
  echo
  nmcli -f GENERAL.STATE,802-11-wireless.ssid,802-11-wireless.channel connection show "$NAME" 2>/dev/null \
    || echo "$NAME isn't set up"
  if [ -e "/sys/class/net/$VIF" ]; then
    echo; echo "Devices on the screen network:"; iw dev "$VIF" station dump | grep -E '^Station|signal:' || echo "   none yet"
  fi
  exit 0
fi

# ---------------------------------------------------------------------------------------
if nmcli -t -f NAME connection show | grep -qx "yaft-hotspot"; then
  die "the dongle hotspot (yaft-hotspot) is set up; both use $ADDR. Run ./deploy/hotspot.sh --remove first"
fi

echo "==> packages"
sudo apt-get install -y iw dnsmasq-base >/dev/null

echo "==> find the built-in Wi-Fi"
ONBOARD=""
for dev in /sys/class/net/*; do
  [ -e "$dev/phy80211" ] || continue
  iface="$(basename "$dev")"
  [ "$iface" = "$VIF" ] && continue
  driver="$(basename "$(readlink -f "$dev/device/driver")")"
  if [ "$driver" = "brcmfmac" ]; then ONBOARD="$iface"; break; fi
done
[ -n "$ONBOARD" ] || die "couldn't find the Pi's built-in Wi-Fi (brcmfmac). A plain Pi Zero has no Wi-Fi."
PHY="$(cat "/sys/class/net/$ONBOARD/phy80211/name")"
MODEL="$(tr -d '\0' </proc/device-tree/model 2>/dev/null || echo unknown)"
echo "   $MODEL: $ONBOARD on $PHY"

# The chip must list a combination with a station and an access point together, e.g.
#   * #{ managed } <= 1, #{ AP } <= 1, ... total <= 2, #channels <= 1
if ! iw phy "$PHY" info | sed -n '/valid interface combinations/,/^[[:space:]]*[A-Z]/p' \
     | grep -q 'managed.*AP\|AP.*managed'; then
  die "this Wi-Fi firmware doesn't offer a station and an access point at once; use deploy/hotspot.sh with a dongle"
fi

HOME_CH="$(iw dev "$ONBOARD" info | awk '/channel/{print $2; exit}')"
[ -n "$HOME_CH" ] || die "$ONBOARD isn't connected to your home Wi-Fi. Connect it first; the screen network shares its channel"
[ "$HOME_CH" -le 14 ] || die "home Wi-Fi is on 5 GHz channel $HOME_CH; the Inkplate only does 2.4 GHz"
echo "   home Wi-Fi is on channel $HOME_CH; the screen network will use the same one"

echo "==> keep home Wi-Fi on $ONBOARD"
# A home Wi-Fi profile that isn't tied to an interface could try to use uap0.
while IFS=: read -r con type; do
  [ "$type" = "802-11-wireless" ] || continue
  [ "$con" = "$NAME" ] && continue
  [ "$(nmcli -g 802-11-wireless.mode connection show "$con")" = "ap" ] && continue
  if [ -z "$(nmcli -g connection.interface-name connection show "$con")" ]; then
    sudo nmcli connection modify "$con" connection.interface-name "$ONBOARD"
    echo "   \"$con\" now only uses $ONBOARD"
  fi
done < <(nmcli -t -f NAME,TYPE connection show)

echo "==> create the virtual interface $VIF at every boot"
sudo tee "$HELPER" >/dev/null <<EOF
#!/bin/sh
# Installed by yaft deploy/hotspot-builtin.sh. Adds or removes $VIF, an access-point
# interface that shares $ONBOARD's radio.
PATH=/usr/local/sbin:/usr/sbin:/usr/bin:/sbin:/bin
PARENT=$ONBOARD
VIF=$VIF
case "\$1" in
  add)
    [ -e /sys/class/net/\$VIF ] && exit 0
    iw dev \$PARENT interface add \$VIF type __ap || exit 1
    # Give it its own (locally administered) MAC, so the two interfaces don't clash.
    mac=\$(cat /sys/class/net/\$PARENT/address)
    first=\$(printf '%02x' \$(( 0x\${mac%%:*} | 0x02 )))
    new="\$first:\${mac#*:}"
    if [ "\$new" = "\$mac" ]; then
      last=\$(printf '%02x' \$(( 0x\${mac##*:} ^ 0x01 )))
      new="\${mac%:*}:\$last"
    fi
    ip link set \$VIF address "\$new"
    ;;
  del)
    iw dev \$VIF del 2>/dev/null || true
    ;;
esac
EOF
sudo chmod 755 "$HELPER"

sudo tee "$UNIT" >/dev/null <<EOF
[Unit]
Description=yaft: virtual access-point interface $VIF on the built-in Wi-Fi
Wants=sys-subsystem-net-devices-$ONBOARD.device
After=sys-subsystem-net-devices-$ONBOARD.device
Before=NetworkManager.service

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=$HELPER add
ExecStop=$HELPER del

[Install]
WantedBy=multi-user.target
EOF
sudo systemctl daemon-reload
sudo systemctl enable --now yaft-vap.service >/dev/null

echo "==> start the screen network once home Wi-Fi is up"
# The access point must come up after the home connection and on its channel; starting it
# first can stop the Pi joining home Wi-Fi. So it doesn't autoconnect: this NetworkManager
# hook starts it each time home Wi-Fi connects, and moves it if the channel changed.
sudo tee "$DISPATCH" >/dev/null <<EOF
#!/bin/sh
# Installed by yaft deploy/hotspot-builtin.sh.
PATH=/usr/local/sbin:/usr/sbin:/usr/bin:/sbin:/bin
[ "\$1" = "$ONBOARD" ] || exit 0
[ "\$2" = "up" ] || exit 0
for f in /boot/firmware/yaft-no-vap /boot/yaft-no-vap; do
  [ -e "\$f" ] && { logger -t yaft-vap "\$f exists; leaving the screen network off"; exit 0; }
done
# Power saving on the shared radio makes the screen's requests slow and patchy.
iw dev $ONBOARD set power_save off 2>/dev/null
ch=\$(iw dev $ONBOARD info | awk '/channel/{print \$2; exit}')
[ -n "\$ch" ] || exit 0
if [ "\$ch" -gt 14 ]; then
  logger -t yaft-vap "home Wi-Fi is on 5 GHz channel \$ch; the screen only does 2.4 GHz"
  exit 0
fi
[ -e /sys/class/net/$VIF ] || $HELPER add
cur=\$(nmcli -g 802-11-wireless.channel connection show $NAME 2>/dev/null) || exit 0
active=\$(nmcli -g GENERAL.STATE connection show $NAME 2>/dev/null)
if [ "\$cur" != "\$ch" ]; then
  logger -t yaft-vap "home Wi-Fi moved to channel \$ch; moving the screen network"
  nmcli connection modify $NAME 802-11-wireless.channel "\$ch"
  active=""
fi
[ -n "\$active" ] || nmcli -w 0 connection up $NAME >/dev/null 2>&1
exit 0
EOF
sudo chown root:root "$DISPATCH"
sudo chmod 755 "$DISPATCH"

for _ in $(seq 1 20); do
  nmcli -t -f DEVICE device status | grep -qx "$VIF" && break
  sleep 0.5
done
nmcli -t -f DEVICE device status | grep -qx "$VIF" || die "NetworkManager doesn't see $VIF; check: journalctl -u yaft-vap -u NetworkManager"
sudo nmcli device set "$VIF" managed yes

if [ -z "$PASS" ]; then
  for con in "$NAME" yaft-hotspot; do
    PASS="$(sudo nmcli -s -g 802-11-wireless-security.psk connection show "$con" 2>/dev/null || true)"
    [ -n "$PASS" ] && break
  done
fi
[ -n "$PASS" ] || PASS="$(LC_ALL=C tr -dc 'A-Za-z0-9' </dev/urandom | head -c 16)"
[ "${#PASS}" -ge 8 ] || die "the password must be at least 8 characters"

echo "==> create the screen network"
echo "   (if you're connected over Wi-Fi, SSH may freeze for a few seconds here)"
sudo nmcli connection delete "$NAME" >/dev/null 2>&1 || true
sudo nmcli connection add type wifi con-name "$NAME" ifname "$VIF" autoconnect no ssid "$SSID" \
  802-11-wireless.mode ap 802-11-wireless.band bg 802-11-wireless.channel "$HOME_CH" \
  802-11-wireless.cloned-mac-address preserve 802-11-wireless.powersave 2 \
  wifi-sec.key-mgmt wpa-psk wifi-sec.proto rsn wifi-sec.pairwise ccmp wifi-sec.group ccmp \
  wifi-sec.pmf disable wifi-sec.psk "$PASS" \
  ipv4.method shared ipv4.addresses "$ADDR/24" ipv6.method disabled >/dev/null
sudo iw dev "$ONBOARD" set power_save off 2>/dev/null || true
sudo nmcli -w 30 connection up "$NAME" >/dev/null \
  || die "the access point didn't start. See: journalctl -u NetworkManager -n 50. Undo with --remove"

sleep 3
if [ "$(iw dev "$ONBOARD" info | awk '/channel/{print $2; exit}')" = "" ]; then
  echo
  echo "warning: $ONBOARD lost home Wi-Fi when the access point started. Wait a minute; if it"
  echo "doesn't come back, run: $0 --remove" >&2
fi

echo
echo "Screen network \"$SSID\" is up on $VIF (channel $HOME_CH, same as home Wi-Fi); the Pi is $ADDR."
echo "It comes back by itself after every reboot, once home Wi-Fi connects."
echo "Put these in firmware/inkplate10/secrets.h:"
echo
echo "  #define WIFI_SSID \"$SSID\""
echo "  #define WIFI_PASS \"$PASS\""
echo "  #define YAFT_URL  \"http://$ADDR:8080\""
echo
echo "Keep http_bind = \"0.0.0.0\" in config.toml so yaft answers on both networks."
echo "Check: $0 --status"
