"""Everything the renderer needs for one frame, gathered by the app."""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field

from ..providers.aircraft import Aircraft
from ..providers.airports import Airport, Runway
from ..providers.basemap import Layer
from ..providers.metar import Metar
from ..providers.notam import Notam
from ..providers.weather import Alert, Weather


@dataclass
class MapData:
    center: tuple[float, float]
    radius_nm: float
    radius_unit: str
    up_deg: float
    layer: Layer | None
    aircraft: list[Aircraft]
    full: set[str]  # hex ids with full datablocks
    corner_label: str  # "ROA/KROA" or "HOME"
    as_of: dt.datetime  # UTC
    stale: bool = False
    is_home: bool = False
    epicenter: tuple[float, float] | None = None
    note: str = ""  # shown after the timestamp, e.g. "quiet until 07:00"
    feed_usage: str = ""  # adsb.lol requests used/limit, e.g. "123/500"; shown after the credit


@dataclass
class PanelData:
    clock: dt.datetime | None  # local time to show; None = not synced
    clock_24h: bool
    zulu: str
    weather: Weather | None
    units_temp: str
    units_wind: str
    date_format: str = ""  # strftime format for the line under the clock; "" = no date line
    alerts: list[Alert] = field(default_factory=list)
    alert_level: str | None = None  # "severe" | "moderate" | None
    airport: Airport | None = None
    place_label: str = ""
    runways: list[Runway] = field(default_factory=list)
    metar: Metar | None = None
    metar_style: str = "raw"
    notams_enabled: bool = False
    notams: list[Notam] = field(default_factory=list)
    notam_page: int = 0  # page counter; the renderer takes it modulo the number of pages
    notam_shown: list[int] = field(default_factory=list)  # filled in by the renderer
    notam_error: bool = False
    notam_waiting: bool = False  # not fetched yet: the service limits how often we ask
    notam_overflow: str = "truncate"


@dataclass
class ScreenData:
    map: MapData
    panel: PanelData
