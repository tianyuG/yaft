# yaft

Yet Another Flight Tracker: an ATC-style radar and airport information board on an
[Inkplate 10](https://www.crowdsupply.com/soldered/inkplate-10) (9.7" black-and-white
e-paper, 1200×825), fed over Wi-Fi by a Raspberry Pi Zero W.

![Simulated yaft frame for Inkplate 10: radar map of Roanoke (KROA) on the left; clock, weather, runways, METAR and NOTAMs on the right](docs/screenshot-kroa.png)

*Simulated frame, not a live capture: Roanoke (ROA/KROA) as yaft lays it out for the
Inkplate 10, rendered on a computer from the test fixtures (aircraft and weather recorded
from adsb.lol and the NWS on 7 Dec 2026, and made-up sample NOTAMs).*

![yaft running on an Inkplate 10 mounted on a pegboard, showing the radar map around Roanoke (KROA) with the clock, weather, runways and METAR on the right](docs/photo-inkplate10.jpg)

*yaft running on an Inkplate 10, photographed on 17 Dec 2026. That was before NOTAM
support was added, so the photo doesn't show any.*

- **Left:** a radar map of the airspace: range rings, compass, water, highways and runways,
  and every aircraft in range. Some get a full ATC-style datablock (callsign and type, route,
  then flight level, ▲/▼/= for climbing, descending or level, ground speed and heading); the rest get a short label.
- **Right:** the clock (with the zone offset, and the date and weather underneath), any weather alert,
  the airport, its runways, the METAR (raw and decoded) and a page of NOTAMs.

## Screens

`[config.display] profile` picks the panel and `orientation` the mounting:

| profile | panel | colours |
|---|---|---|
| `inkplate10_bw` (default) | Inkplate 10, 9.7" 1200×825, over Wi-Fi; clock updates every minute | black and white |
| `inkplate10_grey` | Inkplate 10, over Wi-Fi; full refreshes only | 8 greys |

Landscape puts the map on the left and the panel on the right. Portrait puts the map on top
and the panel underneath, in columns. Text scales with the panel's pixel density, and
the profile sets the colours. To try a profile without editing the config:

```bash
.venv/bin/python -m yaft render --fixtures --profile inkplate10_grey --orientation portrait -o out/grey.png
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

By default the screen joins its own `yaft-screen` network, run by the Pi's built-in Wi-Fi
as a virtual access point next to its home connection (the Pi is `10.42.0.1` there):

```bash
./deploy/hotspot-builtin.sh            # --status to check, --remove to undo
```

It prints the lines for `secrets.h` and comes back at every boot. Sharing one radio, the
screen network always uses your home Wi-Fi's channel, and doesn't start without home Wi-Fi.

If that proves flaky, run `./deploy/hotspot-builtin.sh --remove`, plug a USB Wi-Fi dongle
that supports access-point mode (e.g. RT5370) into the Pi through a micro-USB OTG adapter,
and run `./deploy/hotspot.sh`: the dongle then serves the same network on a channel away
from your home Wi-Fi. Or let the screen join your home Wi-Fi (give the Pi a reserved IP in
your router).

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
  updates keep the clock, aircraft and weather current in between.
- **Zoom and rotation.** Each aerodrome has a radius range and a cap on full labels. The map
  starts at the smallest radius (doubling from `min_radius`) holding `min_aircraft`. Every
  aircraft inside it is drawn, and up to `max_aircraft` get a full datablock, with priority
  for those that haven't had one yet. Once everyone in range has had one, the map zooms out a
  step; after `max_radius` it starts over.
- **Emergencies.** An aircraft squawking 7500/7600/7700 is always given a full datablock with
  an `EM` chip. Set `redraw_on_emergency = true` to also check between screen updates, every
  `poll_interval` seconds, and redraw early (still respecting `min_refresh`). It is off by
  default because it can double the requests to adsb.lol.
- **Earthquake override** (optional). When a strong recent quake is near an airport, the map
  switches to that airport for `override_minutes` and the alert box shows the magnitude,
  distance and USGS intensity.
- **NOTAMs.** As the FAA asks, yaft loads the full set of NOTAMs once a day into a small
  database in `cache/`, then asks only for what has changed, every
  `notam_interval` (60) minutes. It pauses in quiet hours and catches up afterwards.
- **Map outlines.** OpenStreetMap water, highways and runways are downloaded once per stop
  (`prefetch`), simplified per zoom level and cached. A stop with no outlines of its own
  reuses a nearby stop's, shifted to its centre.

## Data sources

| What | Source | Key needed? |
|---|---|---|
| Aircraft | [adsb.lol](https://adsb.lol) (readsb format; a local receiver works too) | optional (500 requests/day without one) |
| Routes | [adsbdb.com](https://www.adsbdb.com) | no |
| Airports, runways | [OurAirports](https://ourairports.com/data/) | no |
| Map outlines | [OpenStreetMap](https://www.openstreetmap.org/copyright) via Overpass, © OpenStreetMap contributors (ODbL) | no |
| Geocoding | US Census geocoder, OpenStreetMap Nominatim | no |
| Weather, alerts | US National Weather Service | no |
| METAR | aviationweather.gov | no |
| NOTAM | FAA NOTAM Management Service (NMS-API) | **yes**: free, on request from 7-AWA-NAIMES@faa.gov |
| Earthquakes | USGS real-time feed | no |

## Try it on a computer

```bash
python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'
.venv/bin/python -m yaft render --fixtures -n 3 -o out/demo.png   # offline, from recorded data
cp config.example.toml config.toml        # then edit it
.venv/bin/python -m yaft check-config
.venv/bin/python -m yaft notams KROA      # tests the FAA credentials, if you have any
.venv/bin/python -m yaft prefetch         # airport database + map outlines into cache/
.venv/bin/python -m yaft render -o out/live.png
.venv/bin/python -m yaft run              # serves frames at http://localhost:8080/frame.png
.venv/bin/python -m yaft run --display png  # or keeps redrawing out/yaft.png
.venv/bin/python -m pytest
```

The mono font (aircraft labels, METAR, NOTAM) is [Iosevka Term](https://github.com/be5invis/Iosevka),
bundled in `assets/fonts` as a subset (Latin-1, punctuation, €, arrows, box/block/shape characters)
under the SIL Open Font License (`assets/fonts/OFL-Iosevka.txt`).
Its zero is baked to the `cv10` 37 variant (CSS `font-feature-settings: "cv10" 37`) so it
can't be mistaken for an 8, with no need for OpenType support in Pillow; to change it, run
`scripts/freeze_font_feature.py` on fresh Iosevka Term files. To remake the subset:

```bash
pyftsubset IosevkaTerm-Regular.ttf --layout-features='*' --no-hinting --name-IDs='*' \
  --unicodes="U+0020-007E,U+00A0-00FF,U+2010-2027,U+2030-203A,U+20AC,U+2190-21FF,U+2500-25FF"
python scripts/freeze_font_feature.py cv10=37 IosevkaTerm-Regular.subset.ttf   # likewise for each style
```

Optional: `scripts/fetch_fonts.sh` downloads Inter for the sans text.
Without it, yaft uses DejaVu (Pi) or Arial (Mac).

## Install on the Pi

For a first install from a blank SD card, follow [INITIAL_SETUP.md](INITIAL_SETUP.md).
In short:

```bash
git clone <this repo> ~/yaft && cd ~/yaft
./deploy/install.sh --volatile-journal
./deploy/hotspot-builtin.sh               # the Inkplate's own network, on the built-in Wi-Fi
# ./deploy/hotspot.sh                     # backup: the same network on a USB dongle
```

Then edit `config.toml` (and `secrets.toml` for NOTAMs). Run `prefetch` on your computer and
copy `cache/` across, because Overpass downloads are slow from a Pi Zero. Start the service:

```bash
sudo systemctl start yaft
journalctl -u yaft -f
```

The recent log can also be read from any browser on the home network at
`http://yaft.local:8080/log` (`?q=aircraft` filters it), and `[config.log] file` writes a
rotating log file. Each failed request is logged with its HTTP status and what the server said.

## Layout

```
src/yaft/
  config.py          config.toml / secrets.toml → validated dataclasses
  zoom.py            radius rungs and full-label rotation
  scheduler.py       aerodrome rotation, overrides, NOTAM paging
  app.py             gathers each frame; poll + redraw loops
  providers/         one module per data source (all behind small interfaces)
  render/            map, datablocks, panel, icons, palette quantization
  display/           http (Inkplate) and png (simulator)
deploy/              install.sh, hotspot-builtin.sh, hotspot.sh, systemd unit
firmware/inkplate10/ Arduino sketch: fetch frames from yaft over Wi-Fi and show them
tests/fixtures/      recorded responses for offline renders and tests
```

## Not yet done

- **Emergency flight view:** jump to a full-screen view of an emergency aircraft.
- **FlightWall Mini mode:** direction arrows relative to `facing`, plus climb/level/descent shapes.
- **Remote control:** `POST /command` (`next`, `previous`, `refresh`) and the Inkplate touch pads work with the `http` driver.
  Still to do: jumping to a specific aerodrome, and USB.
- **FAA NAS Status:** airport delays and airline events.
- **Countries besides the US:** weather, alert and geocoding providers.

## Licence

yaft is licensed under the [Apache License 2.0](LICENSE). See [NOTICE](NOTICE).

- **Map data:** © OpenStreetMap contributors. The water, highway and runway outlines come
  from [OpenStreetMap](https://www.openstreetmap.org/copyright) and are available under the
  Open Database License (ODbL). The radar map carries the credit in its bottom-right corner;
  keep it if you change the layout. Outlines cached in `cache/` stay under the ODbL.
- **Fonts:** the bundled Iosevka Term files in `assets/fonts` are under the SIL Open Font
  License 1.1 (`assets/fonts/OFL-Iosevka.txt`), not the Apache License.
- **Aircraft data:** positions come from [adsb.lol](https://adsb.lol), available under the
  [ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/). The radar map credits it next
  to OpenStreetMap. yaft only shows the data and doesn't republish it.
- Other data sources (adsbdb, OurAirports, NWS, aviationweather.gov, FAA, USGS)
  have their own terms; check them before redistributing their data.
  
## 🤖 AI Disclaimer

This project uses AI-assisted development tools.

**Tools**

- Claude Code (Anthropic) · `claude-opus-5.6` · Mixed

### Contribution Profile

```
Phase                               Human│ AI
─────────────────────────────────────────┼───────────────
Requirements & Scope       85%   ████████│░░          15%
Architecture & Design      50%      █████│░░░░░       50%
Implementation             20%         ██│░░░░░░░░    80%
Testing                    20%         ██│░░░░░░░░    80%
Documentation              20%         ██│░░░░░░░░    80%
```

**Oversight**: Collaborative

Human and AI co-author decisions; human reviews all output.

### Process

Combination of inline suggestions, conversational assistance, and agentic tasks. Human maintained editorial control throughout.

### Accountability

The human author(s) are solely responsible for the content, accuracy, and fitness-for-purpose of this project.

---
*Last updated: 2026-12-21 · Generated with [ai-disclaimer](https://github.com/j23n/ai-disclaimer)*
