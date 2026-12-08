"""Airport and runway data from OurAirports (public domain).

The full CSVs are downloaded once into the cache directory and reduced to a
small index of airports (large/medium/small) that is quick to load on a Pi Zero.
"""

from __future__ import annotations

import csv
import logging
import re
import time
from dataclasses import dataclass
from pathlib import Path

from .. import geo
from .http import FetchError, Http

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


SURFACES = [  # OurAirports surface code prefix -> plain words (codes vary a lot between sources)
    ("ASP", "asphalt"), ("BIT", "asphalt"), ("CON", "concrete"), ("PEM", "asphalt and concrete"),
    ("TURF", "grass"), ("GRS", "grass"), ("GRASS", "grass"), ("GRV", "gravel"), ("GRAVEL", "gravel"),
    ("DIRT", "dirt"), ("SAND", "sand"), ("WATER", "water"), ("SNOW", "snow"), ("ICE", "ice"),
]


def surface_text(code: str) -> str:
    """'ASPH-G' -> 'asphalt, grooved'; unknown codes are shown as they are."""
    c = code.strip().upper()
    if not c:
        return ""
    main, _, extra = c.partition("-")
    words = next((w for prefix, w in SURFACES if main.startswith(prefix)), code.strip().lower())
    if extra == "G":
        words += ", grooved"
    return words


@dataclass
class Runway:
    le_ident: str
    he_ident: str
    le: tuple[float, float] | None  # threshold positions; None if the data has none
    he: tuple[float, float] | None
    width_ft: float
    length_ft: float | None = None
    surface: str = ""  # OurAirports code, e.g. "ASPH-G"
    lighted: bool = False

    @property
    def name(self) -> str:
        """'06/24', or just one end if that's all there is."""
        return "/".join(x for x in (self.le_ident, self.he_ident) if x)


RUNWAY_RETRY_S = 6 * 3600  # after a failed runway download, wait this long before trying again


class AirportDB:
    def __init__(self, airports: list[Airport], runways_csv: Path | None = None):
        self.airports = airports
        self.runways_csv = runways_csv
        self._runways: dict[str, list[Runway]] = {}
        # set by load(): where the runway file lives and how to refresh it
        self._runways_path: Path | None = runways_csv
        self._http: Http | None = None
        self._runway_max_age_s = 7 * 86400.0
        self._next_try = 0.0
        self._by_code: dict[str, Airport] = {}
        # Prefer bigger airports when codes collide (IATA codes are reused by tiny strips).
        for a in sorted(airports, key=lambda a: a.rank):
            for code in (a.ident, a.icao, a.iata):
                if code:
                    self._by_code[code.upper()] = a

    # ---- loading

    @classmethod
    def load(cls, cache_dir: Path, http: Http | None = None, runway_max_age_s: float = 7 * 86400) -> "AirportDB":
        """Load the airport index (downloading it once if missing) and the runway
        list, which is downloaded again once it's older than `runway_max_age_s`.
        Without `http` (offline), whatever is in the cache is used as it is."""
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
        db = cls(read_index(index), runways if runways.exists() else None)
        db._runways_path, db._http, db._runway_max_age_s = runways, http, runway_max_age_s
        db.refresh_runways()
        return db

    def refresh_runways(self, now: float | None = None) -> bool:
        """Download the runway list if it's missing or older than the configured
        age. Cheap to call often: it only looks at the file's date. On failure the
        old file is kept and the download isn't retried for a few hours.
        Returns True if a new list was downloaded."""
        path, http = self._runways_path, self._http
        if path is None or http is None:
            return False
        now = time.time() if now is None else now
        if path.exists() and now - path.stat().st_mtime < self._runway_max_age_s:
            return False
        if now < self._next_try:
            return False
        log.info("downloading OurAirports runway list (~4 MB)…")
        try:
            http.download(BASE + "runways.csv", path)
        except FetchError as e:
            self._next_try = now + RUNWAY_RETRY_S
            log.warning("runway list: %s (keeping the old one)" if path.exists() else "runway list: %s", e)
            return False
        self.runways_csv = path
        self._runways.clear()
        return True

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
        """Open runways at an airport, longest first. Read once per airport and kept
        (the file is ~4 MB, slow to scan on a Pi Zero)."""
        if not self.runways_csv:
            return []
        if ident not in self._runways:
            self._runways[ident] = sorted(_read_runways(self.runways_csv, ident),
                                          key=lambda r: -(r.length_ft or 0))
        return self._runways[ident]


def _num(v: str) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _read_runways(path: Path, ident: str) -> list[Runway]:
    out = []
    with open(path, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r["airport_ident"] != ident or r.get("closed") == "1":
                continue
            lat1, lon1 = _num(r["le_latitude_deg"]), _num(r["le_longitude_deg"])
            lat2, lon2 = _num(r["he_latitude_deg"]), _num(r["he_longitude_deg"])
            ends = None not in (lat1, lon1, lat2, lon2)
            out.append(Runway(r["le_ident"], r["he_ident"], (lat1, lon1) if ends else None,
                              (lat2, lon2) if ends else None, _num(r.get("width_ft")) or 100,
                              _num(r.get("length_ft")), r.get("surface", ""), r.get("lighted") == "1"))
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
