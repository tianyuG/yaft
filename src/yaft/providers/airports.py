"""Airport and runway data from OurAirports (public domain).

The full CSVs are downloaded once into the cache directory and reduced to a
small index of airports (large/medium/small) that is quick to load on a Pi Zero.
"""

from __future__ import annotations

import csv
import logging
import re
from dataclasses import dataclass
from pathlib import Path

from .. import geo
from .http import Http

log = logging.getLogger(__name__)

BASE = "https://davidmegginson.github.io/ourairports-data/"
TYPES = ("large_airport", "medium_airport", "small_airport")
TYPE_RANK = {"large_airport": 3, "medium_airport": 2, "small_airport": 1}
INDEX_FIELDS = ["ident", "icao", "iata", "type", "name", "lat", "lon", "country", "municipality"]


@dataclass
class Airport:
    ident: str
    icao: str
    iata: str
    type: str
    name: str
    lat: float
    lon: float
    country: str
    municipality: str

    @property
    def code_pair(self) -> str:
        """'ROA/KROA', or just the one code that exists."""
        icao = self.icao or self.ident
        return f"{self.iata}/{icao}" if self.iata else icao

    @property
    def short_name(self) -> str:
        name = self.name.split("/")[0].strip()
        name = re.sub(r"\s+Airport$", "", name)
        name = re.sub(r"\bInternational\b", "Intl", name)
        return re.sub(r"\s{2,}", " ", name).strip()

    @property
    def rank(self) -> int:
        return TYPE_RANK.get(self.type, 0)


@dataclass
class Runway:
    le_ident: str
    he_ident: str
    le: tuple[float, float]
    he: tuple[float, float]
    width_ft: float


class AirportDB:
    def __init__(self, airports: list[Airport], runways_csv: Path | None = None):
        self.airports = airports
        self.runways_csv = runways_csv
        self._by_code: dict[str, Airport] = {}
        # Prefer bigger airports when codes collide (IATA codes are reused by tiny strips).
        for a in sorted(airports, key=lambda a: a.rank):
            for code in (a.ident, a.icao, a.iata):
                if code:
                    self._by_code[code.upper()] = a

    # ---- loading

    @classmethod
    def load(cls, cache_dir: Path, http: Http | None = None) -> "AirportDB":
        d = cache_dir / "ourairports"
        index = d / "airports.index.csv"
        runways = d / "runways.csv"
        if not index.exists():
            if http is None:
                raise FileNotFoundError(f"{index} missing; run `python -m yaft prefetch`")
            raw = d / "airports.csv"
            log.info("downloading OurAirports airport list (~12 MB)…")
            http.download(BASE + "airports.csv", raw)
            build_index(raw, index)
            raw.unlink()
        if not runways.exists() and http is not None:
            log.info("downloading OurAirports runway list (~4 MB)…")
            http.download(BASE + "runways.csv", runways)
        return cls(read_index(index), runways if runways.exists() else None)

    # ---- queries

    def find(self, code: str) -> Airport | None:
        return self._by_code.get(code.strip().upper())

    def near(self, lat: float, lon: float, radius_nm: float, types=TYPES) -> list[tuple[Airport, float]]:
        """Airports within radius, as (airport, distance) sorted nearest first."""
        dlat = radius_nm / 60.0
        out = []
        for a in self.airports:
            if a.type not in types or abs(a.lat - lat) > dlat:
                continue
            d = geo.distance_nm(lat, lon, a.lat, a.lon)
            if d <= radius_nm:
                out.append((a, d))
        out.sort(key=lambda x: x[1])
        return out

    def nearest(self, lat: float, lon: float, types=("large_airport", "medium_airport")) -> Airport | None:
        for radius in (50, 150, 500, 2000):
            hits = self.near(lat, lon, radius, types)
            if hits:
                return hits[0][0]
        return None

    def runways(self, ident: str) -> list[Runway]:
        if not self.runways_csv:
            return []
        out = []
        with open(self.runways_csv, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                if r["airport_ident"] != ident or r.get("closed") == "1":
                    continue
                try:
                    le = (float(r["le_latitude_deg"]), float(r["le_longitude_deg"]))
                    he = (float(r["he_latitude_deg"]), float(r["he_longitude_deg"]))
                except ValueError:
                    continue  # no threshold coordinates
                out.append(Runway(r["le_ident"], r["he_ident"], le, he, float(r.get("width_ft") or 100)))
        return out


def build_index(raw_csv: Path, index_csv: Path) -> None:
    with open(raw_csv, newline="", encoding="utf-8") as f, open(index_csv, "w", newline="", encoding="utf-8") as out:
        w = csv.writer(out)
        w.writerow(INDEX_FIELDS)
        for r in csv.DictReader(f):
            if r["type"] not in TYPES:
                continue
            icao = r.get("icao_code") or (r["gps_code"] if len(r.get("gps_code", "")) == 4 else "")
            w.writerow([r["ident"], icao, r.get("iata_code", ""), r["type"], r["name"],
                        r["latitude_deg"], r["longitude_deg"], r["iso_country"], r.get("municipality", "")])


def read_index(index_csv: Path) -> list[Airport]:
    with open(index_csv, newline="", encoding="utf-8") as f:
        return [
            Airport(r["ident"], r["icao"], r["iata"], r["type"], r["name"], float(r["lat"]), float(r["lon"]),
                    r["country"], r["municipality"])
            for r in csv.DictReader(f)
        ]
