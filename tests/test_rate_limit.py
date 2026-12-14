"""adsb.lol API key and 429 handling."""

import time
from email.utils import formatdate

import pytest

from yaft import config
from yaft.providers.aircraft import AircraftSource
from yaft.providers.http import FetchError, Http, retry_after_seconds

from test_config_scheduler import example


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
