"""Keeps the local NOTAM database current from the FAA's NOTAM Management Service (NMS-API).

The FAA expects clients to load the full set of NOTAMs once a day, keep it in a local
database, and then ask only for what has changed, every 3 minutes at most (yaft: every
hour unless `notam_interval` says otherwise). This does that, on a thread of its own
because a full load can take a Pi Zero minutes:

- Full load: one compressed GeoJSON file per classification, which the FAA counts as one
  load together. Each at most once in any 24 hours; that is in the database, so restarts
  don't repeat it. On the production server they are 3 minutes apart, like all requests.
- Changes: `lastUpdatedDate` with a minute's overlap. The service looks back 24 hours at
  most; after a longer gap the full load, by then due again, starts over.
- As a safeguard, a daily limit stops all requests should this pacing ever go wrong.
"""

from __future__ import annotations

import base64
import datetime as dt
import json
import logging
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

from .http import FetchError, Http, RateLimited
from .notam import NotamDB, read_notams

log = logging.getLogger(__name__)

STAGING = "https://api-staging.cgifederal-aim.com"
PRODUCTION = "https://api-nms.aim.faa.gov"

DAY = 86400
MIN_INTERVAL = 3  # minutes; the FAA allows one request for changes every 3 minutes at most
MAX_INTERVAL = 12 * 60  # comfortably within the 24 hours the service looks back
OVERLAP = 60  # seconds that consecutive requests for changes overlap, as the FAA advises
LOOK_BACK = DAY - 120  # the service refuses more than 24 hours
LOAD_EVERY = DAY + 300  # the FAA allows one full load every 24 hours at most
LOAD_TRIES = 3  # per classification in 24 hours, when the download doesn't complete
LOAD_RETRY = 1800  # seconds between those
FILE_AGE = 3600  # allowance for the classifications' files not being made at the same moment
PAUSE = 1.1  # staging takes one request a second
# LOCAL_MILITARY is left out: the FAA says there are none. Any that appear come with the changes.
CLASSIFICATIONS = ("DOMESTIC", "FDC", "INTERNATIONAL", "MILITARY")


def normal_day(interval: int) -> int:
    """Requests in a day without trouble: for changes, sign-ins (a token lasts half an hour)
    and the full load."""
    changes = 1440 // interval
    return changes + min(changes, 50) + 2 * len(CLASSIFICATIONS) + 1


def default_limit(interval: int) -> int:
    """Room for a normal day and some retries: 101 requests at 60 minutes, 703 at 3."""
    return normal_day(interval) * 5 // 4 + 30


def host_url(url: str) -> str:
    """Just scheme and host, so the longer addresses in the FAA's email work too."""
    parts = urlsplit(url.strip())
    return f"{parts.scheme}://{parts.netloc}"


class LimitReached(RateLimited):
    """The daily limit is used up; nothing is sent until the next UTC day."""


class DailyLimit:
    """Counts requests per UTC day in a small file, so restarting yaft doesn't start over."""

    def __init__(self, limit: int, path: Path | None = None):
        self.limit = limit
        self.path = path  # None = count in memory only
        self._counts: dict[str, int] = {}  # "2026-12-22" -> requests
        self._logged = ""  # the day the limit was last logged for

    def _read(self) -> None:
        """Merge in the file: `yaft notams` may have counted requests there since."""
        try:
            saved = {str(day): int(n) for day, n in json.loads(self.path.read_text()).items()}
        except FileNotFoundError:
            return
        except (OSError, ValueError, TypeError, AttributeError) as e:
            log.warning("notams: can't read the request count in %s: %s", self.path, e)
            return
        for day, n in saved.items():
            self._counts[day] = max(n, self._counts.get(day, 0))

    def spend(self) -> None:
        """Count one request, before it is sent. Raises LimitReached if there are none left."""
        if self.path:
            self._read()
        today = f"{dt.datetime.now(dt.timezone.utc):%Y-%m-%d}"
        used = self._counts.get(today, 0)
        if used >= self.limit:
            message = f"daily limit of {self.limit} NOTAM requests reached; not asking again until 00:00 UTC"
            if self._logged != today:
                self._logged = today
                log.warning("notams: %s. Normal use stays below this, so check the log for the cause", message)
            raise LimitReached(message)
        # A few days are kept because a Pi's clock can start in the past until it is set.
        self._counts = dict(sorted(self._counts.items())[-7:]) | {today: used + 1}
        if self.path:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                tmp = self.path.with_suffix(".part")
                tmp.write_text(json.dumps(self._counts))
                tmp.replace(self.path)
            except OSError as e:
                log.warning("notams: can't save today's request count to %s: %s", self.path, e)


class NotamSync:
    def __init__(self, http: Http, url: str, client_id: str, client_secret: str, db_path: Path, *,
                 interval: int = 60, limit: DailyLimit | None = None, pause=time.sleep):
        self.http = http  # not shared with the main thread
        self.url = host_url(url)
        self.db_path = db_path
        self.failed = False  # the latest attempt failed
        self._basic = base64.b64encode(f"{client_id}:{client_secret}".encode()).decode()
        self._every = interval * 60  # seconds between requests for changes
        self._limit = limit or DailyLimit(default_limit(interval))
        self._pause = pause
        self._token = ""
        self._token_until = 0.0  # time.monotonic()
        self._failures = 0  # in a row
        self._gap = 0 if self.url == STAGING else MIN_INTERVAL * 60  # seconds between a full load's files
        self._unreadable: set[str] = set()  # downloads that this version of yaft can't read

    # ---- requests

    def _authorize(self) -> str:
        if not self._token or time.monotonic() >= self._token_until:
            self._limit.spend()
            try:
                data = self.http.request("POST", f"{self.url}/v1/auth/token",
                                         headers={"Authorization": f"Basic {self._basic}"},
                                         form={"grant_type": "client_credentials"})
            except FetchError as e:
                if e.status in (400, 401, 403):
                    raise FetchError(f"{urlsplit(self.url).netloc} refused the client_id and client_secret in "
                                     f"secrets.toml (staging and production have separate ones). {e}") from e
                raise
            if not data.get("access_token"):
                raise FetchError("NOTAM service: the sign-in reply had no access token")
            self._token = data["access_token"]
            self._token_until = time.monotonic() + float(data.get("expires_in") or 1799) - 60
            self._pause(PAUSE)
        return self._token

    def _get(self, url: str, **kw):
        headers = {"nmsResponseFormat": "GEOJSON"}
        if host_url(url) == self.url:  # never hand the token to another server
            headers["Authorization"] = f"Bearer {self._authorize()}"
        self._limit.spend()
        try:
            return self.http.request("GET", url, headers=headers, **kw)
        except FetchError as e:
            if e.status == 401:
                self._token = ""  # sign in again next time
            raise
        finally:
            self._pause(PAUSE)

    # ---- the two kinds of update

    def _file(self, name: str) -> Path:
        return self.db_path.with_name(f"{self.db_path.stem}-{name}.download")

    def _due(self, db: NotamDB, now: float) -> str | None:
        """What to do next: a classification to load, "changes" or nothing."""
        for name in CLASSIFICATIONS:
            if name not in self._unreadable and db.get(f"unread {name}"):
                return name
            pulled = float(db.get(f"pulled {name}") or 0)
            tries = [t for t in db.tries(name) if abs(now - t) < DAY]
            if abs(now - pulled) >= LOAD_EVERY and len(tries) < LOAD_TRIES and (
                    not tries or now - max(tries) >= LOAD_RETRY):
                return name
        if db.oldest_cover() is not None and db.free("next_changes", now, self._every):
            return "changes"
        return None

    def _pull(self, db: NotamDB, name: str) -> None:
        """Download a classification's file. Once that is complete it counts as the day's pull,
        so it is kept until it has been read, even by a later run of yaft."""
        self._authorize()  # before counting this as a try: a wrong secret isn't one
        started = time.time()
        if not db.claim("next_pull", started, self._gap, self._gap):
            return
        db.add_try(name, started)
        log.info("notams: downloading all %s NOTAMs (once a day)", name)
        reply = self._get(f"{self.url}/nmsapi/v1/notams",
                          params={"classification": name, "allowRedirect": "false"})
        link = ((reply.get("data") or {}).get("url") or "") if isinstance(reply, dict) else ""
        if not link:
            raise FetchError(f"NOTAM service: no file for {name} in the reply: {str(reply)[:200]}")
        if link.startswith("/"):  # documented both with and without the /nmsapi
            link = self.url + ("" if link.startswith("/nmsapi/") else "/nmsapi") + link
        with open(self._file(name), "wb") as f:
            self._get(link, into=f)
        db.set(f"pulled {name}", started)
        db.set(f"unread {name}", 1)

    def _load(self, db: NotamDB, name: str) -> None:
        if not db.get(f"unread {name}"):
            self._pull(db, name)
            if not db.get(f"unread {name}"):
                return  # another process was first
        began = time.monotonic()
        pulled = float(db.get(f"pulled {name}"))
        try:
            with open(self._file(name), "rb") as f:
                count = db.replace_all(name, read_notams(f), pulled)
        except FileNotFoundError:
            db.set(f"unread {name}", 0)
            raise FetchError(f"the downloaded {name} NOTAMs are gone; loading them again tomorrow") from None
        except FetchError:
            self._unreadable.add(name)
            raise
        if name == CLASSIFICATIONS[0]:
            # New domestic NOTAMs come in all the time, so the newest tells how old the files are.
            db.set("files_from", min(db.newest(name) or 0, pulled) - FILE_AGE)
        db.loaded(name, max(float(db.get("files_from") or 0), pulled - LOOK_BACK + FILE_AGE))
        db.set(f"unread {name}", 0)
        self._file(name).unlink(missing_ok=True)
        log.info("notams: %d %s NOTAMs read in %.0f s", count, name, time.monotonic() - began)

    def _changes(self, db: NotamDB, now: float) -> None:
        self._authorize()
        since = max(min(db.oldest_cover(), now) - OVERLAP, now - LOOK_BACK)
        if not db.claim("next_pull", now, MIN_INTERVAL * 60, MIN_INTERVAL * 60):
            return
        with tempfile.SpooledTemporaryFile(1 << 20, dir=self.db_path.parent) as f:
            self._get(f"{self.url}/nmsapi/v1/notams", into=f,
                      params={"lastUpdatedDate": f"{dt.datetime.fromtimestamp(since, dt.timezone.utc):%Y-%m-%dT%H:%M:%SZ}"})
            f.seek(0)
            count = db.apply(read_notams(f, may_be_empty=True))
        db.covered(since, now)
        db.set("next_changes", now + self._every)
        log.debug("notams: %d changed in the last %.0f min", count, (now - since) / 60)

    def step(self, db: NotamDB) -> bool:
        """Do the next thing that is due. False if nothing is, or if it has to wait."""
        now = time.time()
        due = self._due(db, now)
        if not due or not db.free("next_pull", now, MIN_INTERVAL * 60):
            return False
        try:
            self._changes(db, now) if due == "changes" else self._load(db, due)
        except Exception:
            self.failed = True
            raise
        self.failed = False
        self._failures = 0
        return True

    def run_once(self) -> None:
        """Everything that is due now (for one-off commands)."""
        with NotamDB(self.db_path) as db:
            while True:
                if self.step(db):
                    continue
                if not self._due(db, time.time()):
                    return
                wait = max(1, db.wait("next_pull", time.time()))
                log.info("notams: the FAA allows one request for NOTAMs every 3 minutes; going on in %.0f s", wait)
                self._pause(wait)

    # ---- running alongside the display

    def start(self, paused=lambda: False) -> None:
        """Update from a background thread, except while `paused()`, which quiet hours use:
        the first update afterwards then asks for everything since."""
        threading.Thread(target=self._run, args=(paused,), name="notams", daemon=True).start()

    def _run(self, paused) -> None:
        db = None
        while True:
            wait = 5.0
            try:
                db = db or NotamDB(self.db_path)
                while not paused() and self.step(db):
                    pass
            except Exception as e:  # noqa: BLE001
                wait = self._after_failure()
                (log.debug if isinstance(e, RateLimited) else log.warning)(
                    "notams: %s; trying again in %.0f min", e, wait / 60)
            time.sleep(wait)

    def _after_failure(self) -> float:
        """3 minutes, then 6, 12, 24 and 30 (or up to `notam_interval` if that is longer), so
        an outage doesn't use up the daily limit."""
        self._failures += 1
        return min(MIN_INTERVAL * 60 * 2 ** min(self._failures - 1, 10), max(1800, self._every))
