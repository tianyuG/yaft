import datetime as dt
from pathlib import Path

import pytest

from yaft import config
from yaft.app import App
from yaft.providers.aircraft import Aircraft
from yaft.providers.http import FixtureHttp
from yaft.providers.weather import Alert
from yaft.render.palette import E6, GREY16

COLOURS = E6.colours
from yaft.render.screen import render

F = Path(__file__).parent / "fixtures"
NOW = dt.datetime(2026, 12, 7, 20, 24, tzinfo=dt.timezone(dt.timedelta(hours=-5)))


@pytest.fixture
def app():
    cfg = config.load(F / "config.toml", F / "secrets.toml")
    return App(cfg, FixtureHttp(F), cache_dir=F / "cache", offline=True, clock=lambda: NOW)


def test_fixture_frame_uses_only_panel_colours(app):
    img = app.render_frame(NOW)
    assert img.size == (800, 480)
    assert set(c for _, c in img.getcolors(1 << 20)) <= set(COLOURS.values())


def test_frames_are_deterministic(tmp_path):
    def one():
        cfg = config.load(F / "config.toml", F / "secrets.toml")
        a = App(cfg, FixtureHttp(F), cache_dir=F / "cache", offline=True, clock=lambda: NOW)
        return a.render_frame(NOW).tobytes()
    assert one() == one()


def test_notam_pages_fit_and_advance(app):
    # The fixture's middle NOTAM is deliberately too long to share a page, so each gets its own.
    shown = []
    for _ in range(4):
        d = app.gather(NOW)
        render(d, app.cfg)
        shown.append(d.panel.notam_shown)
    assert shown == [[0], [1], [2], [0]]


def test_notam_pages_pack_short_notams(app):
    from yaft.providers.notam import Notam
    from yaft.render.panel import notam_pages
    from yaft.render.screen import style_for

    st = style_for(app.cfg)
    short = [Notam(f"12/{i:03d}", "RWY 06 PAPI U/S", None, None) for i in range(10)]
    pages = notam_pages(short, st, 300, 200)
    assert len(pages) > 1 and all(len(p) > 1 for p in pages[:-1])
    assert [i for p in pages for i in p] == list(range(10))
    long = [Notam("1/1", "WORD " * 400, None, None)] + short[:2]
    assert notam_pages(long, st, 300, 200)[0] == [0]


def test_emergency_and_alert_render(app):
    data = app.gather(NOW)
    em = Aircraft("e00001", data.map.center[0] + 0.05, data.map.center[1], callsign="TST123", type="B738",
                  squawk="7700", altitude_ft=12000, ground_speed_kt=280, track_deg=90)
    data.map.aircraft.append(em)
    data.map.full.add(em.hex)
    data.panel.alerts = [Alert("Winter Storm Warning", "Severe", "", NOW + dt.timedelta(hours=6))]
    data.panel.alert_level = "severe"
    img = render(data, app.cfg)
    # the clock box turns red and the emergency label is red
    assert img.getpixel((790, 5)) == COLOURS["red"]
    reds_on_map = sum(1 for x in range(0, 480, 2) for y in range(0, 480, 2) if img.getpixel((x, y)) == COLOURS["red"])
    assert reds_on_map > 50


def test_clock_unsynced_shows_dashes(app):
    data = app.gather(None)
    assert data.panel.clock is None
    render(data, app.cfg)  # must not raise


def test_home_stop_uses_nearby_basemap(app):
    app.scheduler.step(+1, 0)
    assert app.scheduler.current.key == "HOME"
    d = app.gather(NOW)
    assert d.map.layer is not None and d.map.corner_label == "HOME"


@pytest.mark.parametrize("profile,orientation,size,palette", [
    ("e6_7in3", "portrait", (480, 800), E6),
    ("grey16_10in3", "landscape", (1872, 1404), GREY16),
    ("grey16_10in3", "portrait", (1404, 1872), GREY16),
])
def test_profiles_and_orientations(profile, orientation, size, palette):
    from yaft.render.screen import to_native
    cfg = config.load(F / "config.toml", F / "secrets.toml", {"profile": profile, "orientation": orientation})
    app = App(cfg, FixtureHttp(F), cache_dir=F / "cache", offline=True, clock=lambda: NOW)
    img = app.render_frame(NOW)
    assert img.size == size
    assert set(c for _, c in img.getcolors(1 << 22)) <= set(palette.colours.values())
    assert to_native(img, cfg).size == (cfg.profile.width, cfg.profile.height)
