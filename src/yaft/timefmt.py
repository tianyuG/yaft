"""Clock text helpers."""

from __future__ import annotations

import datetime as dt
import shutil
import subprocess
import sys

_FRACTIONS = {0: "", 15: "¼", 30: "½", 45: "¾"}


def zulu_offset(offset: dt.timedelta | None) -> str:
    """Format a UTC offset as Z+4, Z-9½, Z+5¾, Z±0."""
    if offset is None:
        return "Z"
    minutes = round(offset.total_seconds() / 60)
    if minutes == 0:
        return "Z±0"
    sign = "+" if minutes > 0 else "-"
    h, m = divmod(abs(minutes), 60)
    frac = _FRACTIONS.get(m)
    if frac is None:
        return f"Z{sign}{h}:{m:02d}"
    return f"Z{sign}{h}{frac}"


def clock_text(t: dt.datetime, h24: bool) -> tuple[str, str]:
    """('14:05', '') or (' 2:05', 'PM')."""
    if h24:
        return t.strftime("%H:%M"), ""
    h = t.hour % 12 or 12
    return f"{h:>2}:{t.minute:02d}", "AM" if t.hour < 12 else "PM"


DEFAULT_DATE_FORMAT = "%-d %b %Y (%a)"


def date_text(t: dt.datetime, fmt: str) -> str:
    """The date line under the clock, e.g. "11 Dec 2026 (Fri)" for the default format.

    `fmt` is a strftime format. "%-d" (day without a leading zero) is handled here, so it
    works on every platform, not only where the C library supports it.
    """
    if not fmt:
        return ""
    return t.strftime(fmt.replace("%-d", str(t.day)))


def time_synced() -> bool:
    """True if the system clock is known to be correct (NTP-synchronised).

    Only meaningful on Linux with systemd; elsewhere assume yes.
    """
    if not sys.platform.startswith("linux") or not shutil.which("timedatectl"):
        return True
    try:
        out = subprocess.run(
            ["timedatectl", "show", "-p", "NTPSynchronized", "--value"],
            capture_output=True, text=True, timeout=5,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return True
    return out == "yes"
