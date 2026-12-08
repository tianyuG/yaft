"""METAR from aviationweather.gov, raw or decoded into short lines."""

from __future__ import annotations

from dataclasses import dataclass, field

from .http import Http

URL = "https://aviationweather.gov/api/data/metar"


@dataclass
class Metar:
    raw: str
    flight_category: str  # VFR / MVFR / IFR / LIFR / ""
    decoded: list[str] = field(default_factory=list)
    stale: bool = False


def _vis(v) -> str:
    if v is None:
        return ""
    if isinstance(v, str):
        return f"{v} SM"
    return f"{v:g} SM"


def decode(m: dict) -> list[str]:
    lines = []
    wdir, wspd, wgst = m.get("wdir"), m.get("wspd"), m.get("wgst")
    if wspd is not None:
        if wspd == 0:
            lines.append("Wind calm")
        else:
            d = "VRB" if wdir in ("VRB", None) else f"{int(wdir):03d}°"
            g = f" gust {wgst}" if wgst else ""
            lines.append(f"Wind {d} {wspd}{g} kt")
    vis = _vis(m.get("visib"))
    wx = m.get("wxString") or ""
    if vis or wx:
        lines.append("Vis " + " ".join(x for x in (vis, wx) if x))
    clouds = m.get("clouds") or []
    if not clouds and m.get("cover") in ("CLR", "SKC", "CAVOK"):
        lines.append("Sky clear")
    if clouds:
        lines.append("Sky " + " ".join(
            c["cover"] + (f"{int(c['base']) // 100:03d}" if c.get("base") is not None else "") for c in clouds))
    if m.get("temp") is not None:
        dew = m.get("dewp")
        lines.append(f"Temp {m['temp']:.0f}°C" + (f" / dew {dew:.0f}°C" if dew is not None else ""))
    if m.get("altim") is not None:
        hpa = float(m["altim"])
        lines.append(f"Altim {hpa * 0.0295300:.2f} inHg ({hpa:.0f} hPa)")
    return lines


class MetarSource:
    def __init__(self, http: Http):
        self.http = http

    def fetch(self, icao: str) -> Metar | None:
        res = self.http.get(URL, ttl=600, fixture=f"metar_{icao}", params={"ids": icao, "format": "json"})
        if not res.data:
            return None
        m = res.data[0]
        raw = m.get("rawOb", "")
        if raw.startswith("METAR "):  # the report type is implied; keep SPECI, which is informative
            raw = raw[6:]
        return Metar(raw, m.get("fltCat") or "", decode(m), res.stale)
