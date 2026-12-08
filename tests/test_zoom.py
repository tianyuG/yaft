from yaft.zoom import Target, ZoomRotator, radius_rungs


def test_rungs_double_and_drop_near_duplicate():
    assert radius_rungs(25, 50) == [25, 50]
    assert radius_rungs(10, 50) == [10, 20, 50]
    assert radius_rungs(10, 40) == [10, 20, 40]
    assert radius_rungs(30, 30) == [30]


def make_targets():
    # 15 aircraft inside 25 NM, 15 more between 25 and 50 NM
    near = [Target(f"n{i:02d}", 1 + i) for i in range(15)]
    far = [Target(f"f{i:02d}", 26 + i) for i in range(15)]
    return near, far


def test_worked_example_from_plan():
    near, far = make_targets()
    rot = ZoomRotator.from_settings(25, 50, min_aircraft=3, max_aircraft=10)
    targets = near + far

    f1 = rot.next_frame(targets)
    assert f1.radius_nm == 25
    assert len(f1.full) == 10 and len(f1.reduced) == 5
    first_full = set(f1.full)

    f2 = rot.next_frame(targets)
    assert f2.radius_nm == 25
    assert len(f2.full) == 10
    # the 5 that only had reduced labels now get full ones
    assert set(f1.reduced) <= set(f2.full)
    assert len(set(f2.full) & first_full) == 5

    f3 = rot.next_frame(targets)
    assert f3.radius_nm == 50
    assert len(f3.full) == 10 and len(f3.reduced) == 20
    assert all(k.startswith("f") for k in f3.full)

    f4 = rot.next_frame(targets)
    assert f4.radius_nm == 50
    assert {k for k in f4.full if k.startswith("f")} == {t.key for t in far} - set(f3.full)

    # everything has been shown: start over at the starting radius
    f5 = rot.next_frame(targets)
    assert f5.radius_nm == 25
    assert set(f5.full) == {t.key for t in near[:10]}


def test_starting_rung_respects_min_aircraft():
    rot = ZoomRotator.from_settings(10, 50, min_aircraft=3, max_aircraft=6)
    targets = [Target("a", 5), Target("b", 15), Target("c", 30)]
    assert rot.next_frame(targets).radius_nm == 50
    rot2 = ZoomRotator.from_settings(10, 50, min_aircraft=2, max_aircraft=6)
    assert rot2.next_frame(targets).radius_nm == 20


def test_empty_sky_uses_max_radius():
    rot = ZoomRotator.from_settings(10, 50, min_aircraft=1, max_aircraft=6)
    f = rot.next_frame([])
    assert f.radius_nm == 50 and f.full == [] and f.reduced == []


def test_emergency_always_full_and_widens_view():
    rot = ZoomRotator.from_settings(10, 50, min_aircraft=2, max_aircraft=2)
    targets = [Target("a", 2), Target("b", 3), Target("c", 4), Target("em", 40, emergency=True)]
    f = rot.next_frame(targets)
    assert f.radius_nm == 50
    assert f.full[0] == "em"
    assert len(f.full) == 2


def test_aircraft_beyond_max_radius_ignored():
    rot = ZoomRotator.from_settings(10, 20, min_aircraft=1, max_aircraft=6)
    f = rot.next_frame([Target("x", 30), Target("y", 5)])
    assert f.full == ["y"]


def test_split_commercial_alternates_groups():
    airline = [Target(f"a{i}", 5 + i, commercial=True) for i in range(4)]
    other = [Target(f"g{i}", 5.5 + i, commercial=False) for i in range(3)]
    z = ZoomRotator([10, 20], min_aircraft=1, max_aircraft=20, split_commercial=True)
    first = z.next_frame(airline + other)
    second = z.next_frame(airline + other)
    assert set(first.full) == {"a0", "a1", "a2", "a3"}  # 5–8 NM, inside 10 NM
    assert set(second.full) == {"g0", "g1", "g2"}
    assert set(first.reduced) == set(second.full)


def test_split_commercial_skips_an_empty_group():
    airline = [Target(f"a{i}", 3, commercial=True) for i in range(2)]
    z = ZoomRotator([10], min_aircraft=1, max_aircraft=20, split_commercial=True)
    assert set(z.next_frame(airline).full) == {"a0", "a1"}
    assert set(z.next_frame(airline).full) == {"a0", "a1"}  # no "other" traffic: airlines again
