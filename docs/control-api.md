# yaft control API (for ymas)

Status: **draft spec, not implemented**. Version: `v1`.

ymas (yaft management and augmentation system, [tianyuG/ymas](https://github.com/tianyuG/ymas))
is a handheld controller, a Miyoo Mini Plus on the home Wi-Fi. This document
describes the small HTTP API that yaft on the Pi Zero W exposes so that ymas can:

1. search for any airport and show it on the screen for a while, even if it is
   not in `config.toml`, then go back to the normal rotation;
2. switch the map view (today's top-down radar; later a side view by flight
   level);
3. learn which airport is on screen, so that ymas can pick ATC audio for it;
4. do what the Inkplate's touch pads already do (next, previous, refresh).

Audio itself never passes through yaft. The Pi Zero has neither the CPU nor a
speaker to spare, and ymas has both. yaft only says *where* the screen is
looking; ymas decides which audio feed matches.

## 1. How it fits into yaft today

| Today | Where |
| --- | --- |
| One `ThreadingHTTPServer` (stdlib) on `http_bind:http_port` (default `0.0.0.0:8080`) serves `/frame.json`, `/frame.bin`, `/frame.png`, `/log` and `POST /command` | `src/yaft/display/http.py` |
| HTTP handler threads never touch app state: `POST /command` puts a string on `App.commands` (a `queue.Queue`) | `display/http.py`, `app.py` |
| The main loop wakes every 0.5 s, drains the queue, then decides when to redraw. Manual commands redraw after at least 10 s on `inkplate10_bw` (`manual_floor`) | `App.run` |
| What is on screen is a `Stop` (`aerodrome`, `home`, `earthquake`). The `Scheduler` rotates through configured stops and has one *override* slot with an expiry, used by earthquakes | `scheduler.py` |
| Every airport in the OurAirports index is already in memory (`AirportDB.airports`, `AirportDB.find`) | `providers/airports.py` |
| Map outlines (`basemap`) come from Overpass and are cached per stop key. Building one takes seconds to minutes (Overpass timeout is 200 s) | `providers/basemap.py` |
| The map is drawn by `render_map` (top-down radar) inside `render` | `render/screen.py`, `render/radar.py` |

The Pi joins the home Wi-Fi on `wlan0` and runs its own access point `uap0`
(10.42.0.1/24) for the Inkplate (see `deploy/hotspot-builtin.sh`). Because the
server binds `0.0.0.0`, ymas on the home network reaches it at the Pi's `wlan0`
address, and the Inkplate keeps using 10.42.0.1.

The API is added to **the same server and port**. No new process, no new
dependency, nothing that has to be installed on the Pi.

## 2. Design rules

- **Stdlib only.** Same `http.server`, `json`, `threading`. No framework.
- **Handlers stay dumb.** A write request is validated, turned into a small
  command object, and put on `App.commands`. Only the main loop changes the
  scheduler or the view. This keeps today's single-writer model and needs no
  new locks around rendering.
- **State is published, not computed per request.** After each command and
  each redraw the main loop publishes a small immutable `status` dict under the
  display's existing lock. `GET` handlers copy it. A status request costs
  microseconds.
- **Small JSON.** Every response is a few hundred bytes, except search results
  (capped by `limit`).
- **Bounded concurrency.** At most 4 long-poll waiters at a time; a fifth gets
  `503` and should fall back to plain polling.
- **Existing endpoints don't change.** `/frame.*` and `POST /command` stay as
  they are, so current Inkplate firmware keeps working.

## 3. Conventions

- Base path: `/api/v1`. A breaking change gets `/api/v2`; `v1` stays until
  ymas has moved.
- Request and response bodies are JSON (`Content-Type: application/json`),
  UTF-8. Request bodies are capped at 1 KiB.
- Times are ISO 8601 in UTC (`2026-12-13T22:50:19Z`). Durations are seconds.
- Distances are in NM in the API, whatever `radius_unit` the screen uses; ymas
  converts for display if it wants to.
- Airport codes are case-insensitive on input and upper case on output.
- Errors:

  ```json
  { "error": { "code": "not_found", "message": "no airport KXYZ" } }
  ```

  | HTTP | `code` | When |
  | --- | --- | --- |
  | 400 | `bad_request` | malformed JSON, missing or invalid field |
  | 401 | `unauthorized` | a token is configured and was missing or wrong (section 9) |
  | 404 | `not_found` | unknown path, airport or view |
  | 409 | `unavailable` | the view exists but isn't implemented yet |
  | 503 | `busy` | too many long-poll waiters |

- Write requests answer `202 Accepted` with the status as it will be once the
  main loop has taken the command (`pending: true`), because the main loop may
  take up to 0.5 s to pick it up and the screen redraws later still.

## 4. Status

### `GET /api/v1/status`

What is on screen and what will happen next. ymas polls this, or long-polls it.

```json
{
  "api": 1,
  "yaft": "0.1.0",
  "rev": 1734,
  "pending": false,
  "stop": {
    "kind": "temporary",
    "key": "TMP:KJFK",
    "airport": {
      "ident": "KJFK", "icao": "KJFK", "iata": "JFK",
      "name": "John F Kennedy International Airport",
      "municipality": "New York", "country": "US",
      "type": "large_airport", "lat": 40.6398, "lon": -73.7789
    },
    "entered_at": "2026-12-13T22:41:02Z",
    "until": "2026-12-13T22:56:02Z",
    "in_config": false,
    "atc": []
  },
  "view": "radar",
  "radius_nm": 20,
  "rotation": { "index": 0, "count": 3, "keys": ["KROA", "KLYH", "HOME"] },
  "frame": { "id": 412, "drawn_at": "2026-12-13T22:49:40Z", "next_full_at": "2026-12-13T22:52:00Z" },
  "basemap": "ready",
  "quiet": { "until": null, "asleep": false, "awake_until": null }
}
```

- `stop.kind`: `aerodrome` | `home` | `earthquake` | `temporary` (new, section 5).
- `stop.airport` is `null` only for `home` when no airport is near. For
  `home`, it is the nearest large or medium airport, which is what the right
  panel already shows.
- `stop.until` is set for `earthquake` and `temporary`, `null` otherwise.
- `stop.atc` lists the ATC audio sources configured for this airport
  (section 8), in config order, as `[{"title": …, "url": …}]`. Empty when
  there are none, including for temporary stops of airports not in the config.
- `rev` goes up by one whenever anything in this document changes (except the
  `frame` timestamps on partial updates, which would wake ymas every minute for
  nothing).
- `basemap`: `ready` | `building` | `none` (section 5.3).
- `quiet.until` is the end of quiet hours, or `null` outside them.
  `quiet.asleep` is `true` while yaft sleeps through them: it shows "Quiet
  hour: press a key to wake up", fetches nothing and draws nothing, and the
  rest of the status is the last state before it fell asleep.
  `quiet.awake_until` is set while a key press keeps it awake (for
  `[config.quiet_hours] wake_minutes`). Wake it with the `wake` command
  (section 7).

### Long poll: `GET /api/v1/status?since=<rev>&wait=<seconds>`

Returns at once if `rev` differs from `since`; otherwise holds the request
until it changes or `wait` (max 30) passes, then returns the current status
(same `rev` means nothing changed). Implemented with one
`threading.Condition` that the main loop notifies when it publishes. Waiting
threads cost no CPU.

This is how ymas notices changes it didn't make: the rotation moving on, an
earthquake override, someone pressing a touch pad on the Inkplate. It should
retune the ATC audio when `stop.airport.ident` changes.

## 5. Showing an airport that isn't in the config

### 5.1 Search: `GET /api/v1/airports?prefix=<p>&limit=<n>`

Built for the D-pad entry ymas plans (up and down cycle a character, left and
right move between characters, as on the XrossMediaBar). Every step of that
entry is one request, so the answer also tells ymas which characters can come
next, and the letter wheel can skip the ones that lead nowhere.

```
GET /api/v1/airports?prefix=KR&limit=8
```

```json
{
  "prefix": "KR",
  "next_chars": "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789",
  "total": 61,
  "results": [
    { "ident": "KRDU", "icao": "KRDU", "iata": "RDU", "name": "Raleigh Durham International Airport",
      "municipality": "Raleigh/Durham", "country": "US", "type": "large_airport",
      "lat": 35.8776, "lon": -78.7875, "distance_nm": 120.4, "in_config": false }
  ]
}
```

- `prefix` matches the start of `icao`, `iata` or `ident` (so `JF` finds
  JFK by IATA and `KJF` finds it by ICAO). 1 to 7 characters, `A-Z0-9-`.
- `next_chars`: characters `c` (in `A-Z`, then `0-9`, then `-`) for which
  `prefix + c` matches at least one airport. Empty when the prefix is a whole
  code and nothing longer exists.
- Results are sorted by an exact code match first, then airport size
  (`Airport.rank`: large, medium, small...), then distance from home.
  `limit` defaults to 10, max 50.
- `distance_nm` is from yaft's home location.
- `type=` (optional, comma-separated) narrows by OurAirports type, e.g.
  `type=large_airport,medium_airport`.

Cost on the Pi: the index already in memory is a few tens of thousands of
rows. At start-up yaft builds a sorted list of `(code, airport)` pairs once
(one entry per non-empty `icao`, `iata`, `ident`). A prefix query is two
`bisect` calls for the range, plus one pass over that range for `next_chars`
and ranking. One- and two-character prefixes, which have the widest ranges,
are cached the first time they are asked for. This keeps every request well
under the 0.5 s loop tick.

### `GET /api/v1/airports/<code>`

One airport by ICAO, IATA or local ident (the same lookup as `AirportDB.find`,
which prefers the bigger airport when codes collide), with its runways:

```json
{ "ident": "KJFK", "icao": "KJFK", "iata": "JFK", "name": "...", "...": "...",
  "runways": [{ "name": "04L/22R", "length_ft": 12079, "surface": "ASPH-CONC", "lighted": true }],
  "basemap": "none", "in_config": false }
```

### 5.2 Show it: `PUT /api/v1/temporary`

```json
{ "ident": "KJFK", "duration_s": 900, "max_radius_nm": 40, "min_radius_nm": 10 }
```

- Only `ident` is required. `duration_s` defaults to 900 (15 min), range 60 to
  14400. Radii default to the first watched aerodrome's (or `[aerodromes.home]`
  if none), the same way earthquake overrides pick theirs.
- The main loop builds a `Stop("TMP:<ident>", "temporary", ...)` with that
  airport and calls `Scheduler.start_override(stop, now + duration_s, now)`.
  Nothing is written to `config.toml`.
- If the airport is already a configured stop, yaft jumps to that stop
  instead (no override, `in_config: true`), so its cached basemap and normal
  timing are used.
- Answer: `202` with the status (`pending: true`). The screen redraws after
  the usual manual floor (10 s on `inkplate10_bw`, `min_refresh` on panels
  without partial updates).
- Sending `PUT` again while a temporary stop is up replaces it (another
  airport, or the same one to reset its timer).

### `DELETE /api/v1/temporary`

Ends the temporary stop now and returns to the rotation where it left off.
`404` if no temporary stop is showing. When `until` passes, yaft does the same
thing by itself (the existing `Scheduler.tick` path). `POST /api/v1/command`
`next`/`previous` also end it, as they already end earthquake overrides.

### Earthquakes vs temporary stops

There is one override slot. An earthquake that qualifies while a temporary
stop is showing replaces it: it is rare, it is time-critical, and it is the
reason that slot exists. ymas sees `stop.kind` turn to `earthquake` through
the long poll and can offer to show the temporary airport again afterwards. A
temporary stop requested during an earthquake override replaces the
earthquake, because someone asked for it in person.

### 5.3 Map outlines for an unconfigured airport

Configured stops have their outlines prefetched. A temporary airport usually
doesn't, and building outlines on the Pi means an Overpass query that can take
minutes. So:

- The first frame is drawn at once with no outlines (rings, aircraft and the
  panel only), and `basemap` reads `building`.
- A single background thread builds the outlines. When they are ready, the
  next full redraw uses them and `basemap` turns `ready`. Only one build runs
  at a time; a new temporary airport cancels the wait for the old one (the old
  build still finishes and is cached).
- Temporary outlines go in `cache/basemap/tmp/`, keeping the 20 most recently
  used (they are typically tens of KB each), so trying the same airport again
  is instant.
- If the build fails, `basemap` reads `none` and the screen carries on without
  outlines.

## 6. Map views

### `GET /api/v1/views`

```json
{
  "current": "radar",
  "views": [
    { "id": "radar", "name": "Radar (top-down)", "available": true },
    { "id": "profile", "name": "Side view by flight level", "available": false }
  ]
}
```

### `PUT /api/v1/view`

```json
{ "view": "profile" }
```

`202` with the status, `404` for an unknown id, `409 unavailable` for a view
that is listed but not built yet. The view applies to every stop until it is
changed again, and lasts until yaft restarts (a `default_view` setting in
`[config.display]` can come later if it's wanted).

Implementation shape: `render()` today calls `render_map(data.map, st, size)`.
That becomes a small registry, `VIEWS = {"radar": render_map, ...}`, and the
app passes the current view id. Each view gets the same `MapData`, which
already carries what a side view needs (`Aircraft.altitude_ft`,
`vertical_rate_fpm`, `distance_nm`, track), so a new view is a new renderer and
not a change to the data path. The right-hand panel doesn't change between
views.

Ideas for `profile`, to be specced on their own when it's built: horizontal
axis is distance from the airport along a chosen bearing (or along the
runway's centreline), vertical axis is flight level with the airport's
elevation as the floor, the same datablocks as the radar, and an altitude cap
that follows the zoom radius.

## 7. Commands the touch pads already send

### `POST /api/v1/command`

```json
{ "command": "next" }
```

`next`, `previous`, `refresh` and `wake`, exactly as `POST /command` with a
plain-text body. The old endpoint stays for the Inkplate firmware. Answers
`202` with the status.

While yaft is asleep in quiet hours, any command only wakes it (for
`wake_minutes`) and does nothing else, the same as a touch pad. `wake` while
awake does nothing. `PUT /api/v1/temporary` and `PUT /api/v1/view` also wake
it first. Until this API exists, ymas can wake yaft with
`POST /command` and the body `wake`, which works today.

## 8. ATC audio: what yaft provides

ymas plays ATC audio through its speaker and 3.5 mm jack. LiveATC has no API,
and its terms forbid linking to its streams directly or fetching them other
than from a browser without its permission, so neither yaft nor ymas has a
built-in feed directory. Instead, the user lists the channels they want for
each aerodrome in `config.toml`, and yaft passes them on:

```toml
[[aerodromes.watch]]
identifier = "KROA"

[[aerodromes.watch.atc]]
title = "KROA Tower"
url = "http://raspberrypi.local:8000/kroa_twr"

[[aerodromes.watch.atc]]
title = "KROA App/Dep #2"
url = "http://raspberrypi.local:8000/kroa_app2"
```

- `title` is the channel name ymas shows; `url` is any http(s) stream or
  playlist (`.pls`, `.m3u`), such as the user's own RTLSDR-Airband Icecast
  server. yaft checks only that both are set and that the URL is http(s); it
  never opens the URL.
- yaft reports the list for the airport on screen as `stop.atc` in the status
  (section 4). ymas shows it as a channel picker and plays the chosen URL.
- ymas follows `stop.airport.ident` through the long poll and retunes when it
  changes. It may also offer "stay on this feed" so that audio doesn't jump on
  every rotation step; that is ymas's choice and needs nothing from yaft.
- For `home` and `earthquake` stops, `stop.atc` is the list of the watched
  aerodrome with the same ident as `stop.airport`, if there is one.

Possible later extension, not part of `v1`: `GET /api/v1/airports/<code>/frequencies`
backed by OurAirports' `airport-frequencies.csv` (about 1 MB, refreshed like
the runway list), which would give ymas tower, ground and ATIS frequencies to
label channels with, even for airports with no configured source.

## 9. Security on the home network

The threat model is a home LAN: other people's phones and visitors' laptops,
not the internet. Do not port-forward 8080 on the router.

- **Reading stays open**, like `/frame.png` today: status, search, views.
- **Writing can need a token.** A new optional secret:

  ```toml
  # secrets.toml
  control_token = "a-long-random-string"
  ```

  When it is set, every `PUT`, `DELETE` and `POST` under `/api/v1` needs
  `Authorization: Bearer <control_token>`; otherwise `401`. Compared with
  `hmac.compare_digest`. When it is not set, writes are open, which is how
  `POST /command` works today. `check-config` warns when `http_bind` is
  `0.0.0.0` and no token is set.
- The old `POST /command` stays tokenless for clients on the Inkplate's
  hotspot subnet (10.42.0.0/24), so the firmware needs no change. From any
  other address it follows the same token rule as the API.
- **No TLS.** A certificate on a Pi Zero for a LAN-only, low-value control
  channel costs more than it protects; the token stops casual misuse, not a
  determined attacker who already has access to the LAN. This is the same
  trade-off most home devices make.
- Request bodies are capped (1 KiB), codes are validated against
  `[A-Z0-9-]{1,7}`, durations and radii are range-checked, and the long-poll
  cap limits how many threads a misbehaving client can hold.

## 10. Finding the Pi

- ymas keeps `yaft_url` in its own config (e.g. `http://192.168.1.40:8080`).
  A DHCP reservation on the router for the Pi keeps that stable.
- Optionally, `deploy/install.sh` adds an Avahi service file advertising
  `_yaft._tcp` on port 8080, so ymas can find it by mDNS (`yaft.local`) if its
  OS has a resolver. Raspberry Pi OS already runs `avahi-daemon`. Whether the
  ymas OS can resolve mDNS is a ymas question; the fixed URL always works.

## 11. Example session (curl)

```sh
YAFT=http://yaft.local:8080
TOKEN="Authorization: Bearer $(cat ~/.yaft-token)"

curl -s "$YAFT/api/v1/status"
curl -s "$YAFT/api/v1/airports?prefix=KJ&limit=5"
curl -s -X PUT -H "$TOKEN" -d '{"ident":"KJFK","duration_s":600}' "$YAFT/api/v1/temporary"
curl -s "$YAFT/api/v1/status?since=1734&wait=30"   # returns when the stop changes
curl -s -X PUT -H "$TOKEN" -d '{"view":"radar"}' "$YAFT/api/v1/view"
curl -s -X DELETE -H "$TOKEN" "$YAFT/api/v1/temporary"
```

## 12. Build order

1. Published status + `GET /api/v1/status` (with long poll). Useful on its own
   for ymas's audio follow mode.
2. Airport search and lookup.
3. Temporary stops (`kind: temporary`, override, background basemap).
4. `POST /api/v1/command` and the token.
5. View registry with `radar` only, then `profile` as its own piece of work.

Each step comes with tests next to `tests/test_http_display.py`, driving the
server on an ephemeral port as the existing tests do.

## 13. Open questions

- Should the chosen view persist across restarts (a `default_view` setting, or
  a small state file)?
- Does ymas want a smaller preview image (for example `/frame.png?w=640`) to
  show on its 640×480 screen? Scaling on the Pi costs a little CPU per request;
  ymas can also scale the full PNG itself.
- Frequencies endpoint (section 8): only if configured titles turn out not to be enough.
