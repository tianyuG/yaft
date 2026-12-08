"""Optional earthquake override using the USGS real-time feed."""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

from .. import geo
from .airports import Airport, AirportDB
from .http import Http

FEED = "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/{level}_day.geojson"
_ROMAN = ["", "I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X", "XI", "XII"]


@dataclass
class Earthquake:
    id: str
    magnitude: float
    place: str
    time: dt.datetime
    lat: float
    lon: float
    mmi: float | None  # ShakeMap instrumental intensity
    cdi: float | None  # "Did You Feel It?" community intensity

    @property
    def intensity(self) -> str:
        """'MMI VII' (ShakeMap) or 'CDI V (felt)' or ''."""
        if self.mmi:
            return f"MMI {_ROMAN[max(1, min(12, round(self.mmi)))]}"
        if self.cdi:
            return f"CDI {_ROMAN[max(1, min(12, round(self.cdi)))]} (felt)"
        return ""


def parse_feed(data: dict) -> list[Earthquake]:
    out = []
    for f in data.get("features", []):
        p, c = f["properties"], f["geometry"]["coordinates"]
        if p.get("mag") is None or p.get("type", "earthquake") != "earthquake":
            continue
        out.append(Earthquake(
            f["id"], float(p["mag"]), p.get("place") or "",
            dt.datetime.fromtimestamp(p["time"] / 1000, dt.timezone.utc),
            c[1], c[0], p.get("mmi"), p.get("cdi"),
        ))
    return out


def pick_airport(quake: Earthquake, db: AirportDB, radius_nm: float) -> tuple[Airport, float] | None:
    """Largest airport within radius of the epicentre; nearest breaks ties."""
    hits = db.near(quake.lat, quake.lon, radius_nm)
    if not hits:
        return None
    return max(hits, key=lambda h: (h[0].rank, -h[1]))


def find_trigger(quakes: list[Earthquake], db: AirportDB, *, min_magnitude: float, airport_radius_nm: float,
                 home: tuple[float, float], home_radius_nm: float, max_age: dt.timedelta,
                 now: dt.datetime) -> tuple[Earthquake, Airport, float] | None:
    """The strongest qualifying recent quake, with the airport to show."""
    best = None
    for q in sorted(quakes, key=lambda q: -q.magnitude):
        if q.magnitude < min_magnitude or now - q.time > max_age:
            continue
        if home_radius_nm > 0 and geo.distance_nm(home[0], home[1], q.lat, q.lon) > home_radius_nm:
            continue
        hit = pick_airport(q, db, airport_radius_nm)
        if hit:
            best = (q, hit[0], hit[1])
            break
    return best


class USGS:
    def __init__(self, http: Http, min_magnitude: float):
        self.http = http
        # USGS publishes feeds of M2.5+ and M4.5+; use the smallest one that covers the threshold.
        self.url = FEED.format(level="4.5" if min_magnitude >= 4.5 else "2.5")

    def fetch(self) -> list[Earthquake]:
        return parse_feed(self.http.get(self.url, ttl=120, fixture="usgs").data)
