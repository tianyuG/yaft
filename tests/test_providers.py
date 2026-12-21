import datetime as dt
import json
from pathlib import Path

from yaft.providers.aircraft import Aircraft, parse_readsb
from yaft.providers.airports import AirportDB, read_index
from yaft.providers.earthquake import find_trigger, parse_feed
from yaft.providers.http import FixtureHttp
from yaft.providers.metar import MetarSource, decode
from yaft.providers.notam import FaaNotams
from yaft.providers.routes import plausible
from yaft.providers.weather import NWS, icon_from_nws

F = Path(__file__).parent / "fixtures"


def test_label_airline_vs_general_aviation():
    assert Aircraft("a", 0, 0, callsign="DAL1214", registration="N123DL").label == "DAL1214"
    assert Aircraft("a", 0, 0, callsign="N396DN", registration="N396DN").label == "N396DN"
    assert Aircraft("a", 0, 0, callsign="", registration="N1").label == "N1"
    assert Aircraft("abc", 0, 0).label == "ABC"


def test_emergency_detection_and_flight_level():
    a = Aircraft("a", 0, 0, squawk="7700", altitude_ft=35049)
    assert a.is_emergency and a.emergency_text == "EMERG" and a.flight_level == "350"
    assert Aircraft("a", 0, 0, emergency_status="nordo").is_emergency
    assert not Aircraft("a", 0, 0, squawk="1200", emergency_status="none").is_emergency
    assert Aircraft("a", 0, 0, on_ground=True).flight_level == "GND"


def test_parse_readsb_fixture_and_local_format():
    planes = parse_readsb(json.loads((F / "aircraft.json").read_text()))
    assert len(planes) > 5 and all(p.hex for p in planes)
    local = parse_readsb({"aircraft": [{"hex": "abc123", "lat": 1, "lon": 2, "alt_baro": "ground", "flight": "N1  "}]})
    assert local[0].on_ground and local[0].callsign == "N1"


def test_route_plausibility():
    a = Aircraft("a", 37.3, -80.0)  # over Roanoke
    assert plausible(a, (39.87, -75.24), (26.68, -80.10))  # PHL-PBI passes nearby
    assert not plausible(a, (33.94, -118.41), (21.32, -157.92))  # LAX-HNL does not


def test_metar_fixture_and_decode():
    m = MetarSource(FixtureHttp(F)).fetch("KROA")
    assert m.raw.startswith("KROA ") and m.flight_category == "VFR"
    lines = decode({"wdir": 240, "wspd": 12, "wgst": 20, "visib": "10+", "clouds": [{"cover": "BKN", "base": 2500}],
                    "temp": 18, "dewp": 9.4, "altim": 1016.9})
    assert lines == ["Wind 240° 12 gust 20 kt", "Vis 10+ SM", "Sky BKN025", "Temp 18°C / dew 9°C",
                     "Altim 30.03 inHg (1017 hPa)"]


def test_notams_filter_future():
    # At the fixtures' recorded time, so the result doesn't change as the real date passes
    # SAMPLE/002's end (2026-12-20).
    now = dt.datetime.fromisoformat(json.loads((F / "meta.json").read_text())["now"])
    n = FaaNotams(FixtureHttp(F), "https://x", "id", "secret").fetch("KROA", now)
    assert [x.number for x in n] == ["SAMPLE/001", "SAMPLE/002", "SAMPLE/003"]


def test_weather_fixture():
    nws = NWS(FixtureHttp(F), 37.271, -79.9414)
    w = nws.current()
    assert w.icon in {"clear", "partly", "cloudy", "rain", "snow", "thunder", "fog", "wind"}
    assert w.high_f is not None or w.low_f is not None
    assert isinstance(nws.alerts(), list)


def test_icon_mapping():
    assert icon_from_nws("https://api.weather.gov/icons/land/night/tsra_hi,40?size=medium") == ("thunder", False)
    assert icon_from_nws("https://api.weather.gov/icons/land/day/sct?size=medium") == ("partly", True)
    assert icon_from_nws("https://api.weather.gov/icons/land/day/wind_ovc?size=medium") == ("cloudy", True)
    assert icon_from_nws("https://api.weather.gov/icons/land/day/rain_showers,30/snow,50") == ("rain", True)


def test_earthquake_trigger_picks_largest_airport():
    db = AirportDB(read_index(F / "cache" / "ourairports" / "airports.index.csv"))
    quakes = parse_feed(json.loads((F / "usgs.json").read_text()))
    now = quakes[0].time + dt.timedelta(minutes=10)
    hit = find_trigger(quakes, db, min_magnitude=5.5, airport_radius_nm=150, home=(37.27, -79.94),
                       home_radius_nm=1000, max_age=dt.timedelta(hours=2), now=now)
    assert hit is not None
    quake, airport, dist = hit
    assert quake.id == "sample_big_near"  # the M7 is too far from home, the M3.1 too small
    assert airport.type == "large_airport" and dist <= 150
    assert quake.intensity == "MMI VII"
    # too old
    assert find_trigger(quakes, db, min_magnitude=5.5, airport_radius_nm=150, home=(37.27, -79.94),
                        home_radius_nm=1000, max_age=dt.timedelta(hours=2),
                        now=now + dt.timedelta(hours=3)) is None


def test_airport_lookup_and_names():
    db = AirportDB(read_index(F / "cache" / "ourairports" / "airports.index.csv"))
    a = db.find("ROA")
    assert a is db.find("KROA") and a.code_pair == "ROA/KROA"
    assert "Roanoke" in a.short_name and "Airport" not in a.short_name


def test_partial_routes_use_question_marks():
    from yaft.providers.routes import route_text
    assert route_text("RIC", "ATL") == "RIC–ATL"
    assert route_text("ROA", None) == "ROA–???"
    assert route_text(None, "ATL") == "???–ATL"
    assert route_text(None, None) == ""


def test_route_lookup_with_one_end_missing():
    from yaft.providers.routes import Routes

    class OneEnd:
        def get(self, url, **kw):
            class R:
                data = {"response": {"flightroute": {"origin": {"iata_code": "ROA", "latitude": 37.3,
                                                                "longitude": -79.97}, "destination": None}}}
            return R()

    a = Aircraft("abc123", 37.4, -79.9, callsign="AAL1234")
    assert Routes(OneEnd()).lookup(a) == "ROA–???"


def test_route_inferred_from_climb_or_descent_near_airport():
    from yaft.providers.airports import Airport
    from yaft.providers.routes import infer_from_airport

    roa = Airport("KROA", "KROA", "ROA", "medium_airport", "Roanoke", 37.3255, -79.9754, "US", "Roanoke")
    up = Aircraft("1", 37.34, -79.96, registration="N1", altitude_ft=2500, vertical_rate_fpm=900)
    down = Aircraft("2", 37.30, -79.99, registration="N2", altitude_ft=3000, vertical_rate_fpm=-700)
    level = Aircraft("3", 37.33, -79.97, registration="N3", altitude_ft=3000, vertical_rate_fpm=0)
    far = Aircraft("4", 37.9, -79.9, registration="N4", altitude_ft=2500, vertical_rate_fpm=900)
    known = Aircraft("5", 37.34, -79.96, callsign="AAL1", altitude_ft=2500, vertical_rate_fpm=900, route="ROA–CLT")
    infer_from_airport([up, down, level, far, known], roa)
    assert (up.route, down.route, level.route, far.route, known.route) == ("ROA–???", "???–ROA", "", "", "ROA–CLT")


def test_runways_from_fixture_and_surface_words():
    from yaft.providers.airports import AirportDB, surface_text
    from yaft.render.panel import runway_text
    db = AirportDB.load(F / "cache")
    rws = db.runways("KROA")
    assert [r.name for r in rws] == ["06/24", "16/34"]  # longest first
    assert runway_text(rws[0]) == "6,800 × 150 ft · asphalt, grooved · lit"
    assert surface_text("CONC") == "concrete" and surface_text("TURF-F") == "grass" and surface_text("XYZ") == "xyz"


def test_runway_list_only_downloaded_when_old(tmp_path):
    import os
    import shutil

    from yaft.providers.airports import AirportDB
    from yaft.providers.http import FetchError

    d = tmp_path / "ourairports"
    d.mkdir()
    shutil.copy(F / "cache" / "ourairports" / "airports.index.csv", d)
    runways = d / "runways.csv"
    shutil.copy(F / "cache" / "ourairports" / "runways.csv", runways)

    class CountingHttp:
        calls, fail = 0, False

        def download(self, url, dest):
            self.calls += 1
            if self.fail:
                raise FetchError("offline")
            shutil.copy(F / "cache" / "ourairports" / "runways.csv", dest)

    http = CountingHttp()
    db = AirportDB.load(tmp_path, http, runway_max_age_s=7 * 86400)
    assert http.calls == 0  # fresh copy: no download at start
    now = runways.stat().st_mtime
    assert not db.refresh_runways(now + 6 * 86400) and http.calls == 0
    assert db.refresh_runways(now + 8 * 86400) and http.calls == 1  # a week old: fetched again
    assert db.runways("KROA")

    os.utime(runways, (now, now))  # old again, and now the download fails
    http.fail = True
    assert not db.refresh_runways(now + 8 * 86400) and http.calls == 2
    assert not db.refresh_runways(now + 8 * 86400 + 60) and http.calls == 2  # waits before retrying
    assert db.runways("KROA")  # the old list is still used
