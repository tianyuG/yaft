import datetime as dt

import pytest

from yaft import geo
from yaft.timefmt import DEFAULT_DATE_FORMAT, clock_text, date_text, zulu_offset


@pytest.mark.parametrize("minutes,expected", [
    (-240, "Z-4"), (-300, "Z-5"), (330, "Z+5½"), (345, "Z+5¾"), (-570, "Z-9½"),
    (0, "Z±0"), (540, "Z+9"), (765, "Z+12¾"),
])
def test_zulu_offset(minutes, expected):
    assert zulu_offset(dt.timedelta(minutes=minutes)) == expected


def test_clock_text():
    t = dt.datetime(2026, 12, 7, 14, 5)
    assert clock_text(t, True) == ("14:05", "")
    assert clock_text(t, False) == (" 2:05", "PM")
    assert clock_text(t.replace(hour=0), False) == ("12:05", "AM")


def test_distance_and_bearing():
    # KROA to KATL is roughly 310 NM, heading south-west
    d = geo.distance_nm(37.3255, -79.9754, 33.6367, -84.4281)
    assert 300 < d < 320
    assert 215 < geo.bearing_deg(37.3255, -79.9754, 33.6367, -84.4281) < 235


def test_units():
    assert geo.to_nm(1, "nm") == 1
    assert abs(geo.from_nm(geo.to_nm(50, "mi"), "mi") - 50) < 1e-9


def test_projection_rotation():
    p = geo.Projection(37.0, -80.0, 10, 480)
    x, y = p.project(37.1, -80.0)  # north of centre
    assert abs(x - 240) < 0.5 and y < 240
    p_east_up = geo.Projection(37.0, -80.0, 10, 480, up_deg=90)
    x, y = p_east_up.project(37.0, -79.9)  # east of centre is up
    assert abs(x - 240) < 0.5 and y < 240
    x, y = p_east_up.project(37.1, -80.0)  # north is now to the left
    assert x < 240 and abs(y - 240) < 0.5


def test_simplify_keeps_ends():
    pts = [(0, 0), (1, 0.01), (2, 0), (3, 5), (4, 0)]
    s = geo.simplify(pts, 0.1)
    assert s[0] == (0, 0) and s[-1] == (4, 0) and (3, 5) in s and (1, 0.01) not in s


def test_date_text():
    t = dt.datetime(2026, 12, 11, 14, 5)
    assert date_text(t, DEFAULT_DATE_FORMAT) == "11 Dec 2026 (Fri)"
    assert date_text(t.replace(day=7), DEFAULT_DATE_FORMAT) == "7 Dec 2026 (Mon)"  # no leading zero
    assert date_text(t, "%Y-%m-%d") == "2026-12-11"
    assert date_text(t, "") == ""
