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
from typing import Any
from urllib.parse import urlsplit

import requests

log = logging.getLogger(__name__)

VERSION = "0.1"


class FetchError(Exception):
    pass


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

    @staticmethod
    def _key(method: str, url: str, params: Any, body: Any) -> str:
        return method + " " + url + " " + json.dumps([params, body], sort_keys=True, default=str)

    def _request(self, method, url, *, params=None, json_body=None, headers=None, fixture=None, as_text=False,
                 form=None, timeout=None):
        host = urlsplit(url).netloc
        until = self._backoff.get(host, 0)
        if time.time() < until:
            raise FetchError(f"{method} {url}: rate limited, not asking again for {until - time.time():.0f} s")
        try:
            r = self.session.request(method, url, params=params, json=json_body, data=form, headers=headers,
                                     timeout=timeout or self.timeout)
            if r.status_code == 429:
                wait = retry_after_seconds(r.headers.get("Retry-After"))
                self._backoff[host] = time.time() + wait
                raise FetchError(f"{method} {url}: 429 Too Many Requests; waiting {wait:.0f} s")
            r.raise_for_status()
            return r.text if as_text else r.json()
        except (requests.RequestException, ValueError) as e:
            raise FetchError(f"{method} {url}: {e}") from e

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
                log.warning("%s; using value from %.0f s ago", e, now - cached.fetched_at)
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
