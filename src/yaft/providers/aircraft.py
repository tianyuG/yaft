"""Aircraft positions from a readsb-format feed (adsb.lol, airplanes.live,
adsb.fi, or a local readsb/dump1090/tar1090 receiver)."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from urllib.parse import urlsplit

from .. import geo
from .http import Http, _duration

log = logging.getLogger(__name__)

# Requests kept back from the daily allowance, so a restart or a touch-pad press
# near the end of the day still gets an answer.
QUOTA_RESERVE = 10

EMERGENCY_SQUAWKS = {"7500": "HIJACK", "7600": "RADIO", "7700": "EMERG"}
_AIRLINE_CALLSIGN = re.compile(r"^[A-Z]{3}\d[0-9A-Z]{0,3}$")


@dataclass
class Aircraft:
    hex: str
    lat: float
    lon: float
    callsign: str = ""
    registration: str = ""
    type: str = ""
    altitude_ft: int | None = None  # barometric; None if unknown
    on_ground: bool = False
    ground_speed_kt: float | None = None
    track_deg: float | None = None
    vertical_rate_fpm: float | None = None
    squawk: str = ""
    emergency_status: str = ""  # readsb `emergency` field, e.g. "general", "nordo"
    seen_pos_s: float = 0.0
    route: str = ""  # e.g. "RIC-ATL", filled in by the routes provider
    distance_nm: float = 0.0  # from the current map centre

    @property
    def is_airline(self) -> bool:
        return bool(_AIRLINE_CALLSIGN.match(self.callsign))

    @property
    def label(self) -> str:
        """Callsign for airline flights, registration for general aviation."""
        if self.is_airline:
            return self.callsign
        return self.registration or self.callsign or self.hex.upper()

    @property
    def is_emergency(self) -> bool:
        if self.squawk in EMERGENCY_SQUAWKS:
            return True
        return self.emergency_status not in ("", "none")

    @property
    def emergency_text(self) -> str:
        if self.squawk in EMERGENCY_SQUAWKS:
            return EMERGENCY_SQUAWKS[self.squawk]
        return self.emergency_status.upper()

    @property
    def flight_level(self) -> str:
        if self.on_ground:
            return "GND"
        if self.altitude_ft is None:
            return "---"
        return f"{max(0, round(self.altitude_ft / 100)):03d}"


def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def parse_readsb(data: dict) -> list[Aircraft]:
    rows = data.get("ac") or data.get("aircraft") or []
    out = []
    for r in rows:
        lat, lon = _num(r.get("lat")), _num(r.get("lon"))
        if lat is None or lon is None:
            continue
        if _num(r.get("seen_pos")) is not None and r["seen_pos"] > 60:
            continue  # position too old to draw
        alt = r.get("alt_baro")
        on_ground = alt == "ground"
        out.append(Aircraft(
            hex=str(r.get("hex", "")).lower().lstrip("~"),
            lat=lat, lon=lon,
            callsign=str(r.get("flight", "")).strip().upper(),
            registration=str(r.get("r", "")).strip().upper(),
            type=str(r.get("t", "")).strip().upper(),
            altitude_ft=None if on_ground else (int(alt) if _num(alt) is not None else _num(r.get("alt_geom"))),
            on_ground=on_ground,
            ground_speed_kt=_num(r.get("gs")),
            track_deg=_num(r.get("track")) if _num(r.get("track")) is not None else _num(r.get("true_heading")),
            vertical_rate_fpm=_num(r.get("baro_rate")) if _num(r.get("baro_rate")) is not None else _num(r.get("geom_rate")),
            squawk=str(r.get("squawk", "") or ""),
            emergency_status=str(r.get("emergency", "") or ""),
            seen_pos_s=_num(r.get("seen_pos")) or 0.0,
        ))
    return out


class AircraftSource:
    def __init__(self, http: Http, url_template: str, api_key: str = "", daily_limit: int = 0):
        self.http = http
        self.url = url_template
        self.host = urlsplit(url_template).netloc
        self.daily_limit = daily_limit  # shown when the feed doesn't state a limit; 0 = unknown
        # adsb.lol takes its key in `x-api-key`; other readsb feeds ignore the header.
        self.headers = {"x-api-key": api_key} if api_key else None
        self._pace = 0.0  # last pacing interval logged
        self._failing = False

    def pace_seconds(self) -> float:
        """Shortest gap between requests that keeps within the feed's daily allowance.

        adsb.lol reports what is left (`x-ratelimit-remaining`) and when it refills
        (`x-ratelimit-reset`), so the rest of the allowance is spread evenly over the
        time to the refill instead of being spent in the first few hours of the day.
        A local receiver sends no such headers and isn't paced."""
        q = self.http.quotas.get(self.host)
        if not q:
            return 0.0
        left = q.remaining - QUOTA_RESERVE
        to_reset = q.seconds_to_reset()
        return to_reset if left <= 0 else to_reset / left

    def usage_text(self) -> str:
        """adsb.lol requests used and the limit, e.g. "123/500", for the map's credit line.

        Uses the feed's own numbers when it reports them (they cover everything on this
        IP address). Otherwise it is yaft's own count since 00:00 UTC, with the limit left
        out if neither the feed nor `daily_limit` gives one. Empty before the first
        answer, and for any feed other than adsb.lol."""
        if not f".{self.host}".endswith(".adsb.lol"):
            return ""
        q = self.http.quotas.get(self.host)
        if q and q.limit:
            used = max(0, q.limit - q.remaining) if q.seconds_to_reset() > 0 else 0  # 0: refilled since
            return f"{used}/{q.limit}"
        used = self.http.sent_today(self.host)
        if used is None:
            return ""
        limit = self.http.limits.get(self.host) or self.daily_limit
        return f"{used}/{limit}" if limit else str(used)

    def fetch(self, lat: float, lon: float, radius_nm: float, ttl: float = 10) -> tuple[list[Aircraft], bool]:
        """Aircraft within radius_nm of (lat, lon), nearest first. Returns (aircraft, stale)."""
        pace = self.pace_seconds()
        if pace > ttl and abs(pace - self._pace) > 0.2 * max(pace, self._pace):
            q = self.http.quotas[self.host]
            log.info("aircraft: %d of %d requests left until the allowance refills in %s; "
                     "asking at most every %s to make them last", q.remaining, q.limit, _duration(q.seconds_to_reset()),
                     _duration(pace))
            self._pace = pace
        url = self.url.format(lat=f"{lat:.4f}", lon=f"{lon:.4f}", radius=int(min(250, radius_nm + 1)))
        try:
            res = self.http.get(url, ttl=max(ttl, pace), headers=self.headers, fixture="aircraft")
        except Exception:
            self._failing = True
            raise
        planes = parse_readsb(res.data)
        if res.stale:
            self._failing = True
        elif self._failing:
            log.info("aircraft: feed is answering again (%d aircraft)", len(planes))
            self._failing = False
        for a in planes:
            a.distance_nm = geo.distance_nm(lat, lon, a.lat, a.lon)
        planes = [a for a in planes if a.distance_nm <= radius_nm]
        planes.sort(key=lambda a: a.distance_nm)
        return planes, res.stale
