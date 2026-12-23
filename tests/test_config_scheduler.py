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
    raw["theme"]["bogus"] = 1
    with pytest.raises(ConfigError) as e:
        config.parse(raw)
    text = str(e.value)
    assert "facing" in text and "refresh" in text and "bogus" in text


def test_refresh_must_be_shorter_than_duration():
    raw = example()
    raw["aerodromes"]["watch"][0]["duration"] = 200
    with pytest.raises(ConfigError, match="shorter than `duration`"):
        config.parse(raw)


def test_secrets_from_file():
    c = config.parse(example(), {"faa_notam": {"client_id": "a", "client_secret": "b"}})
    assert c.secrets.has_faa
    assert c.secrets.faa_url == "https://api-staging.cgifederal-aim.com"


def test_notam_interval_and_daily_limit():
    def parsed(**settings):
        raw = example()
        raw["config"].update(settings)
        return config.parse(raw)

    assert (parsed().config.notam_interval, parsed().config.notam_daily_limit) == (60, 101)
    assert parsed(notam_interval=3).config.notam_daily_limit == 703
    assert any("normal day" in w for w in parsed(notam_interval=3, notam_daily_limit=100).warnings)
    with pytest.raises(ConfigError, match="notam_interval"):
        parsed(notam_interval=2)


def test_notam_server_address():
    def parsed(url):
        return config.parse(example(), {"faa_notam": {"client_id": "a", "client_secret": "b", "url": url}})

    # the address as the FAA's email gives it
    assert parsed("https://api-nms.aim.faa.gov/nmsapi/v1").secrets.faa_url == "https://api-nms.aim.faa.gov"
    old = parsed("https://external-api.faa.gov/notamapi/v1/notams")
    assert old.secrets.faa_url == "https://api-staging.cgifederal-aim.com"
    assert any("old NOTAM API" in w for w in old.warnings)
    with pytest.raises(ConfigError, match="https://"):
        parsed("http://api-nms.aim.faa.gov")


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


def test_removed_theme_colours_are_ignored_with_a_warning():
    raw = example()
    raw["theme"].update(clock_fg="purple", map_bg="white", datablock_font_size=16)
    c = config.parse(raw)
    assert any("`clock_fg`, `map_bg` no longer used" in w for w in c.warnings)
    assert c.theme.datablock_font_size == 16  # the rest of [theme] still counts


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
