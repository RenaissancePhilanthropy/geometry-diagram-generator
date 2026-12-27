"""Regression cases from the fixed-scale label placement study."""

import math
from xml.etree import ElementTree as ET

import pytest

from geometry_diagrams.ir import ir, to_svg
from geometry_diagrams.ir.to_sympy import compile_defs


def _figure(points, edges, labels, dots=False):
    # Specify geometry in screen pixels around the center of a fixed plot.
    return ir.DiagramIR(
        canvas=ir.Canvas(xmin=-5, xmax=5, ymin=-5, ymax=5, axes=False),
        define=[
            *(ir.PointFixed(id=k, x=x / 46, y=y / 46) for k, (x, y) in points.items()),
            *(ir.Segment(id=k, a=a, b=b) for k, (a, b) in edges.items()),
        ],
        render=[
            *(ir.Draw(obj=k) for k in edges),
            *([ir.DrawPoints(points=list(points))] if dots else []),
            *labels,
        ],
    )


def _render(d):
    return ET.fromstring(to_svg.ir_to_svg(d, compile_defs(d)))


def _box(el):
    return tuple(map(float, el.get("data-bbox").split(",")))


def _line(el):
    return tuple(float(el.get(k)) for k in ("x1", "y1", "x2", "y2"))


def _angle(orientation, length, degrees, mark=True):
    def tip(offset):
        rad = math.radians(orientation + offset)
        return length * math.cos(rad), length * math.sin(rad)

    angle = ir.AnglePoints(a="A", o="O", b="B")
    return _figure(
        dict(A=tip(-degrees / 2), O=(0, 0), B=tip(degrees / 2)),
        dict(oa=("O", "A"), ob=("O", "B")),
        [*([ir.MarkAngles(angles=[angle])] if mark else []), ir.LabelAngle(angle=angle, text=f"{degrees}°")],
    )


@pytest.mark.parametrize("orientation", [0, 45, 90])
@pytest.mark.parametrize("length", [70, 180])
def test_thin_angle_clears_both_arms_and_guides_back_to_its_vertex(orientation, length):
    for degrees in (5, 8, 10, 12, 15, 18, 20, 25, 30, 35, 40, 45, 60, 80):
        root = _render(_angle(orientation, length, degrees))
        label = root.find(".//*[@data-role='label-angle']")
        assert label.get("data-for") == "A,O,B"
        assert label.get("data-label-text") == f"{degrees}°"
        box = _box(label)
        x, y = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
        assert math.degrees(math.atan2(250 - y, x - 250)) == pytest.approx(orientation, abs=0.1)
        for arm in root.findall(".//*[@data-type='segment']"):
            # Match the report's half-pixel tolerance at the box boundary.
            assert not to_svg._box_hits_segment(box, _line(arm)), degrees
        leader = root.find(".//*[@data-role='angle-leader']")
        if degrees == 5:
            assert leader.get("data-for") == "A,O,B"
            x1, y1, x2, y2 = _line(leader)
            assert 20 < math.hypot(x1 - 250, y1 - 250) < math.hypot(x2 - 250, y2 - 250)
            assert not to_svg._box_hits_segment(box, _line(leader), shrink=-1)
        if degrees >= 60:
            assert leader is None


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("direction", ["above", "auto"])
@pytest.mark.parametrize("fraction", [None, 0.25])
def test_parallel_dimension_belongs_to_the_nearer_edge(reverse, direction, fraction):
    for gap in (10, 23, 24, 25, 28, 29, 30, 45):
        d = _figure(
            dict(A=(-110, 0), B=(110, 0), C=(-110, gap), D=(110, gap)),
            dict(base=("B", "A") if reverse else ("A", "B"), other=("C", "D")),
            [ir.LabelSegment(seg="base", text="8 cm", direction=direction, pos=fraction)],
        )
        root = _render(d)
        label = root.find(".//*[@data-role='label-segment']")
        assert label.get("data-for") == "base"
        left, top, right, bottom = _box(label)
        x, y = (left + right) / 2, (top + bottom) / 2
        assert abs(y - (250 - gap)) >= abs(y - 250) + 5.99
        if fraction is not None:
            assert x == pytest.approx(250 + (55 if reverse else -55), abs=0.01)
        if direction == "above" and gap >= 30:
            assert y < 250


@pytest.mark.parametrize("name", ["A", "A_prime", "A_double_prime"])
@pytest.mark.parametrize("coords", [False, True])
def test_editing_a_nearby_dot_does_not_flip_a_point_name(name, coords):
    previous = None
    for spacing in range(8, 101):
        d = _figure(
            {name: (0, 0), "B": (spacing, 0)},
            {},
            [ir.LabelPoint(p=name, pos="right", show_coords=coords)],
            dots=True,
        )
        label = _render(d).find(".//*[@data-role='label-point']")
        assert label.get("data-for") == name
        box = _box(label)
        center = ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)
        if previous:
            assert math.dist(center, previous) <= 2.02, spacing
        previous = center
        own = to_svg._bbox_gap_to_point(box, 250, 250)
        assert 3.99 <= own <= 20
        assert to_svg._bbox_gap_to_point(box, 250 + spacing, 250) >= own + 5.98
    assert box[0] == pytest.approx(262)


@pytest.mark.parametrize("spacing", [1.5, 3, 5.5])
@pytest.mark.parametrize("vertical", [False, True])
def test_close_point_leaders_leave_each_dot_on_the_exposed_side(spacing, vertical):
    delta = (0, spacing) if vertical else (spacing, 0)
    d = _figure(dict(A=(0, 0), B=delta), {}, [ir.LabelPoint(p="A"), ir.LabelPoint(p="B")], dots=True)
    root = _render(d)
    leaders = root.findall(".//*[@data-role='point-leader']")
    assert sorted(e.get("data-for") for e in leaders) == ["A", "B"]
    dots = {
        e.get("data-ir-id"): (float(e.get("cx")), float(e.get("cy")))
        for e in root.findall(".//*[@data-type='point']")
    }
    labels = root.findall(".//*[@data-role='label-point']")
    for leader in leaders:
        ax, ay, bx, by = _line(leader)
        pid = leader.get("data-for")
        own = dots[pid]
        other = dots["B" if pid == "A" else "A"]
        assert math.dist((ax, ay), own) < math.dist((ax, ay), other)
        assert math.dist((bx, by), own) > math.dist((ax, ay), own)
        for label in labels:
            assert not to_svg._box_hits_segment(_box(label), _line(leader), shrink=-1)
    assert ET.tostring(_render(d)) == ET.tostring(root)


def test_nearly_equal_computed_coordinates_do_not_get_spurious_leaders():
    d = _figure(
        dict(A=(0, 0), B=(1e-9, 0)),
        {},
        [ir.LabelPoint(p="A", pos="left"), ir.LabelPoint(p="B", pos="right")],
        dots=True,
    )
    assert _render(d).find(".//*[@data-role='point-leader']") is None


def test_angle_guide_does_not_cross_a_transverse_stroke():
    d = _angle(0, 70, 5)
    d.define.extend(
        [
            ir.PointFixed(id="C", x=1, y=1),
            ir.PointFixed(id="D", x=1, y=-1),
            ir.Segment(id="crossbar", a="C", b="D"),
        ]
    )
    d.render.append(ir.Draw(obj="crossbar"))
    root = _render(d)
    assert root.find(".//*[@data-role='angle-leader']") is None
    assert root.find(".//*[@data-role='label-angle']").get("data-label-text") == "5°"


def test_parallel_edge_does_not_override_a_blocked_alternative():
    d = _figure(
        dict(A=(-110, 0), B=(110, 0), C=(-110, 24), D=(110, 24), E=(-110, -12), F=(110, -12)),
        dict(base=("A", "B"), upper=("C", "D"), lower=("E", "F")),
        [ir.LabelSegment(seg="base", text="8 cm", direction="above", pos=0.5)],
    )
    root = _render(d)
    box = _box(root.find(".//*[@data-role='label-segment']"))
    assert box[3] < 250
    assert all(not to_svg._box_hits_segment(box, _line(line)) for line in root.findall(".//{*}line"))
