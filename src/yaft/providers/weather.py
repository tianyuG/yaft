"""Weather and alerts for the home location from the US National Weather Service.

Other countries can add a provider with the same `current()` / `alerts()` shape.
"""

from __future__ import annotations

import datetime as dt
import logging
import re
from dataclasses import dataclass, field

from .http import FetchError, Http

log = logging.getLogger(__name__)

API = "https://api.weather.gov"
GEOJSON = {"Accept": "application/geo+json"}
SEVERITY_RANK = {"Unknown": 0, "Minor": 1, "Moderate": 2, "Severe": 3, "Extreme": 4}


@dataclass
class Weather:
    icon: str  # one of: clear, partly, cloudy, rain, snow, thunder, fog, wind
    is_day: bool
    summary: str
    high_f: float | None
    low_f: float | None
    wind_dir_deg: float | None
    wind_kt: float | None
    gust_kt: float | None
    stale: bool = False


@dataclass
class Alert:
    event: str  # e.g. "Severe Thunderstorm Warning"
    severity: str  # Extreme / Severe / Moderate / Minor / Unknown
    headline: str
    ends: dt.datetime | None
    lines: list[str] = field(default_factory=list)  # extra detail lines (earthquakes)

    @property
    def rank(self) -> int:
        return SEVERITY_RANK.get(self.severity, 0)


# NWS icon codes: https://api.weather.gov/icons
_ICON_CODES = [
    (("tsra", "tornado", "hurricane", "tropical_storm"), "thunder"),
    (("snow", "sleet", "fzra", "blizzard", "cold"), "snow"),
    (("rain", "ra", "showers"), "rain"),
    (("fog", "haze", "smoke", "dust"), "fog"),
    (("ovc",), "cloudy"),
    (("bkn", "sct"), "partly"),
    (("few", "skc", "hot"), "clear"),
    (("wind",), "wind"),
]


def icon_from_nws(url: str) -> tuple[str, bool]:
    """'https://api.weather.gov/icons/land/night/tsra_hi,40?size=medium' → ('thunder', False)."""
    m = re.search(r"/icons/land/(day|night)/([^?]+)", url or "")
    if not m:
        return "cloudy", True
    is_day = m.group(1) == "day"
    first = m.group(2).split("/")[0].split(",")[0]
    for codes, icon in _ICON_CODES:
        if any(first == c or first.startswith(c + "_") for c in codes):
            if icon == "wind":
                rest = first.split("_", 1)[1] if "_" in first else ""
                return (icon_from_nws(f"/icons/land/{m.group(1)}/{rest}")[0] if rest else "clear"), is_day
            return icon, is_day
    return "cloudy", is_day


def _kmh_to_kt(v):
    return None if v is None else v * 0.539957


class NWS:
    def __init__(self, http: Http, lat: float, lon: float):
        self.http = http
        self.lat, self.lon = round(lat, 4), round(lon, 4)

    def _point(self) -> dict:
        return self.http.get(f"{API}/points/{self.lat},{self.lon}", ttl=86400, headers=GEOJSON,
                             fixture="nws_points").data["properties"]

    def current(self) -> Weather:
        p = self._point()
        fc = self.http.get(p["forecast"], ttl=1800, headers=GEOJSON, fixture="nws_forecast")
        periods = fc.data["properties"]["periods"]
        first = periods[0]
        icon, is_day = icon_from_nws(first.get("icon", ""))
        high = next((x["temperature"] for x in periods[:3] if x.get("isDaytime")), None)
        low = next((x["temperature"] for x in periods[:3] if not x.get("isDaytime")), None)
        if first.get("temperatureUnit") == "C":
            high = None if high is None else high * 9 / 5 + 32
            low = None if low is None else low * 9 / 5 + 32

        wind_dir = wind = gust = None
        stale = fc.stale
        try:
            stations = self.http.get(p["observationStations"], ttl=86400, headers=GEOJSON, fixture="nws_stations")
            station = stations.data["features"][0]["properties"]["stationIdentifier"]
            obs = self.http.get(f"{API}/stations/{station}/observations/latest", ttl=900, headers=GEOJSON,
                                fixture="nws_observation").data["properties"]
            wind_dir = obs.get("windDirection", {}).get("value")
            wind = _kmh_to_kt(obs.get("windSpeed", {}).get("value"))
            gust = _kmh_to_kt(obs.get("windGust", {}).get("value"))
        except (FetchError, KeyError, IndexError, TypeError) as e:
            log.warning("NWS observation: %s", e)
        if wind is None:  # fall back to the forecast's "10 to 15 mph" / "SW"
            nums = [int(n) for n in re.findall(r"\d+", first.get("windSpeed", ""))]
            if nums:
                wind = max(nums) * 0.868976
            wind_dir = _compass_to_deg(first.get("windDirection", ""))
        return Weather(icon, is_day, first.get("shortForecast", ""), high, low, wind_dir, wind, gust, stale)

    def alerts(self) -> list[Alert]:
        res = self.http.get(f"{API}/alerts/active", ttl=120, headers=GEOJSON, fixture="nws_alerts",
                            params={"point": f"{self.lat},{self.lon}"})
        out = []
        for f in res.data.get("features", []):
            p = f["properties"]
            ends = p.get("ends") or p.get("expires")
            out.append(Alert(
                event=p.get("event", "Alert"),
                severity=p.get("severity", "Unknown"),
                headline=p.get("headline") or "",
                ends=dt.datetime.fromisoformat(ends) if ends else None,
            ))
        out.sort(key=lambda a: -a.rank)
        return out


def _compass_to_deg(text: str) -> float | None:
    names = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"]
    return names.index(text) * 22.5 if text in names else None
