"""adsb.lol API key and 429 handling."""

import time
from email.utils import formatdate

import pytest
import requests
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


ADSB_LOL = "https://api.adsb.lol/v2/point/{lat}/{lon}/{radius}"


def usage_after(*headers, url=ADSB_LOL, **kw):
    src = AircraftSource(http_with(*(FakeResponse(headers=h) for h in headers)), url, **kw)
    for _ in headers:
        src.http.get(f"https://{src.host}/", ttl=0)
    return src.usage_text()


def test_usage_comes_from_the_feed():
    assert usage_after() == ""  # nothing asked yet
    assert usage_after(QUOTA) == "390/500"
    assert usage_after(QUOTA, daily_limit=1000) == "390/500"  # what the feed says wins
    bigger = {"x-ratelimit-limit": "7200, 7200;w=86400", "x-ratelimit-remaining": "7199", "x-ratelimit-reset": "9"}
    assert usage_after(QUOTA, bigger) == "1/7200"


def test_usage_without_a_reported_quota_is_our_own_count():
    assert usage_after({}, {}) == "2"
    assert usage_after({}, {}, daily_limit=1000) == "2/1000"
    assert usage_after({}, {"x-ratelimit-limit": "2000"}, daily_limit=1000) == "2/2000"  # limit but no remaining
    assert usage_after({}, url="http://receiver.local/data/aircraft.json") == ""


def test_usage_restarts_when_the_allowance_refills(monkeypatch):
    now = 20000 * 86400 - 60.0  # a minute before 00:00 UTC
    monkeypatch.setattr(time, "time", lambda: now)
    reported = AircraftSource(http_with(FakeResponse(headers=dict(QUOTA, **{"x-ratelimit-reset": "60"}))), ADSB_LOL)
    counted = AircraftSource(http_with(FakeResponse(), FakeResponse()), ADSB_LOL)
    for src in (reported, counted):
        src.http.get("https://api.adsb.lol/", ttl=0)
    assert (reported.usage_text(), counted.usage_text()) == ("390/500", "1")
    now += 120
    assert (reported.usage_text(), counted.usage_text()) == ("0/500", "0")
    counted.http.get("https://api.adsb.lol/", ttl=0)
    assert counted.usage_text() == "1"


def test_daily_limit_config():
    d = example()
    d["config"]["aircraft"]["daily_limit"] = -1
    with pytest.raises(config.ConfigError, match="daily_limit"):
        config.parse(d)


def keyed(tmp_path, *responses, **kw):
    """adsb.lol with an API key: its answers have no x-ratelimit-* headers."""
    return AircraftSource(http_with(*responses), ADSB_LOL, "k123", count_file=tmp_path / "count.json", **kw)


def test_keyed_requests_are_counted_across_restarts(tmp_path, monkeypatch):
    now = 20000 * 86400 + 43200.0  # 12:00 UTC
    monkeypatch.setattr(time, "time", lambda: now)
    src = keyed(tmp_path, FakeResponse(), FakeResponse())
    assert src.usage_text() == "0/1000"
    src.fetch(37, -80, 10)
    src.fetch(38, -80, 10)
    assert src.usage_text() == "2/1000"
    restarted = keyed(tmp_path)
    assert restarted.usage_text() == "2/1000"
    assert restarted.pace_seconds() == pytest.approx(43200 / 988)
    now += 43200  # refilled
    assert restarted.usage_text() == "0/1000"


def test_a_keyed_day_stays_within_the_limits(tmp_path, monkeypatch):
    """Asked every 5 seconds from 00:00 UTC, and again from an hour before the refill."""
    now = 20000 * 86400.0
    monkeypatch.setattr(time, "time", lambda: now)
    for start, most in ((0, 1000), (86400 + 82800, 300)):
        now = 20000 * 86400.0 + start
        src = keyed(tmp_path)
        times = []
        monkeypatch.setattr(src.http.session, "request", lambda *a, **kw: times.append(now) or FakeResponse())
        end = (now // 86400 + 1) * 86400
        while now < end:
            src.fetch(37, -80, 10, ttl=3)
            now += 5
        assert 0.7 * most < len(times) <= most
        assert end - times[-1] < 300  # not used up early


def test_keyed_requests_stop_at_the_daily_limit(tmp_path):
    src = keyed(tmp_path, *(FakeResponse() for _ in range(3)), daily_limit=3)
    for lat in (1, 2, 3):  # different places, so nothing comes from the cache
        src.fetch(lat, -80, 10)
    with pytest.raises(RateLimited, match="daily limit of 3 adsb.lol"):
        src.fetch(4, -80, 10)
    assert len(src.http.session.calls) == 3


def test_no_network_uses_none_of_the_allowance(tmp_path):
    src = keyed(tmp_path)

    def down(*a, **kw):
        raise requests.ConnectionError("no network")

    src.http.session.request = down
    with pytest.raises(FetchError):
        src.fetch(37, -80, 10)
    assert src.usage_text() == "0/1000"


def test_a_reported_quota_wins_over_our_count(tmp_path):
    src = keyed(tmp_path, FakeResponse(headers=QUOTA))
    src.fetch(37, -80, 10)
    assert src.usage_text() == "390/500"


def test_the_key_leaves_other_feeds_unpaced(tmp_path):
    h = http_with(FakeResponse())
    src = AircraftSource(h, "http://receiver.local/data/aircraft.json", "k123", count_file=tmp_path / "count.json")
    src.fetch(37, -80, 10)
    assert src.pace_seconds() == 0 and src.usage_text() == "" and not h.daily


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
