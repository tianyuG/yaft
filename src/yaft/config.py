"""Load and validate config.toml / secrets.toml into plain dataclasses."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .providers.notam_sync import (MAX_INTERVAL, MIN_INTERVAL, PRODUCTION, STAGING, default_limit, host_url,
                                    normal_day)
from .quiet import parse_hhmm
from .render.palette import BW, PROFILES, Profile

FACINGS = {"N": 0, "NE": 45, "E": 90, "SE": 135, "S": 180, "SW": 225, "W": 270, "NW": 315}
SEVERITIES = ["Minor", "Moderate", "Severe", "Extreme"]


class ConfigError(Exception):
    def __init__(self, problems: list[str]):
        self.problems = problems
        super().__init__("\n".join(f"  - {p}" for p in problems))


@dataclass
class DisplayConfig:
    profile: str = "inkplate10_bw"
    orientation: str = "landscape"
    flip: bool = False
    driver: str = "png"
    png_path: str = "out/yaft.png"
    http_bind: str = "0.0.0.0"
    http_port: int = 8080
    partial_interval: int = 60
    min_refresh: int = 180
    expected_refresh_seconds: float = 15
    require_time_sync: bool = True


@dataclass
class AircraftConfig:
    source: str = "readsb"
    url: str = "https://api.adsb.lol/v2/point/{lat}/{lon}/{radius}"
    routes: bool = True
    poll_interval: int = 30
    daily_limit: int = 0  # requests a day, for when the feed doesn't state its limit; 0 = unknown
    redraw_on_emergency: bool = False  # also check for emergencies between screen updates


@dataclass
class EarthquakeConfig:
    enabled: bool = False
    min_magnitude: float = 5.5
    airport_radius: float = 150
    home_radius: float = 1000
    override_minutes: int = 120


@dataclass
class LogConfig:
    file: str = ""  # e.g. "logs/yaft.log"; relative to config.toml. "" = no log file
    level: str = "info"  # "debug" also records every request and the feed's remaining quota
    max_kb: int = 1024  # rotate the file at this size
    keep: int = 3  # old files kept (yaft.log.1 ... yaft.log.3)


@dataclass
class QuietHoursConfig:
    enabled: bool = False
    start: str = "23:00"
    end: str = "07:00"
    wake_minutes: int = 15  # how long a touch pad (or ymas) wakes the screen for


@dataclass
class GeneralConfig:
    location: str = ""
    latitude: float | None = None
    longitude: float | None = None
    region: str = "US"
    contact: str = ""
    facing: str = "S"
    map_up: str = "north"
    clock_24h: bool = True
    date_format: str = "%-d %b %Y (%a)"
    units_temp: str = "F"
    units_wind: str = "kt"
    metar_style: str = "both"
    notam_overflow: str = "truncate"
    notam_interval: int = 60  # minutes between requests for changed NOTAMs
    notam_daily_limit: int = 0  # requests per UTC day, then none until the next; 0 = to suit the interval
    alert_min_severity: str = "Moderate"
    cache_dir: str = "cache"
    runway_refresh_days: float = 7
    display: DisplayConfig = field(default_factory=DisplayConfig)
    aircraft: AircraftConfig = field(default_factory=AircraftConfig)
    earthquake: EarthquakeConfig = field(default_factory=EarthquakeConfig)
    quiet_hours: QuietHoursConfig = field(default_factory=QuietHoursConfig)
    log: LogConfig = field(default_factory=LogConfig)


@dataclass
class StopSettings:
    """Timing and zoom settings shared by aerodromes and the home stop."""

    duration: int = 1800
    refresh: int = 300
    min_radius: float = 10
    max_radius: float = 50
    min_aircraft: int = 3
    max_aircraft: int = 6
    split_commercial: bool = False  # alternate full labels: airline flights, then everything else


@dataclass
class AtcSource:
    """One ATC audio stream for an aerodrome. yaft only stores and reports these;
    ymas plays them (see docs/control-api.md, section 8)."""

    title: str = ""  # e.g. "KROA Tower"
    url: str = ""  # an http(s) stream or playlist (.pls / .m3u) URL


@dataclass
class AerodromeConfig(StopSettings):
    identifier: str = ""
    atc: list[AtcSource] = field(default_factory=list)


@dataclass
class AerodromesConfig:
    radius_unit: str = "nm"
    show_home_airspace: bool = False
    home: StopSettings = field(default_factory=lambda: StopSettings(duration=900, max_radius=40))
    watch: list[AerodromeConfig] = field(default_factory=list)


WEIGHTS = ("light", "regular", "bold", "extrabold")
FONT_STYLES = tuple(s for w in WEIGHTS for s in (w, "italic" if w == "regular" else f"{w}_italic"))


@dataclass
class FontFamily:
    """Font files for one family, by weight. Empty = fall back (see render/fonts.py)."""

    regular: str = ""
    italic: str = ""
    bold: str = ""
    bold_italic: str = ""
    light: str = ""
    light_italic: str = ""
    extrabold: str = ""
    extrabold_italic: str = ""


@dataclass
class FontsConfig:
    sans: FontFamily = field(default_factory=FontFamily)
    mono: FontFamily = field(default_factory=FontFamily)
    glyph: str = ""  # used for any character the sans or mono font doesn't have


@dataclass
class Theme:
    datablock_font_size: int = 14
    datablock_line_spacing: int = -2
    panel_mono_line_spacing: int = -2
    compass_ticks: bool = True
    fonts: FontsConfig = field(default_factory=FontsConfig)


@dataclass
class Secrets:
    faa_client_id: str = ""
    faa_client_secret: str = ""
    faa_url: str = STAGING
    aircraft_api_key: str = ""  # sent as `x-api-key` to [config.aircraft] `url` (adsb.lol)

    @property
    def has_faa(self) -> bool:
        return bool(self.faa_client_id and self.faa_client_secret)


@dataclass
class Config:
    config: GeneralConfig
    aerodromes: AerodromesConfig
    theme: Theme
    secrets: Secrets
    base_dir: Path = Path(".")
    warnings: list[str] = field(default_factory=list)

    @property
    def notam_count_file(self) -> Path:
        return self.cache_dir / "notam_requests.json"

    @property
    def notam_db_file(self) -> Path:
        # One for each server: they number NOTAMs differently, and going back and forth
        # between them mustn't lead to another full load.
        return self.cache_dir / f"notams-{urlsplit(self.secrets.faa_url).netloc}.sqlite3"

    def path(self, p: str) -> Path:
        q = Path(p).expanduser()
        return q if q.is_absolute() else self.base_dir / q

    @property
    def cache_dir(self) -> Path:
        return self.path(self.config.cache_dir)

    @property
    def profile(self) -> Profile:
        return PROFILES[self.config.display.profile]


# --------------------------------------------------------------------------
# building dataclasses from dicts, collecting every problem rather than the first


def _build(cls, data: Any, where: str, problems: list[str]):
    if data is None:
        data = {}
    if not isinstance(data, dict):
        problems.append(f"[{where}] should be a table of settings")
        return cls()
    known = {f.name: f for f in fields(cls)}
    kwargs = {}
    for key, value in data.items():
        if key not in known:
            problems.append(f"[{where}] unknown setting `{key}`")
            continue
        f = known[key]
        default = getattr(cls(), key)
        if isinstance(default, (DisplayConfig, AircraftConfig, EarthquakeConfig, QuietHoursConfig, LogConfig,
                                StopSettings, FontsConfig, FontFamily)):
            kwargs[key] = _build(type(default), value, f"{where}.{key}", problems)
            continue
        if isinstance(default, list):
            kwargs[key] = value
            continue
        expected = type(default) if default is not None else float
        if expected is float and isinstance(value, int) and not isinstance(value, bool):
            value = float(value)
        if expected is bool and not isinstance(value, bool):
            problems.append(f"[{where}] `{key}` should be true or false, not {value!r}")
            continue
        if expected in (int, float) and (isinstance(value, bool) or not isinstance(value, (int, float))):
            problems.append(f"[{where}] `{key}` should be a number, not {value!r}")
            continue
        if expected is int and isinstance(value, float):
            if not value.is_integer():
                problems.append(f"[{where}] `{key}` should be a whole number, not {value!r}")
                continue
            value = int(value)
        if expected is str and not isinstance(value, str):
            problems.append(f"[{where}] `{key}` should be text in quotes, not {value!r}")
            continue
        kwargs[key] = value
    return cls(**kwargs)


FONTS_DIR = Path(__file__).resolve().parents[2] / "assets" / "fonts"


def _resolve_font(value: str, base_dir: Path) -> tuple[str, bool]:
    """Make a font path absolute (relative paths are relative to the config file).
    A ".ttc" collection may end in "#N" to pick its Nth font. If the file isn't
    there but one of the same name is in yaft's assets/fonts (say, a config.toml
    copied from another computer), that one is used. Returns (path, exists)."""
    path, sep, index = value.rpartition("#") if "#" in value else (value, "", "")
    p = Path(path).expanduser()
    if not p.is_absolute():
        p = base_dir / p
    if not p.is_file() and (FONTS_DIR / p.name).is_file():
        p = FONTS_DIR / p.name
    return str(p) + (sep + index), p.is_file()


def _check_fonts(fonts: FontsConfig, base_dir: Path, warnings: list[str]):
    for fam in ("sans", "mono"):
        family = getattr(fonts, fam)
        for style in FONT_STYLES:
            value = getattr(family, style)
            if value:
                path, ok = _resolve_font(value, base_dir)
                setattr(family, style, path if ok else "")
                if not ok:
                    warnings.append(f"[theme.fonts.{fam}] `{style}` file {value!r} not found at {path}; "
                                    "using a fallback (restart yaft once it is there)")
    if fonts.glyph:
        path, ok = _resolve_font(fonts.glyph, base_dir)
        if not ok:
            warnings.append(f"[theme.fonts] `glyph` file {fonts.glyph!r} not found at {path}; "
                            "missing characters may show as boxes")
        fonts.glyph = path if ok else ""


def _choice(problems, where, key, value, allowed):
    if value not in allowed:
        problems.append(f"[{where}] `{key}` is {value!r}; it should be one of: {', '.join(map(repr, allowed))}")


def _check_stop(s: StopSettings, where: str, min_refresh: int, problems: list[str]):
    if s.duration <= 0:
        problems.append(f"[{where}] `duration` must be more than 0")
    if s.refresh < min_refresh:
        problems.append(f"[{where}] `refresh` ({s.refresh}) must be at least [config.display] `min_refresh` ({min_refresh})")
    if s.refresh >= s.duration:
        problems.append(f"[{where}] `refresh` ({s.refresh}) must be shorter than `duration` ({s.duration})")
    if s.min_radius <= 0:
        problems.append(f"[{where}] `min_radius` must be more than 0")
    if s.max_radius < s.min_radius:
        problems.append(f"[{where}] `max_radius` ({s.max_radius}) must be at least `min_radius` ({s.min_radius})")
    if s.min_aircraft < 0:
        problems.append(f"[{where}] `min_aircraft` can't be negative")
    if s.max_aircraft < 1:
        problems.append(f"[{where}] `max_aircraft` must be at least 1")


def parse(raw: dict, raw_secrets: dict | None = None, base_dir: Path = Path(".")) -> Config:
    problems: list[str] = []
    warnings: list[str] = []
    for key in raw:
        if key not in ("config", "aerodromes", "theme"):
            problems.append(f"unknown section [{key}]")

    general_raw = raw.get("config")
    if isinstance(general_raw, dict) and "buttons" in general_raw:
        # The PhotoPainter's GPIO buttons are gone; don't refuse an older config over it.
        general_raw = {k: v for k, v in general_raw.items() if k != "buttons"}
        warnings.append("[config.buttons] is no longer used (it was for the PhotoPainter); you can delete it")
    if isinstance(general_raw, dict) and isinstance(general_raw.get("quiet_hours"), dict):
        qh_raw = general_raw["quiet_hours"]
        old = [k for k in ("refresh", "wake_for_emergencies") if k in qh_raw]
        if old:
            # Quiet hours now stop everything until a pad is pressed; these no longer apply.
            general_raw = {**general_raw, "quiet_hours": {k: v for k, v in qh_raw.items() if k not in old}}
            warnings.append(f"[config.quiet_hours] {', '.join(f'`{k}`' for k in old)} no longer used: quiet hours "
                            "now draw one \"press a key to wake up\" screen and stop; you can delete "
                            + ("it" if len(old) == 1 else "them"))
    general = _build(GeneralConfig, general_raw, "config", problems)

    aero_raw = dict(raw.get("aerodromes") or {})
    watch_raw = aero_raw.pop("watch", [])
    aerodromes = _build(AerodromesConfig, aero_raw, "aerodromes", problems)
    if not isinstance(watch_raw, list):
        problems.append("[[aerodromes.watch]] should be written as one or more [[aerodromes.watch]] blocks")
        watch_raw = []
    for i, w in enumerate(watch_raw):
        where = f"aerodromes.watch #{i + 1}"
        atc_raw = []
        if isinstance(w, dict) and "atc" in w:
            w = dict(w)
            atc_raw = w.pop("atc")
        a = _build(AerodromeConfig, w, where, problems)
        a.identifier = a.identifier.strip().upper()
        if not isinstance(atc_raw, list):
            problems.append(f"[{where}] write ATC audio sources as [[aerodromes.watch.atc]] blocks")
            atc_raw = []
        for j, src in enumerate(atc_raw):
            a.atc.append(_build(AtcSource, src, f"{where} atc #{j + 1}", problems))
        aerodromes.watch.append(a)

    theme_raw = raw.get("theme")
    if isinstance(theme_raw, dict):
        old = [k for k in theme_raw if k in BW.roles]
        if old:
            # Colours now come from the panel alone; don't refuse an older config over it.
            theme_raw = {k: v for k, v in theme_raw.items() if k not in old}
            warnings.append(f"[theme] {', '.join(f'`{k}`' for k in old)} no longer used: colours now come from the "
                            "panel's profile; you can delete " + ("it" if len(old) == 1 else "them"))
    theme = _build(Theme, theme_raw, "theme", problems)

    # ---- value checks
    g = general
    if g.latitude is None and g.longitude is None and not g.location.strip():
        problems.append("[config] set `location` (or `latitude` and `longitude`)")
    if (g.latitude is None) != (g.longitude is None):
        problems.append("[config] set both `latitude` and `longitude`, or neither")
    if g.latitude is not None and not -90 <= g.latitude <= 90:
        problems.append("[config] `latitude` must be between -90 and 90")
    if g.longitude is not None and not -180 <= g.longitude <= 180:
        problems.append("[config] `longitude` must be between -180 and 180")
    _choice(problems, "config", "region", g.region, ["US"])
    g.facing = g.facing.upper()
    _choice(problems, "config", "facing", g.facing, list(FACINGS))
    _choice(problems, "config", "map_up", g.map_up, ["north", "viewer"])
    g.units_temp = g.units_temp.upper()
    _choice(problems, "config", "units_temp", g.units_temp, ["F", "C"])
    _choice(problems, "config", "units_wind", g.units_wind, ["kt", "mph", "kmh"])
    _choice(problems, "config", "metar_style", g.metar_style, ["raw", "decoded", "both"])
    _choice(problems, "config", "notam_overflow", g.notam_overflow, ["truncate", "shrink"])
    _choice(problems, "config", "alert_min_severity", g.alert_min_severity, SEVERITIES)
    if not MIN_INTERVAL <= g.notam_interval <= MAX_INTERVAL:
        problems.append(f"[config] `notam_interval` must be between {MIN_INTERVAL} (the FAA's limit) and "
                        f"{MAX_INTERVAL} minutes")
    elif g.notam_daily_limit < 0:
        problems.append("[config] `notam_daily_limit` can't be negative (0 = to suit `notam_interval`)")
    elif g.notam_daily_limit == 0:
        g.notam_daily_limit = default_limit(g.notam_interval)
    elif g.notam_daily_limit < normal_day(g.notam_interval):
        warnings.append(f"[config] `notam_daily_limit` ({g.notam_daily_limit}) will be reached on a normal day: a "
                        f"`notam_interval` of {g.notam_interval} takes about {normal_day(g.notam_interval)} requests")
    if g.runway_refresh_days <= 0:
        problems.append("[config] `runway_refresh_days` must be more than 0")

    d = g.display
    _choice(problems, "config.display", "profile", d.profile, list(PROFILES))
    _choice(problems, "config.display", "orientation", d.orientation, ["landscape", "portrait"])
    _choice(problems, "config.display", "driver", d.driver, ["png", "http"])
    if not 1 <= d.http_port <= 65535:
        problems.append("[config.display] `http_port` must be between 1 and 65535")
    if d.partial_interval < 10:
        problems.append("[config.display] `partial_interval` must be at least 10 seconds")
    profile = PROFILES.get(d.profile, PROFILES["inkplate10_bw"])
    if d.profile in PROFILES and d.driver not in profile.drivers:
        problems.append(f"[config.display] driver {d.driver!r} doesn't work with profile {d.profile!r} "
                        f"(use one of: {', '.join(map(repr, profile.drivers))})")
    if d.min_refresh < 30:
        problems.append("[config.display] `min_refresh` must be at least 30 seconds")
    if d.expected_refresh_seconds < 0:
        problems.append("[config.display] `expected_refresh_seconds` can't be negative")

    a = g.aircraft
    _choice(problems, "config.aircraft", "source", a.source, ["readsb"])
    if a.poll_interval < 5:
        problems.append("[config.aircraft] `poll_interval` must be at least 5 seconds")
    if a.daily_limit < 0:
        problems.append("[config.aircraft] `daily_limit` can't be negative (0 = unknown)")

    lg = g.log
    lg.level = lg.level.lower()
    _choice(problems, "config.log", "level", lg.level, ["debug", "info", "warning"])
    if lg.max_kb < 16:
        problems.append("[config.log] `max_kb` must be at least 16")
    if lg.keep < 0:
        problems.append("[config.log] `keep` can't be negative")

    qh = g.quiet_hours
    for key in ("start", "end"):
        if parse_hhmm(getattr(qh, key)) is None:
            problems.append(f"[config.quiet_hours] `{key}` should be a 24-hour time like \"23:00\", not {getattr(qh, key)!r}")
    if qh.start == qh.end:
        problems.append("[config.quiet_hours] `start` and `end` are the same time")
    if not 1 <= qh.wake_minutes <= 720:
        problems.append("[config.quiet_hours] `wake_minutes` must be between 1 and 720")

    q = g.earthquake
    if q.override_minutes <= 0:
        problems.append("[config.earthquake] `override_minutes` must be more than 0")

    _choice(problems, "aerodromes", "radius_unit", aerodromes.radius_unit, ["nm", "mi", "km"])
    if not aerodromes.watch and not aerodromes.show_home_airspace:
        problems.append("add at least one [[aerodromes.watch]] block, or set `show_home_airspace = true`")
    seen = set()
    for i, w in enumerate(aerodromes.watch):
        where = f"aerodromes.watch #{i + 1}" + (f" ({w.identifier})" if w.identifier else "")
        if not w.identifier:
            problems.append(f"[{where}] `identifier` is missing")
        elif w.identifier in seen:
            warnings.append(f"[{where}] `{w.identifier}` is listed more than once")
        seen.add(w.identifier)
        _check_stop(w, where, d.min_refresh, problems)
        titles = set()
        for j, src in enumerate(w.atc):
            src.title, src.url = src.title.strip(), src.url.strip()
            at = f"{where} atc #{j + 1}"
            if not src.title:
                problems.append(f"[{at}] `title` is missing")
            elif src.title.casefold() in titles:
                warnings.append(f"[{at}] title {src.title!r} is used more than once for this aerodrome")
            titles.add(src.title.casefold())
            if not src.url:
                problems.append(f"[{at}] `url` is missing")
            elif not src.url.lower().startswith(("http://", "https://")):
                problems.append(f"[{at}] `url` should start with http:// or https://, not {src.url!r}")
    if aerodromes.show_home_airspace:
        _check_stop(aerodromes.home, "aerodromes.home", d.min_refresh, problems)

    if theme.datablock_font_size < 8:
        problems.append("[theme] `datablock_font_size` must be at least 8")
    _check_fonts(theme.fonts, base_dir, warnings)

    # ---- secrets
    s = (raw_secrets or {}).get("faa_notam") or {}
    faa_url = host_url(s.get("url") or Secrets.faa_url)
    if faa_url == "https://external-api.faa.gov":
        # The example file used to name this older service, which NMS credentials don't work with.
        faa_url = Secrets.faa_url
        warnings.append(f"[faa_notam] `url` in secrets.toml is the FAA's old NOTAM API; using {faa_url} instead. "
                        "Delete the line, or set it to the server your credentials are for")
    elif not faa_url.startswith("https://"):
        problems.append(f"[faa_notam] `url` should start with https://, like {STAGING!r} or {PRODUCTION!r}")
    secrets = Secrets(
        faa_client_id=os.environ.get("YAFT_FAA_CLIENT_ID", s.get("client_id", "")).strip(),
        faa_client_secret=os.environ.get("YAFT_FAA_CLIENT_SECRET", s.get("client_secret", "")).strip(),
        faa_url=faa_url,
        aircraft_api_key=os.environ.get("YAFT_AIRCRAFT_API_KEY",
                                        ((raw_secrets or {}).get("aircraft") or {}).get("api_key", "")).strip(),
    )

    # Without a key adsb.lol reports its quota, and yaft paces itself to fit (see
    # AircraftSource.pace_seconds). Keyed requests may come without that report.
    # One request per screen update, or per `poll_interval` when also watching for
    # emergencies in between; never more often than `poll_interval`.
    gap = a.poll_interval
    if not a.redraw_on_emergency:
        stops = aerodromes.watch + ([aerodromes.home] if aerodromes.show_home_airspace else [])
        partial = profile.partial_refresh and d.driver == "http"
        gap = max(gap, d.partial_interval if partial else min((s.refresh for s in stops), default=0))
    per_day = 86400 / gap if gap > 0 else 0
    if "api.adsb.lol" in a.url and secrets.aircraft_api_key and per_day > (a.daily_limit or 1000):
        allows = (f"`daily_limit` is {a.daily_limit:,}. Set `poll_interval` to {-(-86400 // a.daily_limit)} or more" if a.daily_limit else
                  "a free adsb.lol key allows 1,000 (feeders 7,200). Set `poll_interval` to 90 or more, or set `daily_limit` "
                  "if your key allows more")
        warnings.append(
            f"[config.aircraft] a request every {gap} s is {per_day:.0f} requests a day; {allows}")

    if problems:
        raise ConfigError(problems)
    return Config(general, aerodromes, theme, secrets, base_dir, warnings)


def load(path: str | Path = "config.toml", secrets_path: str | Path | None = None,
         display_overrides: dict | None = None) -> Config:
    path = Path(path)
    try:
        with open(path, "rb") as f:
            raw = tomllib.load(f)
    except FileNotFoundError:
        raise ConfigError([f"{path} not found (copy config.example.toml to {path.name})"]) from None
    except tomllib.TOMLDecodeError as e:
        raise ConfigError([f"{path} isn't valid TOML: {e}"]) from None
    if display_overrides:
        raw.setdefault("config", {}).setdefault("display", {}).update(display_overrides)
    sp = Path(secrets_path) if secrets_path else path.with_name("secrets.toml")
    raw_secrets = {}
    if sp.exists():
        try:
            with open(sp, "rb") as f:
                raw_secrets = tomllib.load(f)
        except tomllib.TOMLDecodeError as e:
            raise ConfigError([f"{sp} isn't valid TOML: {e}"]) from None
    return parse(raw, raw_secrets, path.resolve().parent)
