# yaft

Yet Another Flight Tracker: an ATC-style radar and airport information board for the
[Waveshare RPi Zero PhotoPainter](https://www.waveshare.com/wiki/RPi_Zero_PhotoPainter)
(7.3" E6 / Spectra 6 colour e-paper, 800×480) on a Raspberry Pi Zero W.

```
┌──────────────────────────────┬──────────────────┐
│                              │ 20:24        Z-5 │  clock box (turns red/yellow on alerts)
│   radar map of the airspace  │ ☾ H 55° L 28° 11kt│
│   - range rings, compass     ├──────────────────┤
│   - water, highways, runways │ ALERT (if any)   │
│   - aircraft with ATC-style  │ ROA/KROA Roanoke…│
│     datablocks:              │ METAR …          │
│       DAL1214 [A321]         │ NOTAM …          │
│       RIC–ATL                │                  │
│       350▲452 247            │           2 of 5 │
│ ROA/KROA                     │                  │
└──────────────────────────────┴──────────────────┘
```

## Screens

`[config.display] profile` picks the panel and `orientation` the mounting:

| profile | panel | colours |
|---|---|---|
| `e6_7in3` | PhotoPainter 7.3" E6, 800×480 | black, white, red, yellow, green, blue |
| `grey16_10in3` | Waveshare 10.3" IT8951, 1872×1404 (PNG output only so far) | 16 greys |

Landscape puts the map on the left and the panel on the right. Portrait puts the map on top
and the panel underneath, in columns. Text scales with the panel's pixel density, and theme
colours not set in `[theme]` come from the panel's defaults. To try a profile without
editing the config:

```bash
.venv/bin/python -m yaft render --fixtures --profile grey16_10in3 --orientation portrait -o out/grey.png
```

## How it works

- **Redraw cadence.** The panel has no partial refresh: every update is a ~12 s full-screen
  flash, and Waveshare recommends at least 3 minutes between refreshes. yaft redraws every
  `refresh` seconds (never less than `min_refresh`). Each redraw is timed to *finish* on the
  minute, and the clock shows the time at which it finishes.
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
.venv/bin/python -m yaft run              # keeps redrawing out/yaft.png
.venv/bin/python -m pytest
```

Optional: `scripts/fetch_fonts.sh` downloads B612 Mono (Airbus's cockpit display font) and Inter.
Without them, yaft uses DejaVu (Pi) or Arial/Menlo (Mac).

## Install on the Pi

```bash
git clone <this repo> ~/yaft && cd ~/yaft
./deploy/install.sh --volatile-journal    # add --rtc to enable the board's real-time clock
```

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
  display/           png (simulator) and epd7in3e (PhotoPainter)
deploy/              install.sh, systemd unit
tests/fixtures/      recorded responses for offline renders and tests
```

## Not yet done

- **Emergency flight view:** jump to a full-screen view of an emergency aircraft.
- **FlightWall Mini mode:** direction arrows relative to `facing`, plus climb/level/descent shapes.
- **Remote control:** next/specific aerodrome over USB or the network, for example from an
  ESP32 touch remote. Commands already go through `App.commands`, so a remote only needs to
  feed that queue.
- **FAA NAS Status:** airport delays and airline events.
- **10.3" IT8951 driver:** with partial refresh, so the clock can update every minute
  without a full-screen flash.
- **Countries besides the US:** weather, alert and geocoding providers.
