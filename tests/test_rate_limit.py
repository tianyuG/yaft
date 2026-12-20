"""adsb.lol API key and 429 handling."""

import time
from email.utils import formatdate

import pytest
from test_config_scheduler import example

from yaft import config
from yaft.providers.aircraft import AircraftSource
from yaft.providers.http import FetchError, Http, RateLimited, parse_quota, retry_after_seconds


class FakeResponse:
    def __init__(self, status=200, data=None, headers=None):
        self.status_code = status
        self._data = data if data is not None else {"ac": []}
        self.headers = headers or {}

    def raise_for_status(self):
        if self.status_code >= 400:
            import requests
            raise requests.HTTPError(f"{self.status_code}")

    def json(self):
        return self._data


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []
        self.headers = {}

    def request(self, method, url, **kw):
        self.calls.append((url, kw.get("headers")))
        return self.responses.pop(0)


def http_with(*responses):
    h = Http()
    h.session = FakeSession(responses)
    return h


def test_retry_after_parsing():
    assert retry_after_seconds("120") == 120
    assert retry_after_seconds(None) == 300
    assert retry_after_seconds("garbage") == 300
    assert 50 < retry_after_seconds(formatdate(time.time() + 60, usegmt=True)) <= 60
    assert retry_after_seconds("999999") == 6 * 3600


def test_api_key_is_sent():
    h = http_with(FakeResponse())
    AircraftSource(h, "https://api.adsb.lol/v2/point/{lat}/{lon}/{radius}", "k123").fetch(37, -80, 10)
    assert h.session.calls[0][1] == {"x-api-key": "k123"}


def test_no_key_no_header():
    h = http_with(FakeResponse())
    AircraftSource(h, "https://api.adsb.lol/v2/point/{lat}/{lon}/{radius}").fetch(37, -80, 10)
    assert h.session.calls[0][1] is None


def test_429_backs_off_and_serves_last_value():
    plane = {"hex": "a1b2c3", "lat": 37.0, "lon": -80.0}
    h = http_with(FakeResponse(data={"ac": [plane]}), FakeResponse(429, headers={"Retry-After": "600"}))
    src = AircraftSource(h, "https://api.adsb.lol/v2/point/{lat}/{lon}/{radius}")
    planes, stale = src.fetch(37, -80, 10, ttl=0)
    assert len(planes) == 1 and not stale
    planes, stale = src.fetch(37, -80, 10, ttl=0)  # 429: last value, marked stale
    assert len(planes) == 1 and stale
    planes, stale = src.fetch(37, -80, 10, ttl=0)  # still backing off: no request at all
    assert len(planes) == 1 and stale
    assert len(h.session.calls) == 2


def test_429_without_cache_raises():
    h = http_with(FakeResponse(429))
    with pytest.raises(FetchError, match="429"):
        h.get("https://api.adsb.lol/v2/point/1/2/3", ttl=0)


def test_api_key_from_secrets_and_env(monkeypatch):
    monkeypatch.delenv("YAFT_AIRCRAFT_API_KEY", raising=False)
    assert config.parse(example()).secrets.aircraft_api_key == ""
    assert config.parse(example(), {"aircraft": {"api_key": " abc "}}).secrets.aircraft_api_key == "abc"
    monkeypatch.setenv("YAFT_AIRCRAFT_API_KEY", "env")
    assert config.parse(example(), {"aircraft": {"api_key": "abc"}}).secrets.aircraft_api_key == "env"


QUOTA = {"x-ratelimit-limit": "500, 500;w=86400", "x-ratelimit-remaining": "110", "x-ratelimit-reset": "10000"}


def test_quota_headers_are_read():
    q = parse_quota(QUOTA, now=1000.0)
    assert (q.limit, q.remaining, q.reset_at) == (500, 110, 11000.0)
    assert parse_quota({}) is None


def test_requests_are_spread_over_the_rest_of_the_day():
    plane = {"hex": "a1b2c3", "lat": 37.0, "lon": -80.0}
    h = http_with(FakeResponse(data={"ac": [plane]}, headers=QUOTA), FakeResponse(data={"ac": []}, headers=QUOTA))
    src = AircraftSource(h, "https://api.adsb.lol/v2/point/{lat}/{lon}/{radius}")
    src.fetch(37, -80, 10, ttl=28)
    # 100 usable requests (110 less the reserve) over 10,000 s: one every 100 s
    assert 99 < src.pace_seconds() <= 100
    planes, stale = src.fetch(37, -80, 10, ttl=28)  # within 100 s: served from the cache
    assert len(planes) == 1 and not stale and len(h.session.calls) == 1


def test_429_without_retry_after_waits_for_the_refill():
    spent = dict(QUOTA, **{"x-ratelimit-remaining": "0"})
    h = http_with(FakeResponse(429, headers=spent))
    with pytest.raises(FetchError, match="429"):
        h.get("https://api.adsb.lol/v2/point/1/2/3", ttl=0)
    assert 9990 < h._backoff["api.adsb.lol"] - time.time() <= 10000
    with pytest.raises(RateLimited):
        h.get("https://api.adsb.lol/v2/point/1/2/3", ttl=0)


def test_error_says_what_the_server_said():
    r = FakeResponse(401)
    r.text = "invalid api key"
    h = http_with(r)
    with pytest.raises(FetchError, match="HTTP 401.*invalid api key"):
        h.get("https://api.adsb.lol/v2/point/1/2/3", ttl=0)
