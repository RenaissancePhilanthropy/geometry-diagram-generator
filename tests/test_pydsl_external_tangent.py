"""A common external tangent has both centers on the same side."""
import pytest

from geometry_diagrams.pydsl import (
    assert_on, assert_same_side, assert_tangent, circle, external_tangent_points,
    line_through, point, point_on,
)
from geometry_diagrams.pydsl.builder import new_builder_context


@pytest.mark.parametrize("side,sign", [("left", 1), ("right", -1)])
@pytest.mark.parametrize("r1,r2", [(1, 3), (3, 1), (2, 2), (3, 4)])
def test_external_tangent_points(side, sign, r1, r2):
    with new_builder_context():
        p, q = point(-2, 1), point(1, 5)
        c1, c2 = circle(p, r1), circle(q, r2)
        a, b = external_tangent_points(c1, c2, side=side)
        assert sign * (3 * (a.y - p.y) - 4 * (a.x - p.x)) > 0
        line = line_through(a, b)
        assert_same_side(p, q, a, b)
        for contact, circ in [(a, c1), (b, c2)]:
            assert_on(contact, circ)
            assert_tangent(line, circ)


def test_external_tangent_uses_resolved_centers_with_correct_radius_difference_sign():
    with new_builder_context():
        c1 = circle(point(0, 0), 1)
        c2 = circle(point_on(circle(c1.center, 4), 0), 3)
        a, b = external_tangent_points(c1, c2)
        assert a.x == pytest.approx(-0.5)
        assert b.x == pytest.approx(2.5)
        assert b.y > a.y > 0


@pytest.mark.parametrize("x,r", [(0, 1), (1, 3), (2, 3)])
def test_no_two_distinct_external_contacts(x, r):
    with new_builder_context(), pytest.raises(ValueError, match="distinct"):
        external_tangent_points(circle(point(0, 0), 1), circle(point(x, 0), r))


def test_external_tangent_side_is_directional():
    with new_builder_context(), pytest.raises(ValueError, match="left"):
        external_tangent_points(circle(point(0, 0), 1), circle(point(3, 0), 1), side="above")
