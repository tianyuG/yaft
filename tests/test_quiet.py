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
                                                       "refresh": 60}},
           "aerodromes": {"watch": [{"identifier": "KROA"}]}}
    with pytest.raises(ConfigError) as e:
        config.parse(raw)
    assert "24-hour time" in str(e.value) and "min_refresh" in str(e.value)


def test_map_note_during_quiet_hours():
    cfg = config.load(F / "config.toml", F / "secrets.toml")
    cfg.config.quiet_hours.enabled = True
    night = dt.datetime(2026, 12, 7, 23, 30, tzinfo=TZ)
    app = App(cfg, FixtureHttp(F), cache_dir=F / "cache", offline=True, clock=lambda: night)
    assert app.gather(night).map.note == "quiet until 07:00"
    day = dt.datetime(2026, 12, 7, 12, 0, tzinfo=TZ)
    app.clock = lambda: day
    assert app.gather(day).map.note == ""
