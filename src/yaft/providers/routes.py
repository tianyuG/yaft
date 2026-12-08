"""Flight routes (origin–destination) for airline callsigns, from adsbdb.com's
crowd-sourced database. A route is hidden when it's unknown or when the
aircraft's position doesn't fit it (stale or wrong database entry). When only
one end is known the other shows as "???" (e.g. "ROA–???").

Aircraft with no route can get one end from the airport being shown: something
climbing away from it at low altitude just left it, and something descending
towards it is about to land there."""

from __future__ import annotations

import logging

from .. import geo
from .aircraft import Aircraft
from .http import FetchError, Http

log = logging.getLogger(__name__)

URL = "https://api.adsbdb.com/v0/callsign/{callsign}"
TTL = 6 * 3600
UNKNOWN = "???"

# How close to the shown airport, how low and how fast climbing or descending an
# aircraft must be to count as just departed from / about to land at it.
NEAR_AIRPORT_NM = 6
NEAR_AIRPORT_MAX_FT = 5000
NEAR_AIRPORT_MIN_FPM = 300


def route_text(origin: str | None, dest: str | None) -> str:
    """'RIC–ATL', 'ROA–???', '???–ATL', or '' when neither end is known."""
    if not origin and not dest:
        return ""
    return f"{origin or UNKNOWN}–{dest or UNKNOWN}"


def plausible(a: Aircraft, origin: tuple[float, float], dest: tuple[float, float]) -> bool:
    """The aircraft should be roughly on the way from origin to destination."""
    direct = geo.distance_nm(*origin, *dest)
    via = geo.distance_nm(*origin, a.lat, a.lon) + geo.distance_nm(a.lat, a.lon, *dest)
    return via <= direct * 1.3 + 60


class Routes:
    def __init__(self, http: Http, url: str = URL):
        self.http = http
        self.url = url

    def lookup(self, a: Aircraft) -> str:
        try:
            res = self.http.get(self.url.format(callsign=a.callsign), ttl=TTL, fixture=f"route_{a.callsign}")
        except FetchError as e:
            if "404" not in str(e):
                log.warning("route %s: %s", a.callsign, e)
            return ""
        fr = (res.data.get("response") or {}) if isinstance(res.data, dict) else {}
        fr = fr.get("flightroute") if isinstance(fr, dict) else None
        if not fr:
            return ""
        o, d = fr.get("origin") or {}, fr.get("destination") or {}
        code = lambda x: (x.get("iata_code") or x.get("icao_code") or None) if isinstance(x, dict) else None  # noqa: E731
        oc, dc = code(o), code(d)
        if oc and dc:
            try:
                if not plausible(a, (o["latitude"], o["longitude"]), (d["latitude"], d["longitude"])):
                    return ""
            except (KeyError, TypeError):
                return ""
        return route_text(oc, dc)

    def fill(self, aircraft: list[Aircraft]) -> None:
        for a in aircraft:
            if a.is_airline:
                a.route = self.lookup(a)


def infer_from_airport(aircraft: list[Aircraft], airport) -> None:
    """Give aircraft without a route the shown airport as their origin (climbing
    out of it) or destination (descending into it)."""
    code = airport.iata or airport.icao or airport.ident
    for a in aircraft:
        if a.route or a.on_ground or a.altitude_ft is None or a.vertical_rate_fpm is None:
            continue
        if a.altitude_ft > NEAR_AIRPORT_MAX_FT:
            continue
        if geo.distance_nm(a.lat, a.lon, airport.lat, airport.lon) > NEAR_AIRPORT_NM:
            continue
        if a.vertical_rate_fpm >= NEAR_AIRPORT_MIN_FPM:
            a.route = route_text(code, None)
        elif a.vertical_rate_fpm <= -NEAR_AIRPORT_MIN_FPM:
            a.route = route_text(None, code)
