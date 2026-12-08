"""Quiet hours: a daily window with fewer redraws, to spare the panel."""

from __future__ import annotations

import datetime as dt
import re

_HHMM = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


def parse_hhmm(text: str) -> dt.time | None:
    m = _HHMM.match(text.strip())
    return dt.time(int(m.group(1)), int(m.group(2))) if m else None


def in_window(t: dt.time, start: dt.time, end: dt.time) -> bool:
    """True if t is in [start, end). The window may wrap past midnight."""
    if start <= end:
        return start <= t < end
    return t >= start or t < end


def window_end(now: dt.datetime, start: dt.time, end: dt.time) -> dt.datetime | None:
    """When the current quiet window ends, or None if not in one."""
    if not in_window(now.timetz().replace(tzinfo=None), start, end):
        return None
    end_dt = now.replace(hour=end.hour, minute=end.minute, second=0, microsecond=0)
    if end_dt <= now:
        end_dt += dt.timedelta(days=1)
    return end_dt
