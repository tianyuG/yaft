"""The local NOTAM database: what the display reads, and `notam_sync` keeps current."""

from __future__ import annotations

import codecs
import datetime as dt
import json
import re
import sqlite3
import time
import zlib
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from itertools import islice
from pathlib import Path
from typing import BinaryIO

from .http import FetchError

DAY = 86400


class NotReady(Exception):
    """The database doesn't hold a current set of NOTAMs (yet)."""


@dataclass
class Notam:
    number: str  # e.g. "12/034"
    text: str
    start: dt.datetime | None
    end: dt.datetime | None  # None = permanent / estimated


# --------------------------------------------------------------------------
# reading the service's replies, which can be far bigger than a Pi Zero's memory


def _chunks(f: BinaryIO, size: int = 1 << 16) -> Iterator[bytes]:
    """The file's contents, unzipped if need be."""
    data = f.read(size)
    if not data.startswith(b"\x1f\x8b"):
        while data:
            yield data
            data = f.read(size)
        return
    unzip = zlib.decompressobj(31)
    while data:
        try:
            yield unzip.decompress(data, size)
        except zlib.error as e:
            raise FetchError(f"NOTAM service: damaged file ({e})") from e
        data = unzip.unconsumed_tail
        if unzip.eof and (rest := unzip.unused_data or f.read(size)):  # several zipped parts in a row
            unzip, data = zlib.decompressobj(31), rest
        elif not data:
            data = f.read(size)
    if not unzip.eof:
        raise FetchError("NOTAM service: the file ends too early")


_CORE = re.compile(r'"coreNOTAMData"\s*:\s*(?=\{)')
_LONGEST = 8 << 20  # characters; no NOTAM comes near this


def read_notams(f: BinaryIO, may_be_empty: bool = False) -> Iterator[dict]:
    """Each NOTAM's `coreNOTAMData` in a GEOJSON reply or file, one at a time. Whatever is
    wrapped around the NOTAMs is skipped, so it doesn't matter how the file lists them."""
    decode = codecs.getincrementaldecoder("utf-8")("replace").decode
    parse = json.JSONDecoder().raw_decode
    head = buf = ""
    found = 0
    for chunk in _chunks(f):
        buf += decode(chunk)
        head = head or buf[:300]
        pos = 0
        while m := _CORE.search(buf, pos):
            try:
                core, pos = parse(buf, m.end())
            except ValueError:  # the rest of it is in the next chunk
                pos = m.start()
                break
            found += 1
            yield core
        else:
            pos = max(pos, len(buf) - 40)  # keep a key that may be cut in half
        buf = buf[pos:]
        if len(buf) > _LONGEST:
            raise FetchError("NOTAM service: unreadable NOTAM data")
    if _CORE.search(buf):
        raise FetchError("NOTAM service: the reply ends in the middle of a NOTAM")
    if not found and not (may_be_empty and re.search(r'"status"\s*:\s*"Success"', head)):
        raise FetchError(f"NOTAM service: no NOTAMs in the reply, which starts {head!r}")


def _epoch(v) -> float | None:
    if not v or v == "PERM":
        return None
    try:
        t = dt.datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        return None
    return (t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)).timestamp()


COLUMNS = ("id", "class", "number", "location", "icao", "starts", "ends", "updated", "text")


def _row(core: dict) -> tuple | None:
    n = core.get("notam") or {}
    if n.get("type") == "C":  # only announces that another NOTAM is cancelled
        return None
    text = n.get("text")
    for t in core.get("notamTranslation") or []:
        text = text or t.get("simpleText") or t.get("formattedText")
    text = " ".join((text or "").split())
    if not text:
        return None
    ends, cancelled = _epoch(n.get("effectiveEnd")), _epoch(n.get("cancelationDate"))
    if cancelled is not None and (ends is None or cancelled < ends):
        ends = cancelled
    number, where = n.get("number") or "", n.get("location") or ""
    return (n.get("id") or f"{where} {number}", n.get("classification") or "", number, where,
            n.get("icaoLocation") or "", _epoch(n.get("effectiveStart")), ends,
            _epoch(n.get("lastUpdated")) or 0, text)


# --------------------------------------------------------------------------

_TABLES = """
CREATE TABLE IF NOT EXISTS notams (id TEXT PRIMARY KEY, class TEXT, number TEXT, location TEXT, icao TEXT,
    starts REAL, ends REAL, updated REAL, text TEXT, load REAL);
CREATE INDEX IF NOT EXISTS by_location ON notams (location);
CREATE INDEX IF NOT EXISTS by_icao ON notams (icao);
CREATE TABLE IF NOT EXISTS classes (name TEXT PRIMARY KEY, loaded REAL, covered REAL, newest REAL);
CREATE TABLE IF NOT EXISTS tries (name TEXT, at REAL);
CREATE TABLE IF NOT EXISTS settings (name TEXT PRIMARY KEY, value);
"""
_UPSERT = f"""
INSERT INTO notams ({", ".join(COLUMNS)}, load) VALUES ({", ".join("?" * len(COLUMNS))}, ?)
ON CONFLICT (id) DO UPDATE SET load = max(load, excluded.load), {", ".join(
    f"{c} = CASE WHEN excluded.updated >= updated THEN excluded.{c} ELSE {c} END" for c in COLUMNS[1:])}
"""


class NotamDB:
    """One connection; each thread opens its own. `server` is where the NOTAMs come from:
    ids differ between the FAA's servers, so another server's NOTAMs are thrown away."""

    def __init__(self, path: Path | str, server: str = ""):
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, timeout=30, isolation_level=None)
        self.db.execute("PRAGMA journal_mode = WAL")  # reading goes on during a full load
        self.db.execute("PRAGMA synchronous = NORMAL")
        self.db.executescript(_TABLES)
        if server and self.get("server") != server:
            with self._transaction():
                for table in ("notams", "classes", "tries", "settings"):
                    self.db.execute(f"DELETE FROM {table}")
                self.set("server", server)

    def __enter__(self) -> "NotamDB":
        return self

    def __exit__(self, *exc) -> None:
        self.db.close()

    def _transaction(self) -> "_Transaction":
        return _Transaction(self.db)

    def _one(self, sql: str, *args):
        row = self.db.execute(sql, args).fetchone()
        return row[0] if row else None

    def get(self, name: str):
        return self._one("SELECT value FROM settings WHERE name = ?", name)

    def set(self, name: str, value) -> None:
        self.db.execute("REPLACE INTO settings VALUES (?, ?)", (name, value))

    def free(self, name: str, now: float, longest: float) -> bool:
        """Whether the reserved time is over. One further off than `longest` doesn't count:
        it is from a clock that was wrong, or from before the interval was shortened."""
        return not now < float(self.get(name) or 0) <= now + longest

    def claim(self, name: str, now: float, seconds: float, longest: float) -> bool:
        """Reserve the next request, unless another process has just done so."""
        with self._transaction():
            if not self.free(name, now, longest):
                return False
            self.set(name, now + seconds)
            return True

    # ---- how current each classification is

    def loads(self, name: str) -> tuple[float | None, list[float]]:
        """When the latest full load started, and when all recent attempts did."""
        return (self._one("SELECT loaded FROM classes WHERE name = ?", name),
                [at for at, in self.db.execute("SELECT at FROM tries WHERE name = ?", (name,))])

    def add_try(self, name: str, at: float) -> None:
        self.db.execute("DELETE FROM tries WHERE at < ?", (at - 2 * DAY,))
        self.db.execute("INSERT INTO tries VALUES (?, ?)", (name, at))

    def newest(self, name: str) -> float | None:
        """The latest change in the classification's latest full load."""
        return self._one("SELECT newest FROM classes WHERE name = ?", name)

    def loaded(self, name: str, at: float, covers: float) -> None:
        """A full load that includes all changes up to `covers`."""
        self.db.execute("UPDATE classes SET loaded = ?, covered = max(coalesce(covered, 0), ?) WHERE name = ?",
                        (at, covers, name))

    def oldest_cover(self) -> float | None:
        """All changes up to this time are in, for every classification loaded so far."""
        return self._one("SELECT min(covered) FROM classes")

    def covered(self, since: float, until: float) -> None:
        """All changes between these times are in. A classification with a gap before `since`
        no longer counts as current until its next full load."""
        self.db.execute("UPDATE classes SET covered = CASE WHEN covered >= ? THEN ? END", (since, until))

    # ---- NOTAMs

    def _put(self, cores: Iterable[dict], load: float) -> tuple[int, float, set[str]]:
        count, newest, classes = 0, 0.0, set()
        try:
            rows = filter(None, map(_row, cores))
            while batch := list(islice(rows, 500)):
                self.db.executemany(_UPSERT, [(*r, load) for r in batch])
                count += len(batch)
                newest = max(newest, *(r[7] for r in batch), 0)
                classes.update(r[1] for r in batch)
        except (AttributeError, TypeError) as e:
            raise FetchError(f"NOTAM service: a NOTAM in an unexpected shape ({e})") from e
        return count, newest, classes

    def apply(self, cores: Iterable[dict]) -> int:
        """Add or update NOTAMs."""
        with self._transaction():
            return self._put(cores, 0)[0]

    def replace_all(self, name: str, cores: Iterable[dict], at: float) -> int:
        """A classification's full set: also drops what is no longer in it, except changes
        newer than the file. If reading it fails part-way, nothing changes."""
        with self._transaction():
            count, newest, classes = self._put(cores, at)
            for c in classes:
                self.db.execute("DELETE FROM notams WHERE class = ? AND load < ? AND updated < ?", (c, at, newest))
            self.db.execute("DELETE FROM notams WHERE ends < ?", (at - 2 * DAY,))
            self.db.execute("INSERT INTO classes (name, newest) VALUES (?, ?) "
                            "ON CONFLICT (name) DO UPDATE SET newest = excluded.newest", (name, newest))
        return count

    def fetch(self, airport: str, now: dt.datetime | None = None) -> list[Notam]:
        """NOTAMs in effect at `now` (default: the current time), newest first."""
        us = len(airport) != 4 or airport.startswith(("K", "P", "TI", "TJ"))
        local = airport[1:] if us and airport[0] == "K" else airport  # KROA is ROA to the FAA
        for name in ("DOMESTIC", "FDC") if us else ("INTERNATIONAL",):
            covered = self._one("SELECT covered FROM classes WHERE name = ?", name)
            if covered is None or time.time() - covered > DAY:
                raise NotReady(f"no current {name} NOTAMs yet")
        rows = self.db.execute("SELECT class, number, text, starts, ends FROM notams WHERE location IN (?1, ?2) OR icao = ?2 "
                               "ORDER BY starts DESC, number DESC", (local, airport)).fetchall()
        # A US airport's international NOTAMs only repeat its domestic ones.
        domestic = any(r[0] in ("DOM", "FDC") for r in rows)
        t = (now or dt.datetime.now(dt.timezone.utc)).timestamp()
        return [Notam(number, text, _time(starts), _time(ends)) for c, number, text, starts, ends in rows
                if not (domestic and c == "INTL") and (starts is None or starts <= t) and (ends is None or ends >= t)]


def _time(epoch: float | None) -> dt.datetime | None:
    return None if epoch is None else dt.datetime.fromtimestamp(epoch, dt.timezone.utc)


class _Transaction:
    def __init__(self, db: sqlite3.Connection):
        self.db = db

    def __enter__(self):
        self.db.execute("BEGIN IMMEDIATE")

    def __exit__(self, exc_type, *exc):
        self.db.execute("ROLLBACK" if exc_type else "COMMIT")


def fixture_db(path: Path) -> NotamDB:
    """An in-memory database holding one recorded reply, for offline renders."""
    db = NotamDB(":memory:")
    with open(path, "rb") as f:
        db.apply(read_notams(f))
    db.db.executemany("INSERT INTO classes (name, covered) VALUES (?, ?)",
                      [(name, 1e12) for name in ("DOMESTIC", "FDC", "INTERNATIONAL")])
    return db
