"""Turn the configured location text into coordinates, once, and cache it."""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path

from .http import FetchError, Http

log = logging.getLogger(__name__)

CENSUS_URL = "https://geocoding.geo.census.gov/geocoder/locations/onelineaddress"
NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"


@dataclass
class Place:
    lat: float
    lon: float
    label: str


def _looks_like_street_address(text: str) -> bool:
    return bool(re.match(r"^\s*\d+[A-Za-z]?\s+\S", text))


def geocode(text: str, http: Http, cache_dir: Path | None) -> Place:
    cache_file = cache_dir / "geocode.json" if cache_dir else None
    cache = {}
    if cache_file and cache_file.exists():
        try:
            cache = json.loads(cache_file.read_text())
        except ValueError:
            cache = {}
    if text in cache:
        c = cache[text]
        return Place(c["lat"], c["lon"], c["label"])

    place = None
    if _looks_like_street_address(text):
        try:
            res = http.get(CENSUS_URL, ttl=86400, fixture="geocode_census", params={
                "address": text, "benchmark": "Public_AR_Current", "format": "json"})
            matches = res.data.get("result", {}).get("addressMatches", [])
            if matches:
                m = matches[0]
                place = Place(m["coordinates"]["y"], m["coordinates"]["x"], m.get("matchedAddress", text))
        except (FetchError, KeyError, TypeError) as e:
            log.warning("census geocoder: %s", e)
    if place is None:
        res = http.get(NOMINATIM_URL, ttl=86400, fixture="geocode_nominatim", params={
            "q": text, "format": "jsonv2", "limit": 1, "addressdetails": 1})
        if not res.data:
            raise FetchError(f"couldn't find a place called {text!r}")
        m = res.data[0]
        place = Place(float(m["lat"]), float(m["lon"]), m.get("display_name", text))

    if cache_file:
        cache[text] = {"lat": place.lat, "lon": place.lon, "label": place.label}
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        cache_file.write_text(json.dumps(cache, indent=1))
    return place
