"""HTTP access shared by all providers: User-Agent, timeouts, TTL caching,
last-good-value fallback, and fixture record/replay for tests and demos."""

from __future__ import annotations

import hashlib
import json
import logging
import time
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, BinaryIO
from urllib.parse import urlsplit

import requests

if TYPE_CHECKING:
    from .daily_limit import DailyLimit

log = logging.getLogger(__name__)

VERSION = "0.1"


class FetchError(Exception):
    status: int | None = None  # the HTTP status, when the server answered with an error


class RateLimited(FetchError):
    """Not asked at all: the host told us to wait (429) and the wait isn't over."""


@dataclass
class Quota:
    """A host's request allowance, from its `x-ratelimit-*` headers (adsb.lol sends them)."""

    limit: int
    remaining: int
    reset_at: float  # time.time() when the allowance refills

    def seconds_to_reset(self, now: float | None = None) -> float:
        return max(0.0, self.reset_at - (now or time.time()))


def parse_limit(headers) -> int:
    """The allowance in `x-ratelimit-limit` ("500, 500;w=86400"), or 0 if it isn't stated."""
    try:
        return max(0, int(str(headers.get("x-ratelimit-limit", "")).split(",")[0].split(";")[0].strip()))
    except ValueError:
        return 0


def parse_quota(headers, now: float | None = None) -> Quota | None:
    """Read `x-ratelimit-limit`, `-remaining` and `-reset` (seconds)."""
    try:
        remaining = int(str(headers.get("x-ratelimit-remaining")).strip())
        reset = float(str(headers.get("x-ratelimit-reset")).strip())
    except (TypeError, ValueError):
        return None
    return Quota(parse_limit(headers), max(0, remaining), (now or time.time()) + max(0.0, reset))


def _snippet(r, n: int = 200) -> str:
    text = (getattr(r, "text", "") or "").strip().replace("\n", " ")
    return (text[:n] + "…") if len(text) > n else text


def _duration(seconds: float) -> str:
    seconds = int(seconds)
    if seconds >= 3600:
        return f"{seconds // 3600} h {seconds % 3600 // 60} min"
    if seconds >= 60:
        return f"{seconds // 60} min"
    return f"{seconds} s"


def retry_after_seconds(value: str | None, default: float = 300, cap: float = 6 * 3600) -> float:
    """Seconds to wait from a Retry-After header: a number of seconds or an HTTP date."""
    if value:
        value = value.strip()
        try:
            return max(1.0, min(cap, float(value)))
        except ValueError:
            pass
        try:
            return max(1.0, min(cap, parsedate_to_datetime(value).timestamp() - time.time()))
        except (TypeError, ValueError, OverflowError):
            pass
    return default


@dataclass
class Result:
    data: Any
    fetched_at: float
    stale: bool = False  # True if this is an old value because the latest fetch failed


class Http:
    """Live HTTP with an in-memory TTL cache (nothing written to disk)."""

    def __init__(self, contact: str = "", timeout: float = 20):
        ua = f"yaft/{VERSION} (flight tracker display"
        ua += f"; {contact})" if contact else ")"
        self.session = requests.Session()
        self.session.headers["User-Agent"] = ua
        self.timeout = timeout
        self._cache: dict[str, Result] = {}
        self._backoff: dict[str, float] = {}  # host -> time.time() before which we don't ask again
        self.quotas: dict[str, Quota] = {}  # host -> latest x-ratelimit-* reading
        self.limits: dict[str, int] = {}  # host -> latest limit stated, even without a remaining count
        self.daily: dict[str, DailyLimit] = {}  # host -> our own limit, for hosts that don't report a quota
        self._sent: dict[str, tuple[int, int]] = {}  # host -> (UTC day, requests answered that day)

    def sent_today(self, host: str) -> int | None:
        """Requests `host` has answered since 00:00 UTC or since yaft started, whichever
        is later. None if it hasn't answered any since yaft started."""
        if host not in self._sent:
            return None
        day, n = self._sent[host]
        return n if day == int(time.time() // 86400) else 0

    @staticmethod
    def _key(method: str, url: str, params: Any, body: Any) -> str:
        return method + " " + url + " " + json.dumps([params, body], sort_keys=True, default=str)

    def _request(self, method, url, *, params=None, json_body=None, headers=None, fixture=None, as_text=False,
                 form=None, timeout=None, into: BinaryIO | None = None):
        """`into`: write the body to this file as it arrives instead of returning it."""
        host = urlsplit(url).netloc
        until = self._backoff.get(host, 0)
        if time.time() < until:
            raise RateLimited(f"{method} {url}: rate limited, not asking again for {_duration(until - time.time())}")
        daily = self.daily.get(host) if host not in self.quotas else None
        if daily:
            daily.check()
        started = time.monotonic()
        try:
            r = self.session.request(method, url, params=params, json=json_body, data=form, headers=headers,
                                     timeout=timeout or self.timeout, **({"stream": True} if into else {}))
        except requests.RequestException as e:
            raise FetchError(f"{method} {url}: {type(e).__name__}: {e}") from e
        took = time.monotonic() - started
        self._sent[host] = (int(time.time() // 86400), (self.sent_today(host) or 0) + 1)
        if daily:  # only what was answered, so a day without a network doesn't use up the allowance
            daily.record()
        if limit := parse_limit(r.headers):
            self.limits[host] = limit
        quota = parse_quota(r.headers)
        if quota:
            self.quotas[host] = quota
        quota_text = (f"; quota {quota.remaining}/{quota.limit or '?'} left, refills in "
                      f"{_duration(quota.seconds_to_reset())}") if quota else ""
        if r.status_code == 429:
            fallback = quota.seconds_to_reset() if quota and quota.remaining == 0 else 300
            wait = retry_after_seconds(r.headers.get("Retry-After"), default=max(60.0, fallback), cap=24 * 3600)
            self._backoff[host] = time.time() + wait
            raise FetchError(f"{method} {url}: 429 Too Many Requests (daily limit used up?){quota_text}; "
                             f"waiting {_duration(wait)}. Server said: {_snippet(r)!r}")
        if r.status_code >= 400:
            error = FetchError(f"{method} {url}: HTTP {r.status_code}{quota_text}. Server said: {_snippet(r)!r}")
            error.status = r.status_code
            raise error
        if into:
            try:
                for chunk in r.iter_content(1 << 16):
                    into.write(chunk)
            except requests.RequestException as e:
                raise FetchError(f"{method} {url}: {type(e).__name__}: {e}") from e
            return None
        try:
            data = r.text if as_text else r.json()
        except ValueError as e:
            raise FetchError(f"{method} {url}: HTTP {r.status_code} but not JSON ({e}). "
                             f"Server said: {_snippet(r)!r}") from e
        log.debug("%s %s: HTTP %s in %.1f s%s", method, url, r.status_code, took, quota_text)
        return data

    def request(self, method: str, url: str, **kw) -> Any:
        """One uncached request, for providers that keep their own results."""
        return self._request(method, url, **kw)

    def get(self, url: str, *, ttl: float, params=None, headers=None, fixture: str | None = None,
            as_text: bool = False, method: str = "GET", json_body=None, form=None, timeout=None) -> Result:
        key = self._key(method, url, params, json_body or form)
        cached = self._cache.get(key)
        now = time.time()
        if cached and now - cached.fetched_at < ttl:
            return cached
        try:
            data = self._request(method, url, params=params, json_body=json_body, headers=headers,
                                 fixture=fixture, as_text=as_text, form=form, timeout=timeout)
        except FetchError as e:
            if cached:
                # A wait we already announced is only worth a debug line on each poll.
                (log.debug if isinstance(e, RateLimited) else log.warning)(
                    "%s; using value from %s ago", e, _duration(now - cached.fetched_at))
                return Result(cached.data, cached.fetched_at, stale=True)
            raise
        res = Result(data, now)
        self._cache[key] = res
        return res

    def post(self, url: str, json_body: Any, *, ttl: float, fixture: str | None = None) -> Result:
        return self.get(url, ttl=ttl, method="POST", json_body=json_body, fixture=fixture)

    def download(self, url: str, dest: Path) -> None:
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(dest.suffix + ".part")
        try:
            with self.session.get(url, stream=True, timeout=self.timeout * 6) as r:
                r.raise_for_status()
                with open(tmp, "wb") as f:
                    for chunk in r.iter_content(1 << 16):
                        f.write(chunk)
        except requests.RequestException as e:
            tmp.unlink(missing_ok=True)
            raise FetchError(f"download {url}: {e}") from e
        tmp.replace(dest)


class RecordingHttp(Http):
    """Live HTTP that also saves each response under a fixture name."""

    def __init__(self, fixture_dir: Path, **kw):
        super().__init__(**kw)
        self.dir = fixture_dir
        self.dir.mkdir(parents=True, exist_ok=True)

    def _request(self, method, url, *, fixture=None, as_text=False, **kw):
        data = super()._request(method, url, as_text=as_text, **kw)
        if fixture:
            path = self.dir / (fixture + (".txt" if as_text else ".json"))
            path.write_text(data if as_text else json.dumps(data, indent=1))
            log.info("recorded %s", path)
        return data


class FixtureHttp(Http):
    """Replays recorded responses. A missing fixture behaves like a network failure."""

    def __init__(self, fixture_dir: Path, **kw):
        super().__init__(**kw)
        self.dir = fixture_dir

    def _request(self, method, url, *, fixture=None, as_text=False, **kw):
        if not fixture:
            raise FetchError(f"no fixture name for {url}")
        path = self.dir / (fixture + (".txt" if as_text else ".json"))
        if not path.exists():
            raise FetchError(f"404 fixture {path.name} not found")
        text = path.read_text()
        return text if as_text else json.loads(text)

    def download(self, url: str, dest: Path) -> None:
        raise FetchError("downloads are disabled in fixture mode")


def slug(text: str) -> str:
    return hashlib.sha1(text.encode()).hexdigest()[:10]
