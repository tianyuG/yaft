"""The FAA's NMS-API: one full load a day, changes every 3 minutes, and the local database."""

import base64
import contextlib
import datetime as dt
import gzip
import io
import json

import pytest

from yaft.providers import notam, notam_sync
from yaft.providers.daily_limit import DailyLimit, LimitReached
from yaft.providers.http import FetchError, Http, RateLimited
from yaft.providers.notam import NotamDB, NotReady, read_notams
from yaft.providers.notam_sync import CLASSIFICATIONS, PRODUCTION, STAGING, NotamSync

NOW = dt.datetime(2026, 12, 23, 0, 30, tzinfo=dt.timezone.utc)
HOUR = 3600


def iso(t):
    return f"{dt.datetime.fromtimestamp(t, dt.timezone.utc):%Y-%m-%dT%H:%M:%S.000Z}"


class Clock:
    def __init__(self):
        self.t = NOW.timestamp()

    def __call__(self):
        return self.t


@pytest.fixture
def clock(monkeypatch):
    c = Clock()

    class FakeDate(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return dt.datetime.fromtimestamp(c.t, tz)

    for module in (notam, notam_sync):
        monkeypatch.setattr(module.time, "time", c)
        monkeypatch.setattr(module.time, "monotonic", c)
    monkeypatch.setattr(notam_sync.dt, "datetime", FakeDate)
    return c


class Response:
    headers = {}

    def __init__(self, body=b"{}", status=200):
        self.status_code = status
        self.body = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.text = self.body.decode("utf-8", "replace")

    def json(self):
        return json.loads(self.body)

    def iter_content(self, size):
        yield from (self.body[i:i + size] for i in range(0, len(self.body), size))


class Server:
    """Enough of NMS-API to load from, with its own idea of which NOTAMs there are."""

    names = {"DOMESTIC": "DOM", "FDC": "FDC", "INTERNATIONAL": "INTL", "MILITARY": "MIL"}

    def __init__(self, clock):
        self.clock = clock
        self.headers = {}
        self.notams = {}
        self.log = []
        self.pulls = []
        self.broken = {}  # classification or "changes" -> HTTP status
        self.truncate = False
        for name in ("FDC", "INTERNATIONAL"):
            self.put(f"other-{name}", classification=self.names[name], location="XYZ", icaoLocation="KXYZ")
        self.put("12/001")

    def put(self, number, **kw):
        n = {"id": f"NMS_ID_{number}", "number": number, "type": "N", "classification": "DOM", "location": "ROA",
             "icaoLocation": "KROA", "text": "RWY 06/24 CLSD", "lastUpdated": iso(self.clock()),
             "effectiveStart": iso(self.clock() - HOUR), **kw}
        self.notams[number] = n

    def features(self, notams):
        return {"status": "Success", "data": {"geojson": [
            {"type": "Feature", "properties": {"coreNOTAMData": {"notam": n}}} for n in notams]}}

    def file(self, name):
        active = [n for n in self.notams.values() if n["classification"] == self.names[name]
                  and not n.get("cancelationDate") and n.get("effectiveEnd", "9") > iso(self.clock())]
        return gzip.compress(json.dumps({"type": "FeatureCollection",
                                         "features": self.features(active)["data"]["geojson"]}).encode())

    def request(self, method, url, params=None, headers=None, **kw):
        params = params or {}
        if url.endswith("/v1/auth/token"):
            self.log.append("sign-in")
            self.signin = (method, url, headers, kw["data"])
            return Response({"access_token": "t", "expires_in": "1799"}, self.broken.get("sign-in", 200))
        if "/content/" not in url:
            self.pulls.append(self.clock())
        assert headers == {"Authorization": "Bearer t", "nmsResponseFormat": "GEOJSON"}
        if "/content/" in url:
            assert url.startswith(STAGING + "/nmsapi/v1/content/") or url.startswith(PRODUCTION)
            name = url.rsplit("/", 1)[1]
            self.log.append(f"file {name}")
            body = self.file(name)
            return Response(body[:-20] if self.truncate else body, self.broken.get(f"file {name}", 200))
        if "classification" in params:
            name = params["classification"]
            self.log.append(name)
            assert params["allowRedirect"] == "false"
            return Response({"status": "Success", "data": {"url": f"/v1/content/{name}"}}, self.broken.get(name, 200))
        since = dt.datetime.strptime(params["lastUpdatedDate"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
        self.log.append("changes")
        self.since = since.timestamp()
        assert 0 < self.clock() - self.since < 24 * HOUR
        return Response(self.features([n for n in self.notams.values() if n["lastUpdated"] >= iso(self.since)]),
                        self.broken.get("changes", 200))


@pytest.fixture
def server(clock):
    s = Server(clock)
    s.put("mil", classification="MIL", location="XYZ", icaoLocation="KXYZ")
    return s


def db_path(tmp_path, url=STAGING):
    return tmp_path / f"{url[12:17]}.sqlite3"


def syncer(server, tmp_path, url=STAGING, limit=None, interval=3):
    def pause(seconds):
        server.clock.t += seconds if seconds != notam_sync.PAUSE else 0

    http = Http()
    http.session = server
    return NotamSync(http, url, "key", "secret", db_path(tmp_path, url), interval=interval, pause=pause,
                     limit=limit or DailyLimit(10_000))


def shown(tmp_path, clock, airport="KROA", url=STAGING):
    with NotamDB(db_path(tmp_path, url)) as db:
        return [n.number for n in db.fetch(airport, dt.datetime.fromtimestamp(clock(), dt.timezone.utc))]


def run(sync, clock, seconds, every=60):
    """What the background thread does, without its waiting."""
    end = clock.t + seconds
    while clock.t < end:
        try:
            sync.run_once()
            clock.t += every
        except FetchError:
            clock.t += sync._after_failure()


def test_first_run_loads_everything_then_asks_for_changes(clock, server, tmp_path):
    syncer(server, tmp_path).run_once()
    assert server.log == ["sign-in"] + [x for c in CLASSIFICATIONS for x in (c, f"file {c}")] + ["changes"]
    method, url, headers, form = server.signin
    assert (method, url) == ("POST", STAGING + "/v1/auth/token")  # no /nmsapi here
    assert headers["Authorization"] == "Basic " + base64.b64encode(b"key:secret").decode()
    assert form == {"grant_type": "client_credentials"}
    assert shown(tmp_path, clock) == ["12/001"]


@pytest.mark.parametrize("interval, changes", [(60, 24), (3, 480)])
def test_a_day_is_one_full_load_and_regular_changes(clock, server, tmp_path, interval, changes):
    run(syncer(server, tmp_path, interval=interval), clock, 24 * HOUR, every=5)
    assert all(server.log.count(c) == server.log.count(f"file {c}") == 1 for c in CLASSIFICATIONS)
    assert changes * 0.96 <= server.log.count("changes") <= changes
    assert len(server.log) <= notam_sync.normal_day(interval) < notam_sync.default_limit(interval)
    run(syncer(server, tmp_path, interval=interval), clock, 600)
    assert server.log.count("DOMESTIC") == 2


def test_failed_changes_are_tried_again_before_the_next_hour(clock, server, tmp_path):
    sync = syncer(server, tmp_path, interval=60)
    server.broken["changes"] = 500
    with pytest.raises(FetchError):
        sync.run_once()
    server.broken.clear()
    clock.t += sync._after_failure()
    sync.run_once()
    assert server.log.count("changes") == 2


def test_shortening_the_interval_takes_effect_at_once(clock, server, tmp_path):
    syncer(server, tmp_path, interval=60).run_once()
    clock.t += 200
    syncer(server, tmp_path, interval=3).run_once()
    assert server.log.count("changes") == 2


def test_changes_overlap_by_a_minute(clock, server, tmp_path):
    sync = syncer(server, tmp_path)
    sync.run_once()
    asked = clock.t
    clock.t += 180
    sync.run_once()
    assert server.since == asked - 60


def test_changes_are_applied(clock, server, tmp_path):
    sync = syncer(server, tmp_path)
    sync.run_once()
    clock.t += 200
    server.put("12/002")
    server.put("12/001", cancelationDate=iso(clock.t - 10))
    server.put("notice", type="C")
    sync.run_once()
    assert shown(tmp_path, clock) == ["12/002"]


def test_restarts_ask_for_nothing_new(clock, server, tmp_path):
    syncer(server, tmp_path).run_once()
    before = len(server.log)
    for _ in range(5):
        clock.t += 10
        syncer(server, tmp_path).run_once()
    assert len(server.log) == before


def test_full_load_drops_what_is_gone_but_not_newer_changes(clock, server, tmp_path):
    sync = syncer(server, tmp_path)
    sync.run_once()
    run(sync, clock, 23 * HOUR)
    del server.notams["12/001"]  # gone without the changes saying so
    server.put("12/003", lastUpdated=iso(clock.t - 600))
    with NotamDB(db_path(tmp_path)) as db:  # known, but too new for the file
        db.apply([{"notam": {**server.notams["12/003"], "id": "new", "number": "12/004", "lastUpdated": iso(clock.t)}}])
    run(sync, clock, 1.2 * HOUR)
    assert server.log.count("DOMESTIC") == 2
    assert sorted(shown(tmp_path, clock)) == ["12/003", "12/004"]


def test_quiet_hours_are_caught_up_in_one_request(clock, server, tmp_path):
    sync = syncer(server, tmp_path)
    sync.run_once()
    asleep = clock.t
    clock.t += 8 * HOUR
    server.put("12/005", lastUpdated=iso(asleep + HOUR))
    before = len(server.log)
    sync.run_once()
    assert server.log[before:] == ["sign-in", "changes"]
    assert "12/005" in shown(tmp_path, clock)


def test_after_days_off_the_full_load_comes_first(clock, server, tmp_path):
    sync = syncer(server, tmp_path)
    sync.run_once()
    clock.t += 72 * HOUR
    with pytest.raises(NotReady):
        shown(tmp_path, clock)
    server.log.clear()
    sync.run_once()
    assert server.log[1] == "DOMESTIC" and server.log[-1] == "changes"
    assert shown(tmp_path, clock) == ["12/001"]


def test_failed_load_is_tried_three_times_a_day(clock, server, tmp_path):
    server.broken["INTERNATIONAL"] = 500
    run(syncer(server, tmp_path), clock, 23 * HOUR)
    assert server.log.count("INTERNATIONAL") == 3
    assert server.log.count("DOMESTIC") == server.log.count("MILITARY") == 1
    assert server.log.count("changes") > 400
    assert shown(tmp_path, clock) == ["12/001"]  # US airports don't need it
    with pytest.raises(NotReady):
        shown(tmp_path, clock, "EGLL")


def test_crash_loop_does_not_repeat_the_load(clock, server, tmp_path):
    server.broken = {f"file {c}": 500 for c in CLASSIFICATIONS}
    for _ in range(23 * 60):  # restarted every minute for a day
        with pytest.raises(FetchError) if not server.log else contextlib.suppress(FetchError):
            syncer(server, tmp_path).run_once()
        clock.t += 60
    assert all(server.log.count(c) == 3 for c in CLASSIFICATIONS)


def test_unreadable_file_is_kept_not_downloaded_again(clock, server, tmp_path):
    server.truncate = True
    run(syncer(server, tmp_path), clock, 12 * HOUR)
    assert all(server.log.count(f"file {c}") == 1 for c in CLASSIFICATIONS)
    with pytest.raises(NotReady):  # half a file is no use
        shown(tmp_path, clock)
    for name in CLASSIFICATIONS:  # as if a later version of yaft could read it
        syncer(server, tmp_path)._file(name).write_bytes(server.file(name))
    syncer(server, tmp_path).run_once()
    assert all(server.log.count(f"file {c}") == 1 for c in CLASSIFICATIONS)
    assert shown(tmp_path, clock) == ["12/001"]
    assert not list(tmp_path.glob("*.download"))


def test_full_loads_are_24_hours_apart_even_with_restarts(clock, server, tmp_path):
    loads = []
    for _ in range(5 * 24 * 6):
        before = server.log.count("DOMESTIC")
        syncer(server, tmp_path, PRODUCTION, interval=60).run_once()
        if server.log.count("DOMESTIC") > before:
            loads.append(clock.t)
        clock.t += 600
    assert len(loads) >= 4 and min(b - a for a, b in zip(loads, loads[1:])) >= 24 * HOUR


def test_production_requests_are_three_minutes_apart(clock, server, tmp_path):
    run(syncer(server, tmp_path, PRODUCTION), clock, 25 * HOUR, every=20)
    assert min(b - a for a, b in zip(server.pulls, server.pulls[1:])) >= 180
    assert server.log.count("changes") > 450
    assert shown(tmp_path, clock, url=PRODUCTION) == ["12/001"]


def test_wrong_secret_does_not_use_up_the_load(clock, server, tmp_path):
    server.broken["sign-in"] = 401
    with pytest.raises(FetchError, match="401"):
        syncer(server, tmp_path).run_once()
    server.broken.clear()
    syncer(server, tmp_path).run_once()
    assert shown(tmp_path, clock) == ["12/001"]


@pytest.mark.parametrize("interval", [3, 60])
@pytest.mark.parametrize("what", ["changes", "sign-in"])
def test_an_outage_stays_below_the_daily_limit(clock, server, tmp_path, interval, what):
    sync = syncer(server, tmp_path, interval=interval)
    sync.run_once()
    server.broken[what] = 500
    run(sync, clock, 22 * HOUR)
    assert len(server.log) < notam_sync.default_limit(interval)
    assert shown(tmp_path, clock) == ["12/001"]
    server.broken.clear()
    run(sync, clock, 3 * HOUR)
    assert shown(tmp_path, clock) == ["12/001"]


def test_going_back_to_a_server_does_not_load_again(clock, server, tmp_path):
    for url in (STAGING, PRODUCTION + "/nmsapi", STAGING, PRODUCTION):
        syncer(server, tmp_path, url).run_once()
        assert shown(tmp_path, clock, url=url) == ["12/001"]
    assert server.log.count("DOMESTIC") == 2  # one for each


def test_credentials_of_the_other_server(clock, server, tmp_path):
    server.broken["sign-in"] = 401
    sync = syncer(server, tmp_path, PRODUCTION, interval=60)
    with pytest.raises(FetchError, match="api-nms.aim.faa.gov refused the client_id.*separate"):
        sync.run_once()
    run(sync, clock, 23 * HOUR)
    assert set(server.log) == {"sign-in"} and len(server.log) < 35


def test_token_is_not_sent_to_another_host(clock, server, tmp_path):
    sync = syncer(server, tmp_path)
    seen = []
    sync.http.request = lambda method, url, **kw: seen.append(kw["headers"])
    sync._get("https://storage.example.com/file.gz")
    assert "Authorization" not in seen[0]


# ---- the daily limit


def test_daily_limit_stops_everything_until_the_next_day(clock, server, tmp_path, caplog):
    sync = syncer(server, tmp_path, limit=DailyLimit(20))
    run(sync, clock, 23 * HOUR)
    assert len(server.log) == 20
    assert caplog.text.count("daily limit of 20 NOTAM requests reached") == 1
    run(sync, clock, 1.5 * HOUR)  # past 00:00 UTC
    assert len(server.log) > 20


def test_daily_limit_survives_a_restart(clock, tmp_path):
    path = tmp_path / "cache" / "count.json"
    DailyLimit(2, path).spend()
    DailyLimit(2, path).spend()
    with pytest.raises(LimitReached):
        DailyLimit(2, path).spend()
    clock.t -= 24 * HOUR  # a clock that is wrong after a restart
    DailyLimit(2, path).spend()
    clock.t += 24 * HOUR
    with pytest.raises(RateLimited):
        DailyLimit(2, path).spend()


def test_unreadable_count_file(tmp_path, caplog):
    path = tmp_path / "count.json"
    path.write_text("")
    DailyLimit(2, path).spend()
    assert "can't read" in caplog.text


def test_two_processes_share_the_count(tmp_path):
    a, b = DailyLimit(2, tmp_path / "count.json"), DailyLimit(2, tmp_path / "count.json")
    a.spend()
    b.spend()
    with pytest.raises(LimitReached):
        a.spend()


# ---- reading replies


def core(i, pad=0):
    return {"properties": {"coreNOTAMData": {"notam": {"number": str(i), "text": 'É "quoted" }{ ' + "x" * pad}}}}


@pytest.mark.parametrize("wrap", [
    lambda items: json.dumps({"status": "Success", "data": {"geojson": items}}),
    lambda items: json.dumps({"type": "FeatureCollection", "features": items}, indent=2, ensure_ascii=False),
    lambda items: "\n".join(map(json.dumps, items)),
])
@pytest.mark.parametrize("pack", [bytes, gzip.compress, lambda b: gzip.compress(b[:99]) + gzip.compress(b[99:])])
def test_reads_any_wrapping(wrap, pack):
    items = [core(i, pad=i * 700) for i in range(150)]
    got = list(read_notams(io.BytesIO(pack(wrap(items).encode()))))
    assert got == [i["properties"]["coreNOTAMData"] for i in items]


@pytest.mark.parametrize("body, message", [
    (b'{"status": "Failure", "errors": [{"message": "bad date"}]}', "bad date"),
    (b"<html>maintenance</html>", "maintenance"),
    (json.dumps(core(1)).encode()[:-30], "middle of a NOTAM"),
    (gzip.compress(json.dumps(core(1)).encode())[:-9], "too early"),
])
def test_bad_replies(body, message):
    with pytest.raises(FetchError, match=message):
        list(read_notams(io.BytesIO(body), may_be_empty=True))


def test_no_changes_is_fine_but_an_empty_full_load_is_not():
    body = b'{"status": "Success", "data": {"geojson": []}}'
    assert list(read_notams(io.BytesIO(body), may_be_empty=True)) == []
    with pytest.raises(FetchError, match="no NOTAMs"):
        list(read_notams(io.BytesIO(body)))


# ---- choosing what to show


def db_with(*notams):
    db = NotamDB(":memory:")
    db.apply({"notam": {"id": n["number"], "location": "ROA", "classification": "DOM", "text": "X", **n}}
             for n in notams)
    db.db.executemany("INSERT INTO classes (name, covered) VALUES (?, 1e12)", [(c,) for c in CLASSIFICATIONS])
    return db


def numbers(db, airport="KROA", now=NOW):
    return [n.number for n in db.fetch(airport, now)]


def test_notams_start_and_expire_with_the_clock():
    db = db_with({"number": "ends", "effectiveEnd": "2026-12-23T00:40:00.000Z"},
                 {"number": "starts", "effectiveStart": "2026-12-23T00:40:00.000Z"})
    assert numbers(db) == ["ends"]
    assert numbers(db, now=NOW + dt.timedelta(minutes=15)) == ["starts"]


def test_international_copies_are_left_out_only_where_there_are_domestic_ones():
    db = db_with({"number": "a"}, {"number": "copy", "location": "KROA", "classification": "INTL"},
                 {"number": "uk", "location": "EGLL", "classification": "INTL"})
    assert numbers(db) == ["a"]
    assert numbers(db, "EGLL") == ["uk"]


def test_an_older_version_does_not_replace_a_newer_one():
    db = db_with({"number": "a", "text": "NEW", "lastUpdated": "2026-12-22T00:00:00Z"})
    db.apply([{"notam": {"id": "a", "number": "a", "location": "ROA", "text": "OLD",
                         "lastUpdated": "2026-12-21T00:00:00Z"}}])
    assert [n.text for n in db.fetch("KROA", NOW)] == ["NEW"]


def test_text_falls_back_to_the_translation():
    db = db_with()
    db.apply([{"notam": {"number": "1", "location": "ROA"}, "notamTranslation": [{"simpleText": "!ROA 1 X"}]}])
    assert db.fetch("KROA", NOW)[0].text == "!ROA 1 X"
