import tomllib
from pathlib import Path

import pytest

from yaft import config
from yaft.config import ConfigError, StopSettings
from yaft.scheduler import Scheduler, Stop

ROOT = Path(__file__).resolve().parents[1]


def example():
    return tomllib.loads((ROOT / "config.example.toml").read_text())


def test_example_config_is_valid():
    c = config.parse(example())
    assert c.aerodromes.watch[0].identifier == "KROA"
    assert [w for w in c.warnings if "theme.fonts" not in w] == []  # font files are local, not in git


def test_example_config_mono_fonts_are_bundled():
    c = config.parse(example(), base_dir=ROOT)
    assert [w for w in c.warnings if "theme.fonts.mono" in w] == []
    assert Path(c.theme.fonts.mono.bold_italic).name == "IosevkaTerm-BoldItalic.ttf"


def test_problems_are_all_reported():
    raw = example()
    raw["config"]["facing"] = "UP"
    raw["aerodromes"]["watch"][0]["refresh"] = 60
    raw["theme"]["clock_fg"] = "purple"
    raw["theme"]["bogus"] = 1
    with pytest.raises(ConfigError) as e:
        config.parse(raw)
    text = str(e.value)
    assert "facing" in text and "refresh" in text and "purple" in text and "bogus" in text


def test_refresh_must_be_shorter_than_duration():
    raw = example()
    raw["aerodromes"]["watch"][0]["duration"] = 200
    with pytest.raises(ConfigError, match="shorter than `duration`"):
        config.parse(raw)


def test_low_contrast_warns():
    raw = example()
    raw["config"]["display"].update(profile="inkplate10_grey", driver="png")
    raw["theme"]["panel_fg"] = "light"
    c = config.parse(raw)
    assert any("panel_fg" in w for w in c.warnings)


def test_secrets_from_file():
    c = config.parse(example(), {"faa_notam": {"client_id": "a", "client_secret": "b"}})
    assert c.secrets.has_faa


def stop(key, duration=100, refresh=50):
    return Stop(key, "aerodrome", 0, 0, StopSettings(duration=duration, refresh=refresh), 50, 10)


def test_scheduler_rotation_override_and_notams():
    s = Scheduler([stop("A"), stop("B")], now=0)
    assert s.current.key == "A"
    assert not s.tick(50)
    assert s.tick(100) and s.current.key == "B"
    s.step(+1, 110)
    assert s.current.key == "A"
    s.step(-1, 120)
    assert s.current.key == "B"
    eq = stop("EQ")
    s.start_override(eq, until=500, now=130)
    assert s.current.key == "EQ"
    assert not s.tick(400)
    assert s.tick(500) and s.current.key == "B"
    assert s.next_notam_page() == 0
    assert s.next_notam_page(advance=False) == 0
    assert s.next_notam_page() == 1
    assert s.next_notam_page(advance=False) == 1
    assert s.next_notam_page() == 2


def test_theme_colours_checked_against_panel_palette():
    raw = example()
    raw["config"]["display"]["profile"] = "inkplate10_bw"
    raw["theme"]["alert_bg"] = "red"
    with pytest.raises(ConfigError, match="can't show"):
        config.parse(raw)  # black and white only
    raw["config"]["display"].update(profile="inkplate10_grey", driver="png")
    del raw["theme"]
    raw["theme"] = {"map_bg": "grey3"}
    c = config.parse(raw)
    assert c.theme.map_bg == "grey3" and c.theme.clock_bg == "black"  # rest from the panel defaults


def test_default_profile_is_inkplate10_bw():
    raw = example()
    del raw["config"]["display"]["profile"]
    assert config.parse(raw).profile.name == "inkplate10_bw"


def test_removed_photopainter_settings():
    raw = example()
    raw["config"]["display"]["driver"] = "epd7in3e"
    with pytest.raises(ConfigError, match="driver"):
        config.parse(raw)
    raw = example()
    raw["config"]["display"]["profile"] = "e6_7in3"
    with pytest.raises(ConfigError, match="profile"):
        config.parse(raw)
    raw = example()
    raw["config"]["buttons"] = {"next_gpio": 5, "previous_gpio": 6}
    assert any("buttons" in w for w in config.parse(raw).warnings)


def _with_atc(*sources):
    raw = example()
    raw["aerodromes"]["watch"][0]["atc"] = list(sources)
    return raw


def test_atc_sources_parse():
    c = config.parse(_with_atc(
        {"title": "KROA Tower", "url": "http://pi.local:8000/kroa_twr"},
        {"title": " KROA App/Dep #2 ", "url": "https://example.com/kroa_app2.pls"},
    ))
    atc = c.aerodromes.watch[0].atc
    assert [(s.title, s.url) for s in atc] == [
        ("KROA Tower", "http://pi.local:8000/kroa_twr"),
        ("KROA App/Dep #2", "https://example.com/kroa_app2.pls"),
    ]


def test_atc_sources_default_to_none():
    assert config.parse(example()).aerodromes.watch[0].atc == []


def test_atc_source_problems():
    with pytest.raises(ConfigError) as e:
        config.parse(_with_atc({"title": "", "url": "ftp://x"}, {"title": "Gnd", "freq": 121.9}))
    text = str(e.value)
    assert "`title` is missing" in text
    assert "should start with http" in text
    assert "`url` is missing" in text
    assert "unknown setting `freq`" in text


def test_atc_must_be_blocks():
    raw = example()
    raw["aerodromes"]["watch"][0]["atc"] = "http://x"
    with pytest.raises(ConfigError, match=r"\[\[aerodromes.watch.atc\]\]"):
        config.parse(raw)


def test_atc_toml_syntax():
    text = (ROOT / "config.example.toml").read_text() + '''
[[aerodromes.watch.atc]]
title = "KIAD Tower"
url = "http://pi.local:8000/kiad_twr"
'''
    c = config.parse(tomllib.loads(text))
    assert [s.title for s in c.aerodromes.watch[-1].atc] == ["KIAD Tower"]
