"""Where yaft's log goes: the console (the systemd journal on the Pi), an
optional rotating log file, and an in-memory buffer of recent lines that the
HTTP display serves at /log, so the log can be read from any browser on the
home network without logging in to the Pi."""

from __future__ import annotations

import collections
import logging
import logging.handlers
import threading
from pathlib import Path

FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"
RECENT_LINES = 1000


class RecentLines(logging.Handler):
    """Keeps the last `capacity` formatted log lines in memory."""

    def __init__(self, capacity: int = RECENT_LINES):
        super().__init__()
        self._lines: collections.deque[str] = collections.deque(maxlen=capacity)
        self._lines_lock = threading.Lock()

    def emit(self, record: logging.LogRecord) -> None:
        try:
            line = self.format(record)
        except Exception:  # noqa: BLE001
            self.handleError(record)
            return
        with self._lines_lock:
            self._lines.append(line)

    def tail(self, n: int | None = None) -> list[str]:
        with self._lines_lock:
            lines = list(self._lines)
        return lines if n is None else lines[-n:] if n > 0 else []


recent = RecentLines()


def setup(verbose: bool = False) -> None:
    """Console logging, plus the in-memory buffer (always at INFO or more detail)."""
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(level=level, format=FORMAT)
    recent.setFormatter(logging.Formatter(FORMAT))
    recent.setLevel(level)
    root = logging.getLogger()
    for h in root.handlers:  # keep the console at this level if a log file asks for more detail
        if isinstance(h, logging.StreamHandler) and h.level == logging.NOTSET:
            h.setLevel(level)
    if recent not in root.handlers:
        root.addHandler(recent)
    # urllib3 says "Starting new HTTPS connection" on every request at DEBUG
    logging.getLogger("urllib3").setLevel(logging.INFO)


def add_file(path: str | Path, level: str = "info", max_kb: int = 1024, keep: int = 3) -> Path:
    """Also write the log to `path`, rotating it at `max_kb` and keeping `keep` old files."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    handler = logging.handlers.RotatingFileHandler(path, maxBytes=max_kb * 1024, backupCount=keep,
                                                   encoding="utf-8")
    handler.setFormatter(logging.Formatter(FORMAT))
    handler.setLevel(getattr(logging, level.upper()))
    root = logging.getLogger()
    root.addHandler(handler)
    if handler.level < root.level:
        root.setLevel(handler.level)
    return path
