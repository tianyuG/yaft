"""Active NOTAMs from the FAA's NOTAM Management Service (NMS-API).

One request per airport, with a short-lived OAuth2 token bought with the client id and
secret. The service gives no expiry notices and allows production clients one data pull
every 3 minutes, so what was fetched is kept, filtered against the clock on every read,
and refreshed at most every half hour per airport. As a safeguard, a daily limit stops
all requests, sign-ins included, should anything ever go wrong with that pacing.
"""

from __future__ import annotations

import base64
import datetime as dt
import json
import logging
import re
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from .http import FetchError, Http, RateLimited

log = logging.getLogger(__name__)

STAGING = "https://api-staging.cgifederal-aim.com"
PRODUCTION = "https://api-nms.aim.faa.gov"

REFRESH = 1800  # seconds an airport's NOTAMs are used before asking again
PRODUCTION_GAP = 180  # production: one data pull every 3 minutes
STAGING_GAP = 1.1  # staging: one request a second
DAILY_LIMIT = 300  # requests per UTC day, sign-ins included; the pacing alone allows about 500


class Waiting(RateLimited):
    """Nothing fetched for this airport yet, and it isn't time for the next request."""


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
                log.warning("notams: %s. Normal use stays well below this, so check the log for the cause", message)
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


@dataclass
class Notam:
    number: str  # e.g. "12/034"
    text: str
    start: dt.datetime | None
    end: dt.datetime | None  # None = permanent / estimated


def host_url(url: str) -> str:
    """Just scheme and host, so the longer addresses in the FAA's email work too."""
    parts = urlsplit(url.strip())
    return f"{parts.scheme}://{parts.netloc}"


def _parse_time(v):
    if not v or v in ("PERM",):
        return None
    try:
        t = dt.datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)


def _text(notam: dict, translations: list) -> str:
    text = notam.get("text")
    for t in translations:
        text = text or t.get("simpleText") or t.get("formattedText")
    return " ".join((text or "").split())


def parse(data: dict) -> list[Notam]:
    """The uncancelled NOTAMs in a GEOJSON reply, newest first, including ones that
    haven't started or have already ended (see `in_effect`)."""
    if data.get("status") != "Success":
        errors = "; ".join(str(e.get("message", e)) for e in data.get("errors") or [])
        raise FetchError(f"NOTAM service: {errors or data.get('message') or 'unexpected reply'}")
    found = []
    for item in (data.get("data") or {}).get("geojson") or []:
        core = item.get("properties", {}).get("coreNOTAMData", {})
        found.append((core.get("notam") or {}, core.get("notamTranslation") or []))
    # A US airport's international NOTAMs only repeat its domestic ones.
    domestic = any(n.get("classification") in ("DOM", "FDC") for n, _ in found)
    out = []
    for n, translations in found:
        if n.get("type") == "C" or (domestic and n.get("classification") == "INTL"):
            continue  # "C" is the announcement that another NOTAM is cancelled
        text = _text(n, translations)
        if not text:
            continue
        start, end = _parse_time(n.get("effectiveStart")), _parse_time(n.get("effectiveEnd"))
        cancelled = _parse_time(n.get("cancelationDate"))
        if cancelled and (end is None or cancelled < end):
            end = cancelled
        out.append(Notam(n.get("number", ""), text, start, end))
    oldest = dt.datetime.min.replace(tzinfo=dt.timezone.utc)
    return sorted(out, key=lambda n: n.start or oldest, reverse=True)


def in_effect(notams: list[Notam], now: dt.datetime) -> list[Notam]:
    return [n for n in notams if not (n.start and n.start > now) and not (n.end and n.end < now)]


class FaaNotams:
    def __init__(self, http: Http, url: str, client_id: str, client_secret: str, *,
                 limit: DailyLimit | None = None, pause=time.sleep):
        self.http = http
        self.url = host_url(url)
        self.gap = STAGING_GAP if self.url == STAGING else PRODUCTION_GAP
        self._basic = base64.b64encode(f"{client_id}:{client_secret}".encode()).decode()
        self._limit = limit or DailyLimit(DAILY_LIMIT)
        self._pause = pause
        self._token = ""
        self._token_until = 0.0  # time.monotonic()
        self._next_request = 0.0
        self._notams: dict[str, tuple[float, list[Notam]]] = {}  # airport -> (time.monotonic(), NOTAMs)
        self._failures = 0  # failed requests in a row

    def _authorize(self) -> str:
        if not self._token or time.monotonic() >= self._token_until:
            self._limit.spend()
            data = self.http.request("POST", f"{self.url}/v1/auth/token", fixture="nms_token",
                                     headers={"Authorization": f"Basic {self._basic}"},
                                     form={"grant_type": "client_credentials"})
            if not data.get("access_token"):
                raise FetchError("NOTAM service: the sign-in reply had no access token")
            self._token = data["access_token"]
            self._token_until = time.monotonic() + float(data.get("expires_in") or 1799) - 60
            self._pause(STAGING_GAP)  # signing in may count towards one request a second
        return self._token

    def _request(self, icao: str) -> list[Notam]:
        token = self._authorize()
        self._limit.spend()
        try:
            data = self.http.request("GET", f"{self.url}/nmsapi/v1/notams", params={"location": icao},
                                     headers={"Authorization": f"Bearer {token}",
                                              "nmsResponseFormat": "GEOJSON"}, fixture=f"notams_{icao}")
        except FetchError as e:
            if e.status == 401:
                self._token = ""  # sign in again next time
            raise
        try:
            return parse(data)
        except (AttributeError, TypeError) as e:
            raise FetchError(f"NOTAM service: a reply in an unexpected shape ({e})") from e

    def fetch(self, icao: str, now: dt.datetime | None = None) -> list[Notam]:
        """NOTAMs in effect at `now` (default: the current time)."""
        fetched_at, notams = self._notams.get(icao, (None, []))
        started = time.monotonic()
        if fetched_at is None or started - fetched_at >= REFRESH:
            if not re.fullmatch(r"[A-Z0-9]{3,4}", icao):
                return []  # a private strip with no code the service would accept
            if started >= self._next_request:
                try:
                    notams = self._request(icao)
                except FetchError as e:
                    # 3 minutes, then 6, 12, 24 and 30, so an outage doesn't use up the daily limit
                    self._next_request = time.monotonic() + min(PRODUCTION_GAP * 2 ** min(self._failures, 4), REFRESH)
                    self._failures += 1
                    if fetched_at is None:
                        raise
                    (log.debug if isinstance(e, RateLimited) else log.warning)(
                        "notams: %s; using the ones from %d min ago", e, (started - fetched_at) // 60)
                else:
                    self._next_request = time.monotonic() + self.gap
                    self._failures = 0
                    self._notams[icao] = (started, notams)
            elif fetched_at is None:
                wait = f"{icao}: next NOTAM request in {self._next_request - started:.0f} s"
                raise RateLimited(wait) if self._failures else Waiting(wait)
        return in_effect(notams, now or dt.datetime.now(dt.timezone.utc))
