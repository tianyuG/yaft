"""How often the main loop asks for aircraft, with and without emergency checks."""

from pathlib import Path

import pytest
from test_config_scheduler import example

from yaft import config
from yaft.app import App
from yaft.providers.http import FixtureHttp

F = Path(__file__).parent / "fixtures"
KEYED = {"aircraft": {"api_key": "abc"}}


class AircraftRequests(FixtureHttp):
    count = 0

    def _request(self, method, url, *, fixture=None, **kw):
        self.count += fixture == "aircraft"
        return super()._request(method, url, fixture=fixture, **kw)


class PartialDisplay:
    name = "fake"
    native = True
    supports_partial = True
    updates = 0

    def show(self, image, full=True):
        self.updates += 1

    def set_quiet(self, quiet):
        pass

    def close(self):
        pass


def run_for(monkeypatch, minutes, **aircraft):
    """Run the loop on a simulated clock. Returns (aircraft requests, screen updates)."""
    import yaft.app as app_mod

    cfg = config.load(F / "config.toml", F / "secrets.toml")
    for k, v in aircraft.items():
        setattr(cfg.config.aircraft, k, v)
    http = AircraftRequests(F)
    app = App(cfg, http, cache_dir=F / "cache", offline=True)
    app.usgs = None
    monkeypatch.setattr(app, "render_frame", lambda clock_time, advance: app.gather(clock_time, advance))
    monkeypatch.setattr(app_mod, "to_native", lambda img, cfg: img)
    t = [1_797_000_000.0]
    end = t[0] + minutes * 60

    def fake_sleep(sec):
        t[0] += sec
        if t[0] >= end:
            raise KeyboardInterrupt

    monkeypatch.setattr(app_mod.time, "time", lambda: t[0])
    monkeypatch.setattr(app_mod.time, "monotonic", lambda: t[0])
    monkeypatch.setattr(app_mod.time, "sleep", fake_sleep)
    display = PartialDisplay()
    with pytest.raises(KeyboardInterrupt):
        app.run(display)
    return http.count, display.updates


def test_one_request_per_screen_update_by_default(monkeypatch):
    requests, updates = run_for(monkeypatch, 20)
    assert updates >= 19
    assert requests == updates


def test_emergency_checks_ask_in_between(monkeypatch):
    requests, updates = run_for(monkeypatch, 20, redraw_on_emergency=True)
    assert requests > 1.5 * updates


def test_request_estimate_follows_the_setting():
    def warnings(**aircraft):
        d = example()
        d["config"]["aircraft"].update(aircraft)
        return [w for w in config.parse(d, KEYED).warnings if "requests a day" in w]

    assert "1440 requests a day" in warnings()[0]
    assert "2880 requests a day" in warnings(redraw_on_emergency=True)[0]
    assert not warnings(daily_limit=1440)
    assert warnings(daily_limit=1440, redraw_on_emergency=True)
    assert not warnings(poll_interval=90)
