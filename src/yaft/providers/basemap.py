"""Map outlines (water, major roads, runways) from OpenStreetMap via Overpass.

Built once per stop (ideally on a laptop with `python -m yaft prefetch`, then
copied to the Pi) and stored as small JSON files. Coordinates are stored as
east/north offsets in NM from the stop's centre, pre-simplified for each zoom
radius, so the Pi only has to scale and rotate them.
"""

from __future__ import annotations

import json
import logging
import math
from dataclasses import dataclass, field
from pathlib import Path

from .. import geo
from ..zoom import radius_rungs
from .airports import AirportDB
from .http import FetchError, Http

log = logging.getLogger(__name__)

OVERPASS_SERVERS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
]
MAP_PX = 480
FORMAT_VERSION = 1

Line = list[tuple[float, float]]


@dataclass
class Layer:
    water_areas: list[Line] = field(default_factory=list)
    water_lines: list[Line] = field(default_factory=list)
    roads: list[Line] = field(default_factory=list)
    runways: list[Line] = field(default_factory=list)


@dataclass
class Basemap:
    key: str
    center: tuple[float, float]
    layers: dict[float, Layer]  # by rung radius (NM)

    def layer_for(self, radius_nm: float) -> Layer:
        if not self.layers:
            return Layer()
        # the most detailed layer that was simplified for this radius or a larger one
        fits = [r for r in self.layers if r >= radius_nm - 1e-6]
        return self.layers[min(fits) if fits else max(self.layers)]


def _query(lat: float, lon: float, radius_nm: float) -> str:
    # a bounding box is much cheaper for the server than `around`
    dlat = radius_nm * 1.05 / 60
    dlon = dlat / max(0.1, math.cos(math.radians(lat)))
    a = f"({lat - dlat:.4f},{lon - dlon:.4f},{lat + dlat:.4f},{lon + dlon:.4f})"
    return f"""[out:json][timeout:180];
(
  way["natural"="water"]["name"]{a};
  relation["natural"="water"]["name"]{a};
  way["natural"="coastline"]{a};
  way["waterway"="river"]["name"]{a};
  way["highway"~"^(motorway|trunk)$"]{a};
  way["aeroway"="runway"]{a};
);
out geom qt;"""


def _ways(data: dict):
    """Yield (tags, [(lat, lon), ...]) for every way, including relation members."""
    for el in data.get("elements", []):
        tags = el.get("tags", {})
        if el["type"] == "way" and "geometry" in el:
            yield tags, [(p["lat"], p["lon"]) for p in el["geometry"] if p]
        elif el["type"] == "relation":
            for m in el.get("members", []):
                if m.get("type") == "way" and m.get("role") in ("outer", "") and m.get("geometry"):
                    yield tags, [(p["lat"], p["lon"]) for p in m["geometry"] if p]


def build(key: str, lat: float, lon: float, min_radius_nm: float, max_radius_nm: float,
          http: Http, airports: AirportDB | None = None, airport_ident: str | None = None) -> dict:
    proj = geo.Projection(lat, lon, max_radius_nm, MAP_PX)
    query = _query(lat, lon, max_radius_nm)
    res = None
    for server in OVERPASS_SERVERS:
        try:
            res = http.get(server, ttl=3600, method="POST", form={"data": query}, timeout=200,
                           fixture=f"overpass_{key}")
            break
        except FetchError as e:
            log.warning("overpass: %s", str(e)[:200])
    if res is None:
        raise FetchError("all Overpass servers failed")
    raw = Layer()
    for tags, pts in _ways(res.data):
        line = [proj.xy_nm(a, b) for a, b in pts]
        if len(line) < 2:
            continue
        if tags.get("aeroway") == "runway":
            raw.runways.append(line)
        elif tags.get("highway"):
            raw.roads.append(line)
        elif tags.get("waterway") or tags.get("natural") == "coastline":
            raw.water_lines.append(line)
        elif line[0] == line[-1]:
            raw.water_areas.append(line)
        else:
            raw.water_lines.append(line)  # relation member pieces: draw as outlines

    has_home_runway = any(abs(x) < 3 and abs(y) < 3 for r in raw.runways for x, y in r)
    if not has_home_runway and airports and airport_ident:
        for rw in airports.runways(airport_ident):
            if rw.le is None or rw.he is None:
                continue
            raw.runways.append([proj.xy_nm(*rw.le), proj.xy_nm(*rw.he)])

    layers = {}
    for rung in radius_rungs(min_radius_nm, max_radius_nm):
        nm_per_px = 2 * rung / MAP_PX
        tol = nm_per_px * 0.6
        lim = rung * 1.5

        def keep(line: Line) -> bool:
            return any(abs(x) < lim and abs(y) < lim for x, y in line)

        def simp(lines: list[Line], min_extent_px: float = 0) -> list[Line]:
            out = []
            for ln in lines:
                if not keep(ln):
                    continue
                if min_extent_px:
                    xs, ys = [p[0] for p in ln], [p[1] for p in ln]
                    if max(max(xs) - min(xs), max(ys) - min(ys)) < min_extent_px * nm_per_px:
                        continue
                s = geo.simplify(ln, tol)
                if len(s) >= 2:
                    out.append([(round(x, 3), round(y, 3)) for x, y in s])
            return out

        layers[str(rung)] = {
            "water_areas": simp(raw.water_areas, 3),
            "water_lines": simp(raw.water_lines, 4),
            "roads": simp(raw.roads),
            "runways": [[(round(x, 3), round(y, 3)) for x, y in r] for r in raw.runways if keep(r)],
        }
    return {"version": FORMAT_VERSION, "key": key, "center": [lat, lon], "layers": layers}


def path_for(cache_dir: Path, key: str) -> Path:
    return cache_dir / "basemap" / f"{key.replace(':', '_')}.json"


def save(cache_dir: Path, data: dict) -> Path:
    p = path_for(cache_dir, data["key"])
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, separators=(",", ":")))
    return p


def _from_data(data: dict, key: str, dx: float = 0.0, dy: float = 0.0) -> Basemap:
    def conv(lines):
        if dx == 0 and dy == 0:
            return [list(map(tuple, ln)) for ln in lines]
        return [[(x - dx, y - dy) for x, y in ln] for ln in lines]

    layers = {
        float(r): Layer(conv(L["water_areas"]), conv(L["water_lines"]), conv(L["roads"]), conv(L["runways"]))
        for r, L in data["layers"].items()
    }
    return Basemap(key, tuple(data["center"]), layers)


def _read(p: Path) -> dict | None:
    try:
        data = json.loads(p.read_text())
    except (OSError, ValueError):
        return None
    return data if data.get("version") == FORMAT_VERSION else None


def load(cache_dir: Path, key: str, lat: float, lon: float, radius_nm: float | None = None) -> Basemap | None:
    """The stop's own basemap, or (if `radius_nm` is given) a nearby stop's basemap
    shifted to this centre, when it covers the whole radius."""
    p = path_for(cache_dir, key)
    if p.exists():
        data = _read(p)
        if data and geo.distance_nm(lat, lon, *data["center"]) <= 0.5:
            return _from_data(data, key)
        log.warning("basemap %s is out of date or for a different centre; rebuild with prefetch", key)
    if radius_nm is None:
        return None
    best = None
    for other in sorted((cache_dir / "basemap").glob("*.json")) if (cache_dir / "basemap").exists() else []:
        if other == p:
            continue
        data = _read(other)
        if not data:
            continue
        d = geo.distance_nm(lat, lon, *data["center"])
        covers = max(float(r) for r in data["layers"]) - d
        if covers >= radius_nm and (best is None or d < best[0]):
            best = (d, data)
    if best is None:
        return None
    d, data = best
    # offset of this centre from the other map's centre, in the other map's NM coordinates
    dx, dy = geo.Projection(data["center"][0], data["center"][1], 1, 1).xy_nm(lat, lon)
    log.info("using %s map outlines for %s (%.1f NM away)", data["key"], key, d)
    return _from_data(data, key, dx, dy)
