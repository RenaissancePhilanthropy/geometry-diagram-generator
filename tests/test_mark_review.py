"""Offline checks distinguish declared claims from reused visual symbols."""
from evals.mark_review import mismatch, review


def item(kind, target, value, group="1", count=1, op=0):
    return dict(kind=kind, target=target, value=[value], group=group, symbol=(count, "black"), op=op)


def test_mark_geometry_and_tolerances():
    assert mismatch("right", [116.565], [90])
    assert not mismatch("right", [89], [90])
    assert mismatch("length", [4], [8])
    assert not mismatch("length", [100], [100.4])
    assert not mismatch("parallel", [179.8], [.2])
    assert mismatch("parallel", [0], [90])
    assert mismatch("arc", [2, 90], [2, 120])
    assert mismatch("arc", [2, 90], [3, 90])


def test_groups_and_matching_symbols_are_separate():
    for kind, group, second, scope in [
        ("angle", "1", "1", "claim"),
        ("angle", None, None, "appearance"),
        ("length", "equal_1", "equal_2", "appearance"),
        ("length", "proportional_1", "proportional_1", "proportional"),
        ("parallel", "parallel1", "parallel1", "appearance"),
    ]:
        a, b = item(kind, "a", 20, group), item(kind, "b", 40, second, op=1)
        assert list(review([a, b])) == [(scope, a, b, True)]
    assert not list(review([item("length", "a", 4), item("length", "b", 8, "2", 2)]))


def test_congruent_obtuse_angles_still_fail_both_right_angle_marks():
    items = [item(kind, target, 116.565) for kind in ("right", "angle") for target in ("a", "b")]
    assert [bad for _, _, _, bad in review(items)] == [True, True, False]
