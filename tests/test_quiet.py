import datetime as dt
from pathlib import Path

import pytest

from yaft import config
from yaft.app import App
from yaft.config import ConfigError
from yaft.providers.http import FixtureHttp
from yaft.quiet import in_window, parse_hhmm, window_end

F = Path(__file__).parent / "fixtures"
TZ = dt.timezone(dt.timedelta(hours=-5))
T = parse_hhmm


def test_window_wraps_midnight():
    assert in_window(T("23:30"), T("23:00"), T("07:00"))
    assert in_window(T("03:00"), T("23:00"), T("07:00"))
    assert not in_window(T("07:00"), T("23:00"), T("07:00"))
    assert not in_window(T("12:00"), T("23:00"), T("07:00"))
    assert in_window(T("13:00"), T("12:00"), T("14:00"))


def test_window_end():
    night = dt.datetime(2026, 12, 7, 23, 30, tzinfo=TZ)
    assert window_end(night, T("23:00"), T("07:00")) == dt.datetime(2026, 12, 8, 7, 0, tzinfo=TZ)
    early = dt.datetime(2026, 12, 8, 3, 0, tzinfo=TZ)
    assert window_end(early, T("23:00"), T("07:00")) == dt.datetime(2026, 12, 8, 7, 0, tzinfo=TZ)
    assert window_end(dt.datetime(2026, 12, 8, 12, 0, tzinfo=TZ), T("23:00"), T("07:00")) is None


def test_bad_times_rejected():
    raw = {"config": {"location": "x", "quiet_hours": {"enabled": True, "start": "11pm", "end": "07:00",
                                                       "wake_minutes": 0}},
           "aerodromes": {"watch": [{"identifier": "KROA"}]}}
    with pytest.raises(ConfigError) as e:
        config.parse(raw)
    assert "24-hour time" in str(e.value) and "wake_minutes" in str(e.value)


def test_old_quiet_settings_warn_not_fail():
    raw = {"config": {"location": "x", "quiet_hours": {"enabled": True, "refresh": 3600,
                                                       "wake_for_emergencies": False}},
           "aerodromes": {"watch": [{"identifier": "KROA"}]}}
    c = config.parse(raw)
    assert any("`refresh`, `wake_for_emergencies` no longer used" in w for w in c.warnings)


def test_map_note_during_quiet_hours():
    cfg = config.load(F / "config.toml", F / "secrets.toml")
    cfg.config.quiet_hours.enabled = True
    night = dt.datetime(2026, 12, 7, 23, 30, tzinfo=TZ)
    app = App(cfg, FixtureHttp(F), cache_dir=F / "cache", offline=True, clock=lambda: night)
    assert app.asleep()
    app.wake()
    assert not app.asleep()
    assert app.gather(night).map.note == "awake until 23:45"
    day = dt.datetime(2026, 12, 7, 12, 0, tzinfo=TZ)
    app.clock = lambda: day
    assert app.gather(day).map.note == ""


class FakeDisplay:
    name = "fake"
    native = True
    supports_partial = False

    def __init__(self):
        self.shown = []
        self.quiet = []

    def show(self, image, full=True):
        self.shown.append(image)

    def set_quiet(self, quiet):
        self.quiet.append(quiet)

    def close(self):
        pass


class CountingHttp(FixtureHttp):
    calls = 0

    def _request(self, *a, **kw):
        CountingHttp.calls += 1
        return super()._request(*a, **kw)


def test_quiet_hours_sleep_until_a_key(monkeypatch):
    """Quiet hours: one quiet frame, no requests; a key press wakes without changing aerodrome."""
    import yaft.app as app_mod

    cfg = config.load(F / "config.toml", F / "secrets.toml")
    cfg.config.quiet_hours.enabled = True
    night = dt.datetime(2026, 12, 7, 23, 30, tzinfo=TZ)
    app = App(cfg, CountingHttp(F), cache_dir=F / "cache", offline=True, clock=lambda: night)
    app.usgs = None
    first_stop = app.scheduler.current.key
    disp = FakeDisplay()
    t = [1000.0]
    sleeps = [0]

    def fake_sleep(sec):
        t[0] += sec
        sleeps[0] += 1
        if sleeps[0] == 120:  # a minute asleep: nothing should have been fetched
            assert len(disp.shown) == 1 and disp.quiet == [True]
            assert CountingHttp.calls == 0
            app.commands.put("next")
        if sleeps[0] == 200:
            raise KeyboardInterrupt

    # The real one waits for a subprocess, which can use up the simulated sleeps.
    monkeypatch.setattr(app_mod, "time_synced", lambda: True)
    monkeypatch.setattr(app_mod.time, "monotonic", lambda: t[0])
    monkeypatch.setattr(app_mod.time, "sleep", fake_sleep)
    CountingHttp.calls = 0
    with pytest.raises(KeyboardInterrupt):
        app.run(disp)
    assert disp.quiet == [True, False]
    assert len(disp.shown) == 2  # the quiet screen, then the woken map
    assert app.scheduler.current.key == first_stop  # the wake press didn't step
    assert app.awake_until == night + dt.timedelta(minutes=15)
