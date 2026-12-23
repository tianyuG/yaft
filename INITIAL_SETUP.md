# Initial setup: Raspberry Pi Zero W + Inkplate 10

This walks through a first install from scratch. The Pi runs yaft, fetches the flight,
weather and NOTAM data, and draws each frame. The Inkplate 10 fetches those frames over
Wi-Fi and shows them. Allow an hour or so; most of it is waiting for installs.

```
 home Wi-Fi ── Pi Zero W (built-in Wi-Fi)     runs yaft, serves http://<pi>:8080
                  └─ same radio ─ "yaft-screen" network ─ Inkplate 10
```

By default the Pi's built-in Wi-Fi runs the screen's own network next to its home
connection, so no extra hardware is needed. If that proves flaky, a USB Wi-Fi dongle can run
the screen network instead, or the Inkplate can join your home Wi-Fi (step 5).

## What you need

- Raspberry Pi Zero W, a microSD card (8 GB or more) and a micro-USB power supply
- Inkplate 10 and a USB-C cable (for flashing it, and for power afterwards)
- Only if the built-in hotspot doesn't work out (step 5): a USB Wi-Fi dongle that supports
  access-point mode (e.g. RT5370, MT7610U or MT7612U) and a micro-USB OTG adapter
- Optional: a mini-HDMI to HDMI adapter, to watch the Pi boot if it doesn't show up on the
  network
- Your Mac, with this repository and Python 3.11 or newer
- Optional: free FAA NMS-API credentials, on request from 7-AWA-NAIMES@faa.gov, for
  the NOTAM section (it hides itself without them)

## 1. Put Raspberry Pi OS on the SD card

1. Install [Raspberry Pi Imager](https://www.raspberrypi.com/software/) on your Mac.
2. Choose:
   - **Device:** Raspberry Pi Zero
   - **OS:** Raspberry Pi OS (other) → **Raspberry Pi OS Lite (32-bit)**. The Zero W can
     only run 32-bit, and yaft needs no desktop.
   - **Storage:** your SD card
3. When asked about OS customisation, choose **Edit settings** and set:
   - **Hostname:** `yaft` (the Pi will then be `yaft.local` on your network)
   - **Username and password:** your choice. These steps assume the user `pi`.
   - **Wireless LAN:** your home network. The Zero W only does 2.4 GHz.
   - **Locale:** your time zone. yaft's clock and `Z-4` offset come from it.
   - **Services:** enable SSH, ideally with your Mac's public key.
4. Write the card, put it in the Pi and power it on. The first boot takes a few minutes.
5. From the Mac:

   ```bash
   ssh pi@yaft.local
   ```

   If that doesn't connect after five minutes, plug in a screen through the mini-HDMI
   adapter to see what the Pi is doing, or look for it in your router's device list.

**Reserve the Pi's IP address** in your router while you're there. It isn't needed with the
hotspot, but it makes the Pi easy to find, and it's needed if the Inkplate uses home Wi-Fi.

## 2. Install yaft on the Pi

Get the code onto the Pi. If the repository is public:

```bash
git clone https://github.com/tianyuG/yaft.git ~/yaft
```

If it's private, copy it from your Mac instead (run this on the Mac, in the repository):

```bash
rsync -a --exclude .venv --exclude out --exclude cache ./ pi@yaft.local:~/yaft/
```

Then, on the Pi:

```bash
cd ~/yaft
./deploy/install.sh --volatile-journal
```

This installs the system packages and a Python environment and enables the `yaft` service,
which doesn't start yet. `--volatile-journal` keeps system logs in RAM to spare the SD
card. It takes a while on a Zero (15–30 minutes).

## 3. Write the config on your Mac and copy it across

Preparing the config on the Mac is quicker: the map-outline downloads are slow from a Pi
Zero, and you can preview the result.

```bash
cd ~/Documents/repos/yaft
cp config.example.toml config.toml
cp secrets.example.toml secrets.toml
```

Edit `config.toml`. Every setting has a comment above it. The ones to look at first:

| Setting | What to set |
|---|---|
| `location` (or `latitude` / `longitude`) | where you are, for weather and alerts |
| `contact` | an email or website; the weather and map services ask for one |
| `facing`, `map_up` | which way the screen faces, and whether the map rotates to match |
| `clock_24h`, `units_temp`, `units_wind` | how the clock and weather read |
| `[config.display] orientation`, `flip` | how the Inkplate is mounted |
| `[aerodromes]` | the airports to cycle through, and `show_home_airspace` |

Leave `profile = "inkplate10_bw"` and `driver = "http"`. If you have FAA credentials or an
adsb.lol API key, put them in `secrets.toml`. adsb.lol allows 500 requests a
day without a key and 1,000 with a free one. yaft asks once per screen update, 1,440 a day at the default `partial_interval = 60`, and
slows down by itself to stay within the allowance.

Check it, download the airport database and map outlines, and render a preview:

```bash
.venv/bin/python -m yaft check-config
.venv/bin/python -m yaft prefetch
.venv/bin/python -m yaft render -o out/preview.png -n 3
```

Open `out/preview-1.png` to `-3.png`, three successive frames. When you're happy, copy everything to the Pi:

```bash
rsync -a config.toml secrets.toml cache pi@yaft.local:~/yaft/
```

Run `prefetch` and this copy again whenever you add an aerodrome.

## 4. Start yaft and check the frame

On the Pi:

```bash
cd ~/yaft
.venv/bin/python -m yaft check-config
sudo systemctl start yaft
journalctl -u yaft -f
```

Within a minute or two the log shows `serving frames on http://0.0.0.0:8080/frame.png` and
the first redraw. Open **http://yaft.local:8080/frame.png** on your Mac: that's exactly what
the Inkplate will show. Press Ctrl-C to stop following the log; yaft keeps running, and the
service starts at every boot.

## 5. Give the Inkplate a network

**Default: the Pi's own hotspot on its built-in Wi-Fi.** The Pi's built-in Wi-Fi can run a
second, virtual access point next to its home connection. On the Pi:

```bash
cd ~/yaft
./deploy/hotspot-builtin.sh
```

It checks the Wi-Fi chip can do this, creates a `yaft-screen` network where the Pi is
`10.42.0.1`, and prints three lines for the Inkplate's `secrets.h`. Save them. It comes back
by itself at every boot, once home Wi-Fi connects. Check it with:

```bash
./deploy/hotspot-builtin.sh --status
```

One radio means one channel, so the screen network always uses your home Wi-Fi's channel
and follows it when the router moves (the screen drops off for a few seconds and rejoins).
It doesn't start without home Wi-Fi, and home Wi-Fi must be on 2.4 GHz. (An ad-hoc network
won't do: the Inkplate's ESP32 can't join one.)

If the Pi loses home Wi-Fi after this and you can't reach it, put the SD card in your Mac
and create an empty file named `yaft-no-vap` on the boot partition. The screen network then
stays off until you delete that file or run `./deploy/hotspot-builtin.sh --remove`.

**Backup: a hotspot on a USB dongle.** If the screen keeps dropping off, or the script says
the chip can't run an access point, give the screen network its own radio. Remove the
built-in hotspot first (both use `10.42.0.1`):

```bash
./deploy/hotspot-builtin.sh --remove
```

Plug the dongle into the Pi's USB data port (the one marked USB, not PWR) through the OTG
adapter, then on the Pi:

```bash
cd ~/yaft
./deploy/hotspot.sh
```

It checks the dongle can run an access point, keeps your home Wi-Fi on the built-in radio,
creates a `yaft-screen` network on a channel away from your home Wi-Fi and prints three
lines for the Inkplate's `secrets.h`. To keep the Inkplate as it is, give it the password
the built-in hotspot used: `./deploy/hotspot.sh --password <that password>`. Check that the
dongle shows as connected:

```bash
nmcli device status
```

If the script says the dongle doesn't support access-point mode, try another dongle or use
home Wi-Fi.

**Or: home Wi-Fi.** Use your home network's name and password in `secrets.h`, and
`http://<the Pi's reserved IP>:8080` as the URL.

## 6. Set up the Inkplate

### Arduino IDE

1. Install [Arduino IDE](https://www.arduino.cc/en/software) 2.0 or newer.
2. In **Settings → Additional boards manager URLs**, add:

   ```
   https://github.com/SolderedElectronics/Inkplate-Board-Definitions-for-Arduino-IDE/raw/refs/heads/main/package_Inkplate_Boards_index.json
   ```

3. In **Boards Manager**, search for `Inkplate Boards` and install it (tested with 4.0.0).
4. In **Library Manager**, search for `InkplateLibrary` and install Soldered's Inkplate
   library (tested with 11.2.3).
5. Connect the Inkplate by USB-C and press its power button. A Mac needs no extra driver.
6. In **Tools → Board → Inkplate Boards**, pick the board that matches the PCB colour:
   - blue PCB (the original e-radionica / Crowd Supply board): **e-radionica Inkplate 10**
   - purple PCB (newer Soldered board): **Soldered Inkplate 10**
7. In **Tools → Port**, pick the Inkplate's USB serial port.

### Check the screen first

Your board was made without some of its expander chips, so confirm it can drive its screen
before flashing yaft. Open one of the library's examples (**File → Examples → Inkplate →
Basic**) and upload it. If you see its drawing, the screen works.

If the upload succeeds but the screen stays blank or garbled, try the other board entry in
step 6.

### Flash yaft's sketch

1. In the repository, copy `firmware/inkplate10/secrets.example.h` to
   `firmware/inkplate10/secrets.h` and fill in the three lines from step 5.
   `secrets.h` is kept out of git.
2. Open `firmware/inkplate10/inkplate10.ino` in the Arduino IDE and upload it.
3. The screen shows `yaft / connecting to Wi-Fi...` and then, within seconds, the current
   frame.

The sketch compiles against InkplateLibrary 11.2.3 for both board entries. If a later
library release renames something, the error names the line; the touch-pad reads
(`padDown` near the top of the sketch) are the likeliest place.

## 7. Try the touch pads

The three pads on the front send:

| Pad | Action |
|---|---|
| 1 | previous aerodrome |
| 2 | redraw now |
| 3 | next aerodrome |

The Inkplate library only offers the pads on the **e-radionica Inkplate 10** board entry.
Built for **Soldered Inkplate 10**, the sketch leaves them out and the `curl` commands below
are the way to switch aerodromes.

The new frame appears within about 10 seconds. Which pad is physically where hasn't been
checked: if the order feels wrong, swap the `PAD_PREVIOUS` / `PAD_REFRESH` / `PAD_NEXT`
defines near the top of the sketch and upload it again. The same
commands work from the Mac:

```bash
curl -X POST --data next http://yaft.local:8080/command
```

## Troubleshooting

| What you see | What to check |
|---|---|
| Inkplate: "No Wi-Fi" | `WIFI_SSID` / `WIFI_PASS` in `secrets.h`. For the hotspot, run `./deploy/hotspot-builtin.sh --status` (or `nmcli device status` with a dongle) on the Pi. The ESP32 only does 2.4 GHz. |
| Inkplate stays on "connecting" or never shows a frame | `YAFT_URL` in `secrets.h`; whether `/frame.png` opens from the Mac; whether the service is running (`systemctl status yaft`) |
| Inkplate: "Wrong frame size" | `[config.display] profile` must be `inkplate10_bw` or `inkplate10_grey` |
| Clock shows `--:--` | The Pi hasn't set its clock over the network yet. Check `timedatectl`. |
| No NOTAM section | No FAA credentials in `secrets.toml` |
| "NOTAMs unavailable" | Run `.venv/bin/python -m yaft notams KROA`, which prints what the FAA's server said. If it says the server refused the client_id and client_secret, check them and `url` in `secrets.toml`: staging and production have separate credentials. If it says the daily limit is reached, yaft has stopped asking until 00:00 UTC; look for the cause at **http://yaft.local:8080/log?q=notam**. |
| "NOTAMs in a few minutes" | Normal after the first start, while yaft loads the day's full set of NOTAMs: about 10 minutes, because the FAA's production server allows one request every 3 minutes. |
| Map has no water or roads | Run `prefetch` on the Mac and copy `cache/` across again |
| Map says "0 ac" and "(old data)" | The aircraft feed isn't answering. Open **http://yaft.local:8080/log?q=aircraft** on the Mac: each failed request is logged with the HTTP status and what the server said. A `429` means the adsb.lol daily allowance (500 without a key, 1,000 with a free one) is used up; it refills at 00:00 UTC. With a key, check that nothing else is using it. `401` with "invalid api key" means the `api_key` in `secrets.toml` is wrong or was revoked. |
| Anything else | **http://yaft.local:8080/log** (the last 1,000 log lines), or `journalctl -u yaft -f` on the Pi. For a log file that survives restarts, set `[config.log] file`. To see the Inkplate's own log, open the Arduino IDE's Serial Monitor at 115200 baud. |

To change the config later, edit `~/yaft/config.toml` on the Pi (or on the Mac and copy it
across), then run `sudo systemctl restart yaft`.
