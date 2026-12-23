"""Gathers data for each frame and runs the poll/redraw loops."""

from __future__ import annotations

import datetime as dt
import logging
import math
import queue
import time
from dataclasses import replace
from pathlib import Path

from PIL import Image

from . import geo
from .config import FACINGS, SEVERITIES, Config, StopSettings
from .display.base import Display
from .providers import basemap as basemap_mod
from .providers.aircraft import Aircraft, AircraftSource
from .providers.airports import AirportDB
from .providers.earthquake import USGS, find_trigger
from .providers.geocode import geocode
from .providers.http import Http, RateLimited
from .providers.metar import MetarSource
from .providers.notam import NotamDB, NotReady, fixture_db
from .providers.notam_sync import DailyLimit, NotamSync
from .providers.routes import Routes, infer_from_airport
from .providers.weather import NWS, Alert
from .render.model import MapData, PanelData, ScreenData
from .render.screen import render, render_quiet, to_native
from .scheduler import Scheduler, Stop
from .quiet import parse_hhmm, window_end
from .timefmt import time_synced, zulu_offset
from .zoom import Target

log = logging.getLogger(__name__)


class App:
    def __init__(self, cfg: Config, http: Http, *, cache_dir: Path | None = None, offline: bool = False,
                 clock=None):
        """`offline` (fixture mode): never download or write caches. `clock` returns the
        current aware datetime (for deterministic renders)."""
        self.cfg = cfg
        self.http = http
        self.offline = offline
        self.cache_dir = cache_dir or cfg.cache_dir
        self.clock = clock or (lambda: dt.datetime.now().astimezone())
        self.awake_until: dt.datetime | None = None  # a pad press during quiet hours wakes yaft until then
        g = cfg.config
        unit = cfg.aerodromes.radius_unit

        if g.latitude is not None:
            self.home = (g.latitude, g.longitude)
            self.home_label = g.location or f"{g.latitude:.3f}, {g.longitude:.3f}"
        else:
            place = geocode(g.location, http, None if offline else self.cache_dir)
            self.home = (place.lat, place.lon)
            self.home_label = g.location
        log.info("home location %.4f, %.4f", *self.home)

        self.airports = AirportDB.load(self.cache_dir, None if offline else http,
                                       runway_max_age_s=g.runway_refresh_days * 86400)
        if self.airports.runways_csv is None:
            log.warning("no runway data in %s/ourairports; the RUNWAYS section is hidden until "
                        "`python -m yaft prefetch` downloads it", self.cache_dir)
        self.aircraft = AircraftSource(http, g.aircraft.url, cfg.secrets.aircraft_api_key,
                                       g.aircraft.daily_limit, None if offline else cfg.aircraft_count_file)
        self.routes = Routes(http) if g.aircraft.routes else None
        self.weather = NWS(http, *self.home)
        self.metar = MetarSource(http)
        s = cfg.secrets
        self.notams: NotamDB | None = None  # what is shown
        self.notam_sync: NotamSync | None = None  # what keeps it current
        if s.has_faa and offline:
            self.notams = fixture_db(http.dir / "notams.json")
        elif s.has_faa:
            # Its own Http, because it works on another thread.
            self.notam_sync = NotamSync(Http(contact=g.contact), s.faa_url, s.faa_client_id, s.faa_client_secret,
                                        cfg.notam_db_file, interval=g.notam_interval,
                                        limit=DailyLimit(g.notam_daily_limit, cfg.notam_count_file))
            self.notams = NotamDB(cfg.notam_db_file)
        self.usgs = USGS(http, g.earthquake.min_magnitude) if g.earthquake.enabled else None
        self.up_deg = 0.0 if g.map_up == "north" else (FACINGS[g.facing] + 180) % 360
        self._time_ok = False
        self._basemaps: dict[str, basemap_mod.Basemap | None] = {}
        self._handled_quakes: set[str] = set()
        self._known_emergencies: set[str] = set()
        self.commands: queue.Queue[str] = queue.Queue()

        stops: list[Stop] = []
        for w in cfg.aerodromes.watch:
            ap = self.airports.find(w.identifier)
            if ap is None:
                log.error("aerodrome %s not found in the airport database; skipping it", w.identifier)
                continue
            stops.append(Stop(ap.icao or ap.ident, "aerodrome", ap.lat, ap.lon, w,
                              geo.to_nm(w.max_radius, unit), geo.to_nm(w.min_radius, unit), airport=ap))
        if cfg.aerodromes.show_home_airspace:
            h = cfg.aerodromes.home
            stops.append(Stop("HOME", "home", self.home[0], self.home[1], h, geo.to_nm(h.max_radius, unit),
                              geo.to_nm(h.min_radius, unit), airport=self.airports.nearest(*self.home)))
        if not stops:
            raise RuntimeError("none of the configured aerodromes could be found")
        self.scheduler = Scheduler(stops, time.monotonic())

    # ------------------------------------------------------------------ quiet hours

    def quiet_end(self) -> dt.datetime | None:
        """End of the current quiet window, or None outside quiet hours."""
        qh = self.cfg.config.quiet_hours
        if not qh.enabled:
            return None
        return window_end(self.clock(), parse_hhmm(qh.start), parse_hhmm(qh.end))

    def asleep(self) -> bool:
        """In quiet hours and not woken: fetch nothing, draw nothing."""
        if self.quiet_end() is None:
            return False
        return self.awake_until is None or self.clock() >= self.awake_until

    def wake(self) -> dt.datetime:
        """Wake for `wake_minutes` (never past the end of quiet hours, which wakes anyway)."""
        self.awake_until = self.clock() + dt.timedelta(minutes=self.cfg.config.quiet_hours.wake_minutes)
        log.info("woken until %s", f"{self.awake_until:%H:%M}")
        return self.awake_until

    # ------------------------------------------------------------------ data

    def basemap_for(self, stop: Stop) -> basemap_mod.Basemap | None:
        if stop.key in self._basemaps:
            return self._basemaps[stop.key]
        bm = basemap_mod.load(self.cache_dir, stop.key, stop.lat, stop.lon)
        if bm is None and self.offline:
            bm = basemap_mod.load(self.cache_dir, stop.key, stop.lat, stop.lon, stop.max_radius_nm)
        if bm is None and not self.offline:
            log.warning("no map outlines cached for %s; downloading now (run `prefetch` to avoid this)", stop.key)
            try:
                data = basemap_mod.build(stop.key, stop.lat, stop.lon, stop.min_radius_nm, stop.max_radius_nm,
                                         self.http, self.airports, stop.airport.ident if stop.airport else None)
                basemap_mod.save(self.cache_dir, data)
                bm = basemap_mod.load(self.cache_dir, stop.key, stop.lat, stop.lon)
            except Exception as e:  # noqa: BLE001
                log.warning("map outlines for %s: %s", stop.key, e)
                bm = basemap_mod.load(self.cache_dir, stop.key, stop.lat, stop.lon, stop.max_radius_nm)
        self._basemaps[stop.key] = bm
        return bm

    def prefetch(self) -> list[Path]:
        written = []
        for stop in self.scheduler.stops:
            data = basemap_mod.build(stop.key, stop.lat, stop.lon, stop.min_radius_nm, stop.max_radius_nm,
                                     self.http, self.airports, stop.airport.ident if stop.airport else None)
            written.append(basemap_mod.save(self.cache_dir, data))
            self._basemaps.pop(stop.key, None)
        return written

    def _fetch_aircraft(self, stop: Stop) -> tuple[list[Aircraft], bool]:
        try:
            # Emergency checks, partial updates and redraws share one fetch per poll
            # interval, so requests are never closer together than that (adsb.lol meters them).
            ttl = max(5, self.cfg.config.aircraft.poll_interval - 2)
            return self.aircraft.fetch(stop.lat, stop.lon, stop.max_radius_nm, ttl=ttl)
        except RateLimited as e:
            log.debug("aircraft: %s", e)
            return [], True
        except Exception as e:  # noqa: BLE001
            log.warning("aircraft: %s", e)
            return [], True

    def _alerts(self) -> list[Alert]:
        try:
            alerts = self.weather.alerts()
        except Exception as e:  # noqa: BLE001
            log.warning("alerts: %s", e)
            return []
        floor = SEVERITIES.index(self.cfg.config.alert_min_severity) + 1
        return [a for a in alerts if a.rank >= floor]

    def gather(self, clock_time: dt.datetime | None, advance: bool = True) -> ScreenData:
        """Collect one frame. `advance=False` (a partial update between full redraws)
        refreshes positions, clock and weather but keeps the same zoom, labels and NOTAM."""
        cfg, g = self.cfg, self.cfg.config
        stop = self.scheduler.current
        now_utc = self.clock().astimezone(dt.timezone.utc)

        planes, stale = self._fetch_aircraft(stop)
        if advance or stop.last_frame is None:
            frame = stop.rotator.next_frame(
                [Target(a.hex, a.distance_nm, a.is_emergency, a.is_airline) for a in planes])
            stop.last_frame = frame
        else:
            frame = stop.last_frame
        shown = [a for a in planes if a.distance_nm <= frame.radius_nm]
        full = set(frame.full) | {a.hex for a in shown if a.is_emergency}
        if self.routes:
            try:
                self.routes.fill([a for a in shown if a.hex in full])
            except Exception as e:  # noqa: BLE001
                log.warning("routes: %s", e)
        if stop.airport:
            infer_from_airport([a for a in shown if a.hex in full], stop.airport)
        bm = self.basemap_for(stop)

        map_data = MapData(
            center=(stop.lat, stop.lon), radius_nm=frame.radius_nm, radius_unit=cfg.aerodromes.radius_unit,
            up_deg=self.up_deg, layer=bm.layer_for(frame.radius_nm) if bm else None, aircraft=shown, full=full,
            corner_label="HOME" if stop.kind == "home" else stop.airport.code_pair,
            as_of=now_utc, stale=stale, is_home=stop.kind == "home",
            epicenter=(stop.note.lat, stop.note.lon) if stop.kind == "earthquake" else None,
            feed_usage=self.aircraft.usage_text(),
        )
        if self.quiet_end() and self.awake_until:
            map_data.note = f"awake until {min(self.awake_until, self.quiet_end()):%H:%M}"

        try:
            weather = self.weather.current()
        except Exception as e:  # noqa: BLE001
            log.warning("weather: %s", e)
            weather = None
        alerts = self._alerts()
        if stop.kind == "earthquake":
            q = stop.note
            dist = geo.distance_nm(q.lat, q.lon, stop.lat, stop.lon)
            d_u = geo.from_nm(dist, cfg.aerodromes.radius_unit)
            detail = f"{d_u:.0f} {cfg.aerodromes.radius_unit.upper()} from {stop.airport.code_pair}"
            if q.intensity:
                detail += f" · {q.intensity}"
            alerts.insert(0, Alert(f"M{q.magnitude:.1f} earthquake", "Severe", q.place, None,
                                   [q.place, detail, f"at {q.time.astimezone():%H:%M}"]))
        level = None
        if alerts:
            level = "severe" if alerts[0].rank >= 3 else "moderate"

        panel = PanelData(
            clock=clock_time, clock_24h=g.clock_24h, date_format=g.date_format, zulu=zulu_offset(self.clock().utcoffset()),
            weather=weather, units_temp=g.units_temp, units_wind=g.units_wind, alerts=alerts, alert_level=level,
            airport=stop.airport, place_label=self.home_label, metar_style=g.metar_style,
            notams_enabled=self.notams is not None, notam_overflow=g.notam_overflow,
        )
        if stop.airport:
            icao = stop.airport.icao or stop.airport.ident
            try:
                self.airports.refresh_runways()  # only downloads once the list is `runway_refresh_days` old
                panel.runways = self.airports.runways(stop.airport.ident)
            except Exception as e:  # noqa: BLE001
                log.warning("runways: %s", e)
            try:
                panel.metar = self.metar.fetch(icao)
            except Exception as e:  # noqa: BLE001
                log.warning("metar: %s", e)
            if self.notams:
                try:
                    panel.notams = self.notams.fetch(icao, now_utc)
                    panel.notam_page = self.scheduler.next_notam_page(advance)
                except NotReady as e:
                    log.debug("notams: %s", e)
                    panel.notam_error = bool(self.notam_sync and self.notam_sync.failed)
                    panel.notam_waiting = not panel.notam_error
                except Exception as e:  # noqa: BLE001
                    log.warning("notams: %s", e)
                    panel.notam_error = True
        return ScreenData(map_data, panel)

    def render_frame(self, clock_time: dt.datetime | None = None, advance: bool = True) -> Image.Image:
        return render(self.gather(clock_time, advance), self.cfg)

    # ------------------------------------------------------------------ background checks

    def check_emergencies(self) -> bool:
        """True if an aircraft newly started squawking an emergency."""
        planes, _ = self._fetch_aircraft(self.scheduler.current)
        current = {a.hex for a in planes if a.is_emergency}
        new = current - self._known_emergencies
        self._known_emergencies = current
        if new:
            log.warning("emergency squawk: %s", ", ".join(a.label for a in planes if a.hex in new))
        return bool(new)

    def check_earthquakes(self) -> bool:
        """Start an earthquake override if one qualifies. True if the view changed."""
        if not self.usgs:
            return False
        eq, unit = self.cfg.config.earthquake, self.cfg.aerodromes.radius_unit
        try:
            quakes = self.usgs.fetch()
        except Exception as e:  # noqa: BLE001
            log.warning("earthquakes: %s", e)
            return False
        quakes = [q for q in quakes if q.id not in self._handled_quakes]
        hit = find_trigger(
            quakes, self.airports, min_magnitude=eq.min_magnitude, airport_radius_nm=geo.to_nm(eq.airport_radius, unit),
            home=self.home, home_radius_nm=geo.to_nm(eq.home_radius, unit),
            max_age=dt.timedelta(minutes=eq.override_minutes), now=self.clock().astimezone(dt.timezone.utc),
        )
        if not hit:
            return False
        quake, airport, _ = hit
        self._handled_quakes.add(quake.id)
        base = self.cfg.aerodromes.watch[0] if self.cfg.aerodromes.watch else self.cfg.aerodromes.home
        settings = replace(StopSettings(**{k: getattr(base, k) for k in StopSettings.__dataclass_fields__}),
                          duration=eq.override_minutes * 60)
        # make sure the epicentre fits on the map
        dist = geo.distance_nm(quake.lat, quake.lon, airport.lat, airport.lon)
        max_nm = max(geo.to_nm(base.max_radius, unit), dist * 1.1)
        stop = Stop(f"EQ:{quake.id}", "earthquake", airport.lat, airport.lon, settings, max_nm,
                    geo.to_nm(base.min_radius, unit), airport=airport, note=quake)
        now = time.monotonic()
        self.scheduler.start_override(stop, now + eq.override_minutes * 60, now)
        log.warning("earthquake M%.1f %s: showing %s", quake.magnitude, quake.place, airport.code_pair)
        return True

    # ------------------------------------------------------------------ main loop

    def _notams_paused(self) -> bool:
        """No NOTAM updates in quiet hours, or before the clock is known to be right."""
        if self.asleep():
            return True
        self._time_ok = self._time_ok or not self.cfg.config.display.require_time_sync or time_synced()
        return not self._time_ok

    def run(self, display: Display) -> None:
        g = self.cfg.config
        d = g.display
        expected = float(d.expected_refresh_seconds)
        # Manual commands redraw almost at once on screens that refresh quickly;
        # slow colour panels still respect min_refresh.
        manual_floor = 5 if display.name == "png" else 10 if self.cfg.profile.partial_refresh else d.min_refresh
        last_draw = -math.inf
        next_draw = time.monotonic()  # draw straight away at start-up
        next_poll = time.monotonic() + g.aircraft.poll_interval
        next_quake = time.monotonic()
        was_asleep = False
        if self.notam_sync:
            self.notam_sync.start(self._notams_paused)
        # Screens with fast partial updates also get a quick update every
        # `partial_interval` (clock, positions, weather) between full redraws.
        partial = self.cfg.profile.partial_refresh and display.supports_partial
        next_minor = math.inf

        def draw(advance: bool, full: bool) -> float:
            started = time.monotonic()
            # Round to the nearest minute: redraws are timed to finish on the minute.
            done_at = self.clock() + dt.timedelta(seconds=expected + 30)
            clock_time = done_at if (not d.require_time_sync or time_synced()) else None
            try:
                img = self.render_frame(clock_time, advance)
                display.show(to_native(img, self.cfg) if display.native else img, full=full)
            except Exception:  # noqa: BLE001
                log.exception("redraw failed")
            return time.monotonic() - started

        try:
            while True:
                now = time.monotonic()
                asleep = self.asleep()
                if asleep and not was_asleep:  # quiet hours started, or a wake-up ran out: say so, then stop
                    self.awake_until = None
                    try:
                        img = render_quiet(self.cfg, self.quiet_end())
                        display.set_quiet(True)
                        display.show(to_native(img, self.cfg) if display.native else img, full=True)
                        log.info("quiet hours: asleep until %s or a key press", f"{self.quiet_end():%H:%M}")
                    except Exception:  # noqa: BLE001
                        log.exception("drawing the quiet screen failed")
                    last_draw = now
                elif was_asleep and not asleep:  # woken, or quiet hours ended: catch up straight away
                    display.set_quiet(False)
                    next_draw = max(now, last_draw + manual_floor)
                    next_poll = now + g.aircraft.poll_interval
                    next_minor = math.inf
                was_asleep = asleep
                # ---- commands: Inkplate touch pads, POST /command
                try:
                    while True:
                        cmd = self.commands.get_nowait()
                        log.info("command: %s", cmd)
                        if asleep:  # any key only wakes; it doesn't also change aerodrome
                            self.wake()
                            continue
                        if cmd in ("next", "previous"):
                            self.scheduler.step(+1 if cmd == "next" else -1, now)
                        if cmd != "wake":
                            next_draw = max(now, last_draw + manual_floor)
                except queue.Empty:
                    pass
                if asleep:
                    time.sleep(0.5)
                    continue
                if self.scheduler.tick(now):
                    next_draw = min(next_draw, max(now, last_draw + d.min_refresh))
                # Off by default: these checks cost requests that the screen updates don't need.
                if g.aircraft.redraw_on_emergency and now >= next_poll:
                    next_poll = now + g.aircraft.poll_interval
                    if self.check_emergencies():
                        next_draw = min(next_draw, max(now, last_draw + d.min_refresh))
                if self.usgs and now >= next_quake:
                    next_quake = now + 120
                    if self.check_earthquakes():
                        next_draw = min(next_draw, max(now, last_draw + d.min_refresh))

                if partial and now >= next_minor and next_minor < next_draw - 5:
                    started = time.monotonic()
                    took = draw(advance=False, full=False)
                    next_minor = self._aligned(started + d.partial_interval, expected, earliest=started + 10)
                    log.debug("partial update in %.1f s", took)

                if now >= next_draw:
                    started = time.monotonic()
                    took = draw(advance=True, full=True)
                    expected = 0.7 * expected + 0.3 * took
                    last_draw = started
                    due = started + self.scheduler.refresh
                    next_draw = self._aligned(due, expected, earliest=started + d.min_refresh)
                    if partial:
                        next_minor = self._aligned(started + d.partial_interval, expected, earliest=started + 10)
                    log.info("redrew %s in %.1f s; next in %.0f s", self.scheduler.current.key, took,
                             next_draw - time.monotonic())
                time.sleep(0.5)
        finally:
            display.close()

    @staticmethod
    def _aligned(due_monotonic: float, expected: float, earliest: float) -> float:
        """Shift a redraw by up to ±30 s so it *finishes* on a minute boundary,
        but never earlier than `earliest` (the min_refresh floor)."""
        offset = time.time() - time.monotonic()  # monotonic -> wall clock
        finish = round((due_monotonic + offset + expected) / 60) * 60
        start = finish - expected - offset
        while start < earliest:
            start += 60
        return start
