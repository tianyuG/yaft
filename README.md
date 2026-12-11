# yaft

Yet Another Flight Tracker: an ATC-style radar and airport information board on an
[Inkplate 10](https://www.crowdsupply.com/soldered/inkplate-10) (9.7" black-and-white
e-paper, 1200×825), fed over Wi-Fi by a Raspberry Pi Zero W. It also drives the
[Waveshare RPi Zero PhotoPainter](https://www.waveshare.com/wiki/RPi_Zero_PhotoPainter)
(7.3" E6 colour e-paper) directly, but that panel's 12 s full refresh makes it a slow clock.

![yaft on the Inkplate 10: radar map of Roanoke (KROA) on the left; clock, weather, runways, METAR and NOTAMs on the right](docs/screenshot-kroa.png)

*Roanoke (ROA/KROA) as the Inkplate 10 shows it, rendered by yaft from recorded
aircraft and weather data, with NOTAMs copied from FAA NOTAM Search.*

- **Left:** a radar map of the airspace: range rings, compass, water, highways and runways,
  and every aircraft in range. Some get a full ATC-style datablock (callsign and type, route,
  then flight level, ground speed and heading); the rest get a short label.
- **Right:** the clock (with the zone offset, and weather underneath), any weather alert,
  the airport, its runways, the METAR (raw and decoded) and a page of NOTAMs.

## Screens

`[config.display] profile` picks the panel and `orientation` the mounting:

| profile | panel | colours |
|---|---|---|
| `e6_7in3` | PhotoPainter 7.3" E6, 800×480 | black, white, red, yellow, green, blue |
| `grey16_10in3` | Waveshare 10.3" IT8951, 1872×1404 (PNG output only so far) | 16 greys |
| `inkplate10_bw` | Inkplate 10, 9.7" 1200×825, over Wi-Fi; clock updates every minute | black and white |
| `inkplate10_grey` | Inkplate 10, over Wi-Fi; full refreshes only | 8 greys |

Landscape puts the map on the left and the panel on the right. Portrait puts the map on top
and the panel underneath, in columns. Text scales with the panel's pixel density, and theme
colours not set in `[theme]` come from the panel's defaults. To try a profile without
editing the config:

```bash
.venv/bin/python -m yaft render --fixtures --profile grey16_10in3 --orientation portrait -o out/grey.png
```

## Inkplate 10 (Wi-Fi screen)

The Inkplate has its own ESP32, so yaft doesn't drive it directly. yaft runs on a Pi or any
always-on computer, serves each frame over HTTP, and the Inkplate fetches and shows it.
With `inkplate10_bw`, quick partial updates (about 0.6 s) refresh the clock, aircraft
positions and weather every `partial_interval` seconds. Full refreshes (about 1.6 s), which
also clear ghosting, follow each aerodrome's `refresh`.

1. Install yaft on the Pi (see below). The example config already uses
   `profile = "inkplate10_bw"` and `driver = "http"`. Check the frame at
   `http://<pi>:8080/frame.png`.
2. Install the Soldered Inkplate board package and library in the Arduino IDE. Pick the
   board entry that matches your Inkplate 10 revision.
3. Copy `firmware/inkplate10/secrets.example.h` to `secrets.h`, fill in your Wi-Fi details
   and yaft's URL, then flash `firmware/inkplate10/inkplate10.ino`.

The screen can join your home Wi-Fi (give the Pi a reserved IP in your router), or its own
network run by the Pi. For the latter, plug a USB Wi-Fi dongle that supports access-point
mode (e.g. RT5370) into the Pi through a micro-USB OTG adapter, then run:

```bash
./deploy/hotspot.sh
```

The Pi's built-in Wi-Fi stays on your home network and the dongle serves a `yaft-screen`
network, where the Pi is `10.42.0.1`. The script prints the lines for `secrets.h`, picks a
channel away from your home Wi-Fi and is safe to re-run; `--remove` undoes it.

The Inkplate's three touch pads send *previous*, *redraw now* and *next*. The same server
takes these commands from anything else on your network:

```bash
curl -X POST --data next http://<pi>:8080/command
```

Some early Inkplate 10s shipped without their MCP23017 expander chips. Check that one of
Soldered's own examples drives the screen before you flash yaft's sketch.

## How it works

- **Redraw cadence.** A full redraw, which moves labels, zoom and NOTAMs on, happens every
  `refresh` seconds (never less than `min_refresh`). Each redraw is timed to *finish* on the
  minute, and the clock shows the time at which it finishes. On the Inkplate, quick partial
  updates keep the clock, aircraft and weather current in between. The PhotoPainter has no
  partial refresh: every update is a ~12 s full-screen flash, and Waveshare recommends at
  least 3 minutes between them.
- **Zoom and rotation.** Each aerodrome has a radius range and a cap on full labels. The map
  starts at the smallest radius (doubling from `min_radius`) holding `min_aircraft`. Every
  aircraft inside it is drawn, and up to `max_aircraft` get a full datablock, with priority
  for those that haven't had one yet. Once everyone in range has had one, the map zooms out a
  step; after `max_radius` it starts over.
- **Emergencies.** Between redraws, aircraft are checked every `poll_interval` seconds.
  A 7500/7600/7700 squawk triggers an early redraw (still respecting `min_refresh`), and the
  aircraft is always given a red full datablock with an `EM` chip.
- **Earthquake override** (optional). When a strong recent quake is near an airport, the map
  switches to that airport for `override_minutes` and the alert box shows the magnitude,
  distance and USGS intensity.
- **Map outlines.** OpenStreetMap water, highways and runways are downloaded once per stop
  (`prefetch`), simplified per zoom level and cached. A stop with no outlines of its own
  reuses a nearby stop's, shifted to its centre.

## Data sources

| What | Source | Key needed? |
|---|---|---|
| Aircraft | [adsb.lol](https://adsb.lol) (readsb format; a local receiver works too) | no |
| Routes | [adsbdb.com](https://www.adsbdb.com) | no |
| Airports, runways | [OurAirports](https://ourairports.com/data/) | no |
| Map outlines | OpenStreetMap via Overpass | no |
| Geocoding | US Census geocoder, OpenStreetMap Nominatim | no |
| Weather, alerts | US National Weather Service | no |
| METAR | aviationweather.gov | no |
| NOTAM | FAA NOTAM API | **yes**: free from [api.faa.gov](https://api.faa.gov) |
| Earthquakes | USGS real-time feed | no |

## Try it on a computer

```bash
python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'
.venv/bin/python -m yaft render --fixtures -n 3 -o out/demo.png   # offline, from recorded data
cp config.example.toml config.toml        # then edit it
.venv/bin/python -m yaft check-config
.venv/bin/python -m yaft prefetch         # airport database + map outlines into cache/
.venv/bin/python -m yaft render -o out/live.png
.venv/bin/python -m yaft run              # serves frames at http://localhost:8080/frame.png
.venv/bin/python -m yaft run --display png  # or keeps redrawing out/yaft.png
.venv/bin/python -m pytest
```

Optional: `scripts/fetch_fonts.sh` downloads B612 Mono (Airbus's cockpit display font) and Inter.
Without them, yaft uses DejaVu (Pi) or Arial/Menlo (Mac).

## Install on the Pi

For a first install from a blank SD card, follow [INITIAL_SETUP.md](INITIAL_SETUP.md).
In short:

```bash
git clone <this repo> ~/yaft && cd ~/yaft
./deploy/install.sh --volatile-journal
./deploy/hotspot.sh                       # optional: the Inkplate's own network on a USB dongle
./deploy/hotspot-builtin.sh               # or: the same without a dongle (experimental)
```

For a PhotoPainter instead, use `./deploy/install.sh --photopainter --volatile-journal`
(add `--rtc` to enable its real-time clock). That installs Waveshare's driver and sets the
E6 profile in `config.toml`.

Then edit `config.toml` (and `secrets.toml` for NOTAMs). Run `prefetch` on your computer and
copy `cache/` across, because Overpass downloads are slow from a Pi Zero. Start the service:

```bash
sudo systemctl start yaft
journalctl -u yaft -f
```

## Layout

```
src/yaft/
  config.py          config.toml / secrets.toml → validated dataclasses
  zoom.py            radius rungs and full-label rotation
  scheduler.py       aerodrome rotation, overrides, NOTAM paging
  app.py             gathers each frame; poll + redraw loops
  providers/         one module per data source (all behind small interfaces)
  render/            map, datablocks, panel, icons, palette quantization
  display/           http (Inkplate), png (simulator) and epd7in3e (PhotoPainter)
deploy/              install.sh, hotspot.sh, hotspot-builtin.sh, systemd unit
firmware/inkplate10/ Arduino sketch: fetch frames from yaft over Wi-Fi and show them
tests/fixtures/      recorded responses for offline renders and tests
```

## Not yet done

- **Emergency flight view:** jump to a full-screen view of an emergency aircraft.
- **FlightWall Mini mode:** direction arrows relative to `facing`, plus climb/level/descent shapes.
- **Remote control:** `POST /command` (`next`, `previous`, `refresh`) and the Inkplate touch pads work with the `http` driver.
  Still to do: jumping to a specific aerodrome, and USB.
- **FAA NAS Status:** airport delays and airline events.
- **10.3" IT8951 driver:** with partial refresh, so the clock can update every minute
  without a full-screen flash.
- **Countries besides the US:** weather, alert and geocoding providers.
