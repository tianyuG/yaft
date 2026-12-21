import datetime as dt
from pathlib import Path

import pytest

from yaft import config
from yaft.app import App
from yaft.providers.aircraft import Aircraft
from yaft.providers.http import FixtureHttp
from yaft.providers.weather import Alert
from yaft.render.palette import BW, GREY8

COLOURS = BW.colours
from yaft.render.screen import render

F = Path(__file__).parent / "fixtures"
NOW = dt.datetime(2026, 12, 7, 20, 24, tzinfo=dt.timezone(dt.timedelta(hours=-5)))


@pytest.fixture
def app():
    cfg = config.load(F / "config.toml", F / "secrets.toml")
    return App(cfg, FixtureHttp(F), cache_dir=F / "cache", offline=True, clock=lambda: NOW)


def test_fixture_frame_uses_only_panel_colours(app):
    img = app.render_frame(NOW)
    assert img.size == (1200, 825)
    assert set(c for _, c in img.getcolors(1 << 20)) <= set(COLOURS.values())


def test_frames_are_deterministic(tmp_path):
    def one():
        cfg = config.load(F / "config.toml", F / "secrets.toml")
        a = App(cfg, FixtureHttp(F), cache_dir=F / "cache", offline=True, clock=lambda: NOW)
        return a.render_frame(NOW).tobytes()
    assert one() == one()


def test_notam_pages_fit_and_advance(app):
    # How many fit depends on the space left, so check the pages rather than their exact split.
    # At the font's own line height the three fixture NOTAMs need more than one page.
    app.cfg.theme.panel_mono_line_spacing = 0
    shown = []
    for _ in range(6):
        d = app.gather(NOW)
        render(d, app.cfg)
        shown.append(d.panel.notam_shown)
    n_pages = next(i for i, page in enumerate(shown) if i and page[0] == 0)
    assert 1 < n_pages <= 3  # the fixture's long middle NOTAM can't share a page with the first
    assert [i for page in shown[:n_pages] for i in page] == [0, 1, 2]  # every NOTAM, in order, once
    assert shown[n_pages:2 * n_pages] == shown[:n_pages]  # then round again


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
    # the clock box (top right) switches to the severe colours
    t = app.cfg.theme
    assert t.clock_bg_severe != t.clock_bg
    assert img.getpixel((img.width - 5, 5)) == COLOURS[t.clock_bg_severe]
    plain = render(app.gather(NOW), app.cfg)
    assert plain.getpixel((plain.width - 5, 5)) == COLOURS[t.clock_bg]


def test_request_count_is_on_the_credit_line(app):
    from PIL import ImageChops
    data = app.gather(NOW)
    plain = render(data, app.cfg)
    data.map.feed_usage = "123/500"
    size = plain.height  # the map is the square on the left
    changed = ImageChops.difference(plain, render(data, app.cfg)).getbbox()
    assert changed and changed[0] > size / 2 and changed[1] >= size - 20 and changed[2] <= size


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
    ("inkplate10_bw", "portrait", (825, 1200), BW),
    ("inkplate10_grey", "landscape", (1200, 825), GREY8),
    ("inkplate10_grey", "portrait", (825, 1200), GREY8),
])
def test_profiles_and_orientations(profile, orientation, size, palette):
    from yaft.render.screen import to_native
    cfg = config.load(F / "config.toml", F / "secrets.toml", {"profile": profile, "orientation": orientation})
    app = App(cfg, FixtureHttp(F), cache_dir=F / "cache", offline=True, clock=lambda: NOW)
    img = app.render_frame(NOW)
    assert img.size == size
    assert set(c for _, c in img.getcolors(1 << 22)) <= set(palette.colours.values())
    assert to_native(img, cfg).size == (cfg.profile.width, cfg.profile.height)


def test_font_weights_fall_back_and_glyph_font_fills_gaps(tmp_path):
    from yaft.config import FontFamily, FontsConfig
    from yaft.render import fonts

    mono = Path("/System/Library/Fonts/Menlo.ttc")
    if not mono.exists():
        pytest.skip("needs macOS's Menlo")
    try:
        fonts.configure(FontsConfig(mono=FontFamily(regular=f"{mono}#0", bold=f"{mono}#1"), glyph=f"{mono}#0"))
        light, regular = fonts.font("mono_light", 20), fonts.font("mono", 20)
        assert light.main is regular.main  # no light weight: regular stands in
        assert fonts.font("mono_extrabold_italic", 20).main is fonts.font("mono_bold", 20).main
        assert fonts.font("clock", 20).main is fonts.font("sans_extrabold", 20).main
        with pytest.raises(KeyError):
            fonts.font("serif", 20)
    finally:
        fonts.configure(FontsConfig())


def test_bundled_iosevka_term_is_the_default_mono_font():
    from yaft.config import FontsConfig
    from yaft.render import fonts

    fonts.configure(FontsConfig())
    expect = {"mono": "Regular", "mono_italic": "Italic", "mono_bold": "Bold", "mono_bold_italic": "BoldItalic",
              "mono_light": "Regular", "mono_extrabold_italic": "BoldItalic"}
    for role, style in expect.items():
        assert Path(fonts.font(role, 20).main.path).name == f"IosevkaTerm-{style}.ttf", role


# Every non-ASCII character yaft writes itself, plus arrows and shapes a label may use.
RENDERED = "×¼½¾·…±–—°©€→←↑↓▲▼►◄■□●○█─│"


@pytest.mark.parametrize("style", ["Regular", "Italic", "Bold", "BoldItalic"])
def test_bundled_iosevka_term_covers_rendered_characters(style):
    from yaft.render import fonts

    f = fonts._load(str(fonts.ASSETS / f"IosevkaTerm-{style}.ttf"), 0, 20)
    printable = "".join(chr(c) for c in range(0x21, 0x7F))
    assert [ch for ch in printable + RENDERED if not fonts._has_glyph(f, ch) or (ch.isascii() and not f.getbbox(ch))] == []
    assert not fonts._has_glyph(f, "≠")  # outside the subset: falls to the glyph font


def test_glyph_font_used_for_missing_characters():
    from yaft.config import FontsConfig
    from yaft.render import fonts

    glyph = next((p for p in (Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
                              Path("/System/Library/Fonts/Menlo.ttc")) if p.exists()), None)
    if glyph is None:
        pytest.skip("needs DejaVu Sans or macOS's Menlo")
    try:
        fonts.configure(FontsConfig(glyph=str(glyph)))
        f = fonts.font("mono", 20)
        runs = f.runs("ALT ≠ 350 ▲")  # Iosevka Term (subset) has ▲ but not ≠
        assert [seg for seg, _ in runs] == ["ALT ", "≠", " 350 ▲"]
        assert runs[1][1] is f.glyph and runs[0][1] is f.main
    finally:
        fonts.configure(FontsConfig())


def test_decoded_metar_reads_as_one_sentence():
    from yaft.render.panel import decoded_sentence
    assert decoded_sentence(["Wind VRB 3 kt", "Vis 10+ SM", "Sky clear", "Temp 8°C / dew -1°C"]) == \
        "Wind VRB 3 kt, vis 10+ SM, sky clear, temp 8°C / dew -1°C"
    assert decoded_sentence(["Wind calm", "VFR only"]) == "Wind calm, VFR only"


def test_every_stop_shows_its_runways(app):
    seen = {}
    for stop in app.scheduler.stops:
        app.scheduler.index = app.scheduler.stops.index(stop)
        d = app.gather(NOW)
        seen[stop.key] = (d.panel.airport.ident, [r.name for r in d.panel.runways])
    # the watched aerodrome and the home stop (which uses the nearest airport) both get runways
    assert seen["KROA"] == ("KROA", ["06/24", "16/34"])
    assert seen["HOME"][1]


def test_date_line_can_be_hidden():
    cfg = config.load(F / "config.toml", F / "secrets.toml")
    with_date = App(cfg, FixtureHttp(F), cache_dir=F / "cache", offline=True, clock=lambda: NOW).render_frame(NOW)
    cfg.config.date_format = ""
    without = App(cfg, FixtureHttp(F), cache_dir=F / "cache", offline=True, clock=lambda: NOW).render_frame(NOW)
    assert with_date.tobytes() != without.tobytes()


def test_sans_font_added_after_start_is_picked_up(tmp_path):
    import shutil

    from yaft.config import FontFamily, FontsConfig
    from yaft.render import fonts

    sans = tmp_path / "Sans-Book.ttf"
    cfg = FontsConfig(sans=FontFamily(regular=str(sans)))
    try:
        fonts.configure(cfg)
        assert Path(fonts.font("sans", 20).main.path) != sans  # not there yet: a fallback
        shutil.copy(fonts.ASSETS / "IosevkaTerm-Regular.ttf", sans)
        fonts.configure(cfg)  # done for every frame
        assert Path(fonts.font("sans", 20).main.path) == sans
    finally:
        fonts.configure(FontsConfig())


def test_font_path_from_another_computer_falls_back_to_assets_fonts(tmp_path):
    from yaft.config import _resolve_font

    path, ok = _resolve_font("/Users/someone/yaft/assets/fonts/IosevkaTerm-Bold.ttf", tmp_path)
    assert ok and Path(path).parent.name == "fonts" and Path(path).name == "IosevkaTerm-Bold.ttf"
    path, ok = _resolve_font("assets/fonts/Nope-Regular.ttf", tmp_path)
    assert not ok and path == str(tmp_path / "assets/fonts/Nope-Regular.ttf")
