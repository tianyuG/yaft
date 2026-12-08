"""Distances, bearings, unit conversion and the map projection."""

from __future__ import annotations

import math

EARTH_RADIUS_NM = 3440.065

_TO_NM = {"nm": 1.0, "mi": 0.868976, "km": 0.539957}


def to_nm(value: float, unit: str) -> float:
    return value * _TO_NM[unit]


def from_nm(value: float, unit: str) -> float:
    return value / _TO_NM[unit]


def distance_nm(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_NM * math.asin(min(1.0, math.sqrt(a)))


def bearing_deg(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    x = math.sin(dl) * math.cos(p2)
    y = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return math.degrees(math.atan2(x, y)) % 360


def compass_point(bearing: float, points: int = 8) -> str:
    names8 = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]
    names16 = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"]
    names = names16 if points == 16 else names8
    step = 360 / len(names)
    return names[int((bearing % 360 + step / 2) // step) % len(names)]


class Projection:
    """Azimuthal-equidistant projection centred on a point.

    Distances and bearings from the centre are exact, so range rings are true
    circles. `up_deg` is the true bearing that points to the top of the map.
    """

    def __init__(self, lat: float, lon: float, radius_nm: float, size_px: int, up_deg: float = 0.0, margin_px: int = 0):
        self.lat, self.lon = lat, lon
        self.radius_nm = radius_nm
        self.size = size_px
        self.up = up_deg
        self.cx = self.cy = size_px / 2
        self.px_per_nm = (size_px / 2 - margin_px) / radius_nm
        self._cos_lat0 = math.cos(math.radians(lat))
        self._sin_lat0 = math.sin(math.radians(lat))

    def xy_nm(self, lat: float, lon: float) -> tuple[float, float]:
        """East/north offset in NM from the centre (before rotation)."""
        d = distance_nm(self.lat, self.lon, lat, lon)
        if d < 1e-9:
            return 0.0, 0.0
        b = math.radians(bearing_deg(self.lat, self.lon, lat, lon))
        return d * math.sin(b), d * math.cos(b)

    def nm_to_px(self, east: float, north: float) -> tuple[float, float]:
        # A point at true bearing b sits at screen angle (b - up).
        r = math.radians(self.up)
        x = east * math.cos(r) - north * math.sin(r)
        y = east * math.sin(r) + north * math.cos(r)
        return self.cx + x * self.px_per_nm, self.cy - y * self.px_per_nm

    def project(self, lat: float, lon: float) -> tuple[float, float]:
        return self.nm_to_px(*self.xy_nm(lat, lon))

    def screen_angle(self, true_bearing: float) -> float:
        """Convert a true bearing to a direction on screen (0 = up, clockwise)."""
        return (true_bearing - self.up) % 360


def fast_xy_nm(lat0: float, lon0: float, lat: float, lon: float) -> tuple[float, float]:
    """Cheap local east/north offset (equirectangular). Fine for map outlines."""
    return (lon - lon0) * 60.0 * math.cos(math.radians(lat0)), (lat - lat0) * 60.0


def simplify(points: list[tuple[float, float]], tolerance: float) -> list[tuple[float, float]]:
    """Douglas-Peucker line simplification (iterative, no recursion limit)."""
    n = len(points)
    if n < 3 or tolerance <= 0:
        return list(points)
    keep = [False] * n
    keep[0] = keep[-1] = True
    stack = [(0, n - 1)]
    tol2 = tolerance * tolerance
    while stack:
        i, j = stack.pop()
        (x1, y1), (x2, y2) = points[i], points[j]
        dx, dy = x2 - x1, y2 - y1
        seg2 = dx * dx + dy * dy
        best, best_k = -1.0, -1
        for k in range(i + 1, j):
            px, py = points[k]
            if seg2 == 0:
                d2 = (px - x1) ** 2 + (py - y1) ** 2
            else:
                t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / seg2))
                d2 = (px - x1 - t * dx) ** 2 + (py - y1 - t * dy) ** 2
            if d2 > best:
                best, best_k = d2, k
        if best > tol2:
            keep[best_k] = True
            stack.append((i, best_k))
            stack.append((best_k, j))
    return [p for p, k in zip(points, keep) if k]
