"""Which stop (aerodrome / home / earthquake) is on screen, and for how long.

Pure logic: every method takes `now` (seconds, any monotonic clock).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .config import StopSettings
from .zoom import ZoomRotator


@dataclass
class Stop:
    key: str  # e.g. "KROA", "HOME", "EQ:us7000abcd"
    kind: str  # "aerodrome" | "home" | "earthquake"
    lat: float
    lon: float
    settings: StopSettings
    max_radius_nm: float
    min_radius_nm: float
    airport: Any = None  # providers.airports.Airport for the right-hand panel
    note: Any = None  # e.g. the Earthquake that caused an override
    rotator: ZoomRotator = field(init=False)
    notam_page: int = 0  # NOTAM page counter for this visit
    last_frame: Any = None  # zoom.Frame shown by the latest full redraw

    def __post_init__(self):
        self.rotator = ZoomRotator.from_settings(
            self.min_radius_nm, self.max_radius_nm, self.settings.min_aircraft, self.settings.max_aircraft,
            self.settings.split_commercial,
        )

    def enter(self) -> None:
        self.rotator.reset()
        self.notam_page = 0
        self.last_frame = None


class Scheduler:
    def __init__(self, stops: list[Stop], now: float):
        if not stops:
            raise ValueError("no stops to show")
        self.stops = stops
        self.index = 0
        self.entered_at = now
        self.override: Stop | None = None
        self.override_until = 0.0
        self.stops[0].enter()

    @property
    def current(self) -> Stop:
        return self.override if self.override else self.stops[self.index]

    @property
    def refresh(self) -> int:
        return self.current.settings.refresh

    def _go(self, index: int, now: float) -> None:
        self.index = index % len(self.stops)
        self.entered_at = now
        self.stops[self.index].enter()

    def tick(self, now: float) -> bool:
        """Advance if the current stop's time is up. Returns True if the stop changed."""
        if self.override:
            if now < self.override_until:
                return False
            self.override = None
            self._go(self.index, now)
            return True
        if now - self.entered_at >= self.current.settings.duration and len(self.stops) > 1:
            self._go(self.index + 1, now)
            return True
        return False

    def step(self, delta: int, now: float) -> None:
        """Manual next (+1) / previous (-1). Cancels an override."""
        if self.override:
            self.override = None
            self._go(self.index, now)
        else:
            self._go(self.index + delta, now)

    def start_override(self, stop: Stop, until: float, now: float) -> None:
        stop.enter()
        self.override = stop
        self.override_until = until
        self.entered_at = now

    def next_notam_page(self, advance: bool = True) -> int:
        """The NOTAM page counter for this frame. `advance` moves on to the next
        page; otherwise the page shown last is repeated (for partial updates).
        How many NOTAMs fit on a page is up to the renderer, which wraps the
        counter round the number of pages."""
        stop = self.current
        if not advance:
            return max(0, stop.notam_page - 1)
        stop.notam_page += 1
        return stop.notam_page - 1
