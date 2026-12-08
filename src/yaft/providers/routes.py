"""Flight routes (origin–destination) for airline callsigns, from adsbdb.com's
crowd-sourced database. A route is hidden when it's unknown or when the
aircraft's position doesn't fit it (stale or wrong database entry)."""

from __future__ import annotations

import logging

from .. import geo
from .aircraft import Aircraft
from .http import FetchError, Http

log = logging.getLogger(__name__)

URL = "https://api.adsbdb.com/v0/callsign/{callsign}"
TTL = 6 * 3600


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
        try:
            if not plausible(a, (o["latitude"], o["longitude"]), (d["latitude"], d["longitude"])):
                return ""
        except (KeyError, TypeError):
            return ""
        code = lambda x: x.get("iata_code") or x.get("icao_code") or "?"  # noqa: E731
        return f"{code(o)}–{code(d)}"

    def fill(self, aircraft: list[Aircraft]) -> None:
        for a in aircraft:
            if a.is_airline:
                a.route = self.lookup(a)
