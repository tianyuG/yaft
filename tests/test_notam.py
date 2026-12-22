"""The FAA's NMS-API: sign-in, request pacing and which NOTAMs are kept."""

import base64
import datetime as dt

import pytest
from test_rate_limit import FakeResponse

from yaft.providers import notam
from yaft.providers.http import FetchError, Http, RateLimited
from yaft.providers.notam import PRODUCTION, STAGING, DailyLimit, FaaNotams, LimitReached, Waiting

NOW = dt.datetime(2026, 12, 22, tzinfo=dt.timezone.utc)


def reply(*notams):
    return FakeResponse(data={"status": "Success", "data": {"geojson": [
        {"properties": {"coreNOTAMData": {"notam": n, "notamTranslation": tr}}} for n, tr in notams]}})


def one(number="12/001", translations=(), **kw):
    return {"number": number, "type": "N", "classification": "DOM", "text": "RWY 06/24 CLSD", **kw}, list(translations)


class Server:
    """Answers sign-ins itself and hands out `replies` for everything else."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.headers = {}
        self.signins = []
        self.calls = []

    def request(self, method, url, **kw):
        if url.endswith("/v1/auth/token"):
            self.signins.append((method, url, kw))
            return FakeResponse(data={"access_token": f"t{len(self.signins)}", "expires_in": "1799"})
        self.calls.append((method, url, kw))
        return self.replies.pop(0)


@pytest.fixture
def clock(monkeypatch):
    class Clock:
        now = 1000.0

    monkeypatch.setattr(notam.time, "monotonic", lambda: Clock.now)
    return Clock


def source(server, url=PRODUCTION):
    http = Http()
    http.session = server
    return FaaNotams(http, url, "key", "secret", pause=lambda s: None)


def test_sign_in_and_request(clock):
    server = Server(reply(one()))
    assert [n.number for n in source(server, STAGING + "/nmsapi/v1").fetch("KROA", NOW)] == ["12/001"]
    method, url, kw = server.signins[0]
    assert (method, url) == ("POST", STAGING + "/v1/auth/token")  # no /nmsapi here
    assert kw["data"] == {"grant_type": "client_credentials"}
    assert kw["headers"]["Authorization"] == "Basic " + base64.b64encode(b"key:secret").decode()
    method, url, kw = server.calls[0]
    assert (method, url) == ("GET", STAGING + "/nmsapi/v1/notams")
    assert kw["params"] == {"location": "KROA"}
    assert kw["headers"] == {"Authorization": "Bearer t1", "nmsResponseFormat": "GEOJSON"}


def test_token_is_reused_then_renewed_before_it_expires(clock):
    server = Server(reply(), reply(), reply())
    src = source(server)
    src.fetch("KROA", NOW)
    clock.now += 200
    src.fetch("KJFK", NOW)
    assert len(server.signins) == 1
    clock.now += 1600
    src.fetch("KROA", NOW)
    assert len(server.signins) == 2


def test_rejected_token_is_replaced_on_the_next_request(clock):
    server = Server(FakeResponse(401), reply(one()))
    src = source(server)
    with pytest.raises(FetchError, match="401"):
        src.fetch("KROA", NOW)
    clock.now += 181
    assert src.fetch("KROA", NOW)
    assert server.calls[1][2]["headers"]["Authorization"] == "Bearer t2"


def test_production_gets_one_request_every_three_minutes(clock):
    server = Server(reply(one()), reply(one("12/002")))
    src = source(server)
    src.fetch("KROA", NOW)
    clock.now += 60
    assert src.fetch("KROA", NOW)  # kept, not asked for again
    with pytest.raises(Waiting):
        src.fetch("KJFK", NOW)
    assert len(server.calls) == 1
    clock.now += 121
    assert [n.number for n in src.fetch("KJFK", NOW)] == ["12/002"]


def test_staging_allows_quick_airport_changes(clock):
    src = source(Server(reply(), reply()), STAGING)
    src.fetch("KROA", NOW)
    clock.now += 2
    src.fetch("KJFK", NOW)


def test_failures_are_not_retried_every_update(clock):
    server = Server(FakeResponse(500), reply(one()))
    src = source(server, STAGING)
    with pytest.raises(FetchError, match="500"):
        src.fetch("KROA", NOW)
    clock.now += 60
    with pytest.raises(RateLimited) as e:
        src.fetch("KROA", NOW)
    assert not isinstance(e.value, Waiting)  # still shown as unavailable
    assert len(server.calls) == 1
    clock.now += 121
    assert src.fetch("KROA", NOW)


def test_old_notams_are_kept_when_a_refresh_fails(clock):
    src = source(Server(reply(one()), FakeResponse(500)))
    src.fetch("KROA", NOW)
    clock.now += 1801
    assert [n.number for n in src.fetch("KROA", NOW)] == ["12/001"]


def test_error_reply_with_status_200(clock):
    bad = FakeResponse(data={"status": "Failure", "errors": [{"code": "1", "message": "bad location"}]})
    with pytest.raises(FetchError, match="bad location"):
        source(Server(bad)).fetch("KROA", NOW)


def test_kept_notams_start_and_expire_with_the_clock(clock):
    src = source(Server(reply(
        one("ends", effectiveEnd="2026-12-22T00:10:00.000Z"),
        one("starts", effectiveStart="2026-12-22T00:10:00.000Z"))))
    assert [n.number for n in src.fetch("KROA", NOW)] == ["ends"]
    clock.now += 900
    assert [n.number for n in src.fetch("KROA", NOW + dt.timedelta(minutes=15))] == ["starts"]


def test_cancelled_and_duplicate_notams_are_dropped(clock):
    src = source(Server(reply(
        one("good"),
        one("notice", type="C"),
        one("cancelled", cancelationDate="2026-12-21T00:00:00.000Z"),
        one("copy", classification="INTL"))))
    assert [n.number for n in src.fetch("KROA", NOW)] == ["good"]


def test_international_notams_are_kept_where_there_are_no_domestic_ones(clock):
    assert source(Server(reply(one(classification="INTL")))).fetch("EGLL", NOW)


def test_text_falls_back_to_the_translation(clock):
    src = source(Server(reply(one(text="", translations=[{"type": "LOCAL_FORMAT", "simpleText": "!ROA 12/001 X"}]))))
    assert src.fetch("KROA", NOW)[0].text == "!ROA 12/001 X"


class FakeDate(dt.datetime):
    today = NOW

    @classmethod
    def now(cls, tz=None):
        return cls.today


@pytest.fixture
def date(monkeypatch):
    monkeypatch.setattr(FakeDate, "today", NOW)
    monkeypatch.setattr(notam.dt, "datetime", FakeDate)
    return FakeDate


def test_daily_limit_counts_sign_ins_and_stops_requests(clock, date, caplog):
    server = Server(reply(one()), reply(one("12/002")))
    src = source(server)
    src._limit = DailyLimit(2)  # one sign-in and one request
    src.fetch("KROA", NOW)
    for _ in range(5):
        clock.now += 1801
        assert [n.number for n in src.fetch("KROA", NOW)] == ["12/001"]  # what it already had
    assert len(server.signins) + len(server.calls) == 2
    assert caplog.text.count("daily limit of 2 NOTAM requests reached") == 1
    with pytest.raises(RateLimited):
        src.fetch("KJFK", NOW)
    date.today = NOW + dt.timedelta(days=1)
    clock.now += 1801
    assert [n.number for n in src.fetch("KROA", NOW)] == ["12/002"]
    assert len(server.signins) + len(server.calls) == 4


def test_daily_limit_survives_a_restart(date, tmp_path):
    path = tmp_path / "cache" / "count.json"
    DailyLimit(2, path).spend()
    DailyLimit(2, path).spend()
    with pytest.raises(LimitReached):
        DailyLimit(2, path).spend()
    date.today = NOW - dt.timedelta(days=1)  # a clock that is wrong after a restart
    DailyLimit(2, path).spend()
    date.today = NOW
    with pytest.raises(LimitReached):
        DailyLimit(2, path).spend()


def test_unreadable_count_file(tmp_path, caplog):
    path = tmp_path / "count.json"
    path.write_text("")
    DailyLimit(2, path).spend()
    assert "can't read" in caplog.text


def test_an_outage_stays_far_below_the_daily_limit(clock):
    server = Server(*[FakeResponse(500)] * 100)
    src = source(server)
    for _ in range(24 * 60):  # a screen update every minute for a day
        with pytest.raises(FetchError):
            src.fetch("KROA", NOW)
        clock.now += 60
    assert len(server.signins) + len(server.calls) < 110


def test_two_processes_share_the_count(tmp_path):
    a, b = DailyLimit(2, tmp_path / "count.json"), DailyLimit(2, tmp_path / "count.json")
    a.spend()
    b.spend()
    with pytest.raises(LimitReached):
        a.spend()
