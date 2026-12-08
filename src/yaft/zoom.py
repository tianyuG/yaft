"""Choosing the map radius and which aircraft get full labels.

Each redraw ("frame") shows every aircraft inside the current radius. At most
`max_aircraft` get a full datablock and the rest a reduced one. Full slots go
first to aircraft that haven't had one yet during this visit. Once every
aircraft inside the radius has had one, the next frame zooms out a step; after
the largest radius the rotation starts over.

With `split_commercial`, full labels alternate between groups: one redraw
labels airline flights, the next everything else (GA, military, ...), still
at most `max_aircraft` each. A group with nothing in range is skipped.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Target:
    key: str  # stable id, e.g. ICAO hex
    distance_nm: float
    emergency: bool = False
    commercial: bool = False


@dataclass
class Frame:
    radius_nm: float
    full: list[str]
    reduced: list[str]


def radius_rungs(min_nm: float, max_nm: float) -> list[float]:
    """Radii from min, doubling, ending at max. A rung within 25% of max is
    dropped so the last step isn't a near-duplicate (10, 20, 40, 50 → 10, 20, 50)."""
    rungs: list[float] = []
    r = min_nm
    while r < max_nm - 1e-9:
        rungs.append(r)
        r *= 2
    rungs.append(max_nm)
    if len(rungs) >= 2 and rungs[-2] > max_nm * 0.75:
        del rungs[-2]
    return rungs


@dataclass
class ZoomRotator:
    rungs: list[float]
    min_aircraft: int
    max_aircraft: int
    rung_index: int | None = None
    start_index: int = 0
    seen: set[str] = field(default_factory=set)
    split_commercial: bool = False
    commercial_turn: bool = True  # with split_commercial: which group gets full labels next

    @classmethod
    def from_settings(cls, min_nm: float, max_nm: float, min_aircraft: int, max_aircraft: int,
                      split_commercial: bool = False) -> "ZoomRotator":
        return cls(radius_rungs(min_nm, max_nm), min_aircraft, max_aircraft, split_commercial=split_commercial)

    def reset(self) -> None:
        self.rung_index = None
        self.seen.clear()
        self.commercial_turn = True

    def _starting_rung(self, targets: list[Target]) -> int:
        for i, r in enumerate(self.rungs):
            if sum(1 for t in targets if t.distance_nm <= r) >= self.min_aircraft:
                return i
        return len(self.rungs) - 1

    def next_frame(self, targets: list[Target]) -> Frame:
        targets = [t for t in targets if t.distance_nm <= self.rungs[-1]]

        if self.rung_index is None:
            self.start_index = self.rung_index = self._starting_rung(targets)
        else:
            inside = [t for t in targets if t.distance_nm <= self.rungs[self.rung_index]]
            if all(t.key in self.seen for t in inside):
                if self.rung_index + 1 < len(self.rungs):
                    self.rung_index += 1
                else:
                    self.seen.clear()
                    self.start_index = self.rung_index = self._starting_rung(targets)

        index = self.rung_index
        # An emergency anywhere within the maximum radius widens the view to include it.
        for t in targets:
            if t.emergency:
                while index + 1 < len(self.rungs) and t.distance_nm > self.rungs[index]:
                    index += 1
        radius = self.rungs[index]

        inside = sorted((t for t in targets if t.distance_nm <= radius), key=lambda t: t.distance_nm)
        emergencies = [t for t in inside if t.emergency]
        candidates = [t for t in inside if not t.emergency]
        if self.split_commercial:
            group = [t for t in candidates if t.commercial == self.commercial_turn]
            if not group:  # nothing of this kind in range: give the other kind this redraw
                group = [t for t in candidates if t.commercial != self.commercial_turn]
                self.commercial_turn = not self.commercial_turn
            candidates = group
            self.commercial_turn = not self.commercial_turn
        unseen = [t for t in candidates if t.key not in self.seen]
        seen = [t for t in candidates if t.key in self.seen]

        full = emergencies[:]
        for t in unseen + seen:
            if len(full) >= self.max_aircraft:
                break
            full.append(t)
        full_keys = [t.key for t in full]
        self.seen.update(full_keys)
        full_set = set(full_keys)
        reduced = [t.key for t in inside if t.key not in full_set]
        return Frame(radius, full_keys, reduced)
