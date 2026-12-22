"""Active NOTAMs from the FAA's NOTAM Management Service (NMS-API).

One request per airport, with a short-lived OAuth2 token bought with the client id and
secret. The service gives no expiry notices and allows production clients one data pull
every 3 minutes, so what was fetched is kept, filtered against the clock on every read,
and refreshed at most every half hour per airport.
"""

from __future__ import annotations

import base64
import datetime as dt
import logging
import re
import time
from dataclasses import dataclass
from urllib.parse import urlsplit

from .http import FetchError, Http, RateLimited

log = logging.getLogger(__name__)

STAGING = "https://api-staging.cgifederal-aim.com"
PRODUCTION = "https://api-nms.aim.faa.gov"

REFRESH = 1800  # seconds an airport's NOTAMs are used before asking again
PRODUCTION_GAP = 180  # production: one data pull every 3 minutes
STAGING_GAP = 1.1  # staging: one request a second


class Waiting(RateLimited):
    """Nothing fetched for this airport yet, and it isn't time for the next request."""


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
    def __init__(self, http: Http, url: str, client_id: str, client_secret: str, *, pause=time.sleep):
        self.http = http
        self.url = host_url(url)
        self.gap = STAGING_GAP if self.url == STAGING else PRODUCTION_GAP
        self._basic = base64.b64encode(f"{client_id}:{client_secret}".encode()).decode()
        self._pause = pause
        self._token = ""
        self._token_until = 0.0  # time.monotonic()
        self._next_request = 0.0
        self._notams: dict[str, tuple[float, list[Notam]]] = {}  # airport -> (time.monotonic(), NOTAMs)
        self._failed: set[str] = set()  # airports whose latest request failed

    def _authorize(self) -> str:
        if not self._token or time.monotonic() >= self._token_until:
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
        try:
            data = self.http.request("GET", f"{self.url}/nmsapi/v1/notams", params={"location": icao},
                                     headers={"Authorization": f"Bearer {self._authorize()}",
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
                    self._next_request = time.monotonic() + PRODUCTION_GAP
                    self._failed.add(icao)
                    if fetched_at is None:
                        raise
                    log.warning("notams: %s; using the ones from %d min ago", e, (started - fetched_at) // 60)
                else:
                    self._next_request = time.monotonic() + self.gap
                    self._failed.discard(icao)
                    self._notams[icao] = (started, notams)
            elif fetched_at is None:
                wait = f"{icao}: next NOTAM request in {self._next_request - started:.0f} s"
                raise RateLimited(wait) if icao in self._failed else Waiting(wait)
        return in_effect(notams, now or dt.datetime.now(dt.timezone.utc))
