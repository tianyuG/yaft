"""A count of requests per UTC day that survives restarts, and a limit on it."""

from __future__ import annotations

import datetime as dt
import json
import logging
import time
from pathlib import Path

from .http import RateLimited

log = logging.getLogger(__name__)


class LimitReached(RateLimited):
    """The daily limit is used up; nothing is sent until the next UTC day."""


class DailyLimit:
    """Counts requests per UTC day in a small file, so restarting yaft doesn't start over."""

    def __init__(self, limit: int, path: Path | None = None, name: str = "NOTAM"):
        self.limit = limit
        self.path = path  # None = count in memory only
        self.name = name  # whose requests, for the log
        self._counts: dict[str, int] = {}  # "2026-12-22" -> requests
        self._logged = ""  # the day the limit was last logged for

    @staticmethod
    def _today() -> str:
        return f"{dt.datetime.fromtimestamp(time.time(), dt.timezone.utc):%Y-%m-%d}"

    def _read(self) -> None:
        """Merge in the file: another yaft command may have counted requests there since."""
        if not self.path:
            return
        try:
            saved = {str(day): int(n) for day, n in json.loads(self.path.read_text()).items()}
        except FileNotFoundError:
            return
        except (OSError, ValueError, TypeError, AttributeError) as e:
            log.warning("can't read the %s request count in %s: %s", self.name, self.path, e)
            return
        for day, n in saved.items():
            self._counts[day] = max(n, self._counts.get(day, 0))

    def used(self) -> int:
        """Requests counted since 00:00 UTC."""
        self._read()
        return self._counts.get(self._today(), 0)

    def check(self) -> None:
        """Raises LimitReached if there are no requests left today."""
        if self.used() < self.limit:
            return
        message = f"daily limit of {self.limit} {self.name} requests reached; not asking again until 00:00 UTC"
        if self._logged != self._today():
            self._logged = self._today()
            log.warning("%s. Normal use stays below this, so check the log for the cause", message)
        raise LimitReached(message)

    def record(self) -> None:
        """Count one request."""
        used, today = self.used(), self._today()
        # A few days are kept because a Pi's clock can start in the past until it is set.
        self._counts = dict(sorted(self._counts.items())[-7:]) | {today: used + 1}
        if self.path:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                tmp = self.path.with_suffix(".part")
                tmp.write_text(json.dumps(self._counts))
                tmp.replace(self.path)
            except OSError as e:
                log.warning("can't save today's %s request count to %s: %s", self.name, self.path, e)

    def spend(self) -> None:
        """Count one request, before it is sent. Raises LimitReached if there are none left."""
        self.check()
        self.record()
