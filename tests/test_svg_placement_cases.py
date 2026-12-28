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


def _gap(box, x, y):
    left, top, right, bottom = box
    return math.hypot(max(left - x, 0, x - right), max(top - y, 0, y - bottom))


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
            assert leader is not None
            assert leader.get("stroke-dasharray") not in (None, "", "none")
            assert leader.get("data-for") == "A,O,B"
            x1, y1, x2, y2 = _line(leader)
            assert 1 <= _gap(box, x2, y2) <= 8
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


def test_angle_leader_avoids_an_isolated_dot_on_the_bisector():
    d = _angle(0, 70, 5)
    d.define.append(ir.PointFixed(id="P", x=1, y=0))
    d.render.append(ir.DrawPoints(points=["P"]))
    root = _render(d)
    assert root.find(".//*[@data-role='label-angle']").get("data-label-text") == "5°"
    # The only possible route straight down the bisector passes through P.
    assert root.find(".//*[@data-role='angle-leader']") is None


def test_point_leader_does_not_cut_through_a_nearby_stroke():
    d = _figure(
        dict(A=(0, 0), B=(3, 0), C=(-8, -36), D=(-8, 36)),
        dict(wall=("C", "D")),
        [ir.LabelPoint(p="A", pos="left")],
        dots=True,
    )
    root = _render(d)
    wall_x, top, _, bottom = _line(root.find(".//*[@data-ir-id='wall']"))
    assert root.find(".//*[@data-role='label-point']").get("data-for") == "A"
    # Omitting the leader or routing around the wall are both safe.
    for leader in root.findall(".//*[@data-role='point-leader']"):
        x1, y1, x2, y2 = _line(leader)
        if min(x1, x2) <= wall_x <= max(x1, x2):
            assert x1 != x2
            y = y1 + (y2 - y1) * (wall_x - x1) / (x2 - x1)
            assert not min(top, bottom) <= y <= max(top, bottom)


def test_vertical_parallel_edges_keep_the_owner_closer():
    d = _figure(
        dict(A=(0, -110), B=(0, 110), C=(24, -110), D=(24, 110)),
        dict(base=("A", "B"), other=("C", "D")),
        [ir.LabelSegment(seg="base", text="x", direction="right")],
    )
    root = _render(d)
    left, _, right, _ = _box(root.find(".//*[@data-role='label-segment']"))
    x = (left + right) / 2
    assert abs(x - 274) >= abs(x - 250) + 5.99


def test_parallel_dimension_cannot_move_onto_a_dot_on_the_other_side():
    d = _figure(
        dict(A=(-110, 0), B=(110, 0), C=(-110, 24), D=(110, 24), E=(0, -12)),
        dict(base=("A", "B"), other=("C", "D")),
        [ir.LabelSegment(seg="base", text="8 cm", direction="above")],
        dots=True,
    )
    root = _render(d)
    dot = root.find(".//*[@data-ir-id='E']")
    x, y, radius = (float(dot.get(k)) for k in ("cx", "cy", "r"))
    assert _gap(_box(root.find(".//*[@data-role='label-segment']")), x, y) >= radius


@pytest.mark.parametrize(
    "name,coords,pos,dx,dy",
    [(name, coords, "right", 1, 0) for name in ("A", "A_prime", "A_double_prime") for coords in (False, True)]
    + [
        ("A_double_prime", True, "left", -1, 0),
        ("A_double_prime", True, "above", 0, 1),
        ("A_double_prime", True, "below", 0, -1),
    ],
)
def test_editing_a_nearby_dot_does_not_flip_a_point_name(name, coords, pos, dx, dy):
    previous = None
    for spacing in range(8, 101):
        d = _figure(
            {name: (0, 0), "B": (spacing * dx, spacing * dy)},
            {},
            [ir.LabelPoint(p=name, pos=pos, show_coords=coords)],
            dots=True,
        )
        label = _render(d).find(".//*[@data-role='label-point']")
        assert label.get("data-for") == name
        box = _box(label)
        center = ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)
        if previous:
            assert math.dist(center, previous) <= 2.02, spacing
        previous = center
        own = _gap(box, 250, 250)
        assert 3.99 <= own <= 20
        assert _gap(box, 250 + spacing * dx, 250 - spacing * dy) >= own + 5.98
    # Once the neighbor clears, return to the requested side.
    if dx:
        assert box[0 if dx > 0 else 2] == pytest.approx(250 + 12 * dx)
    else:
        assert center[1] == pytest.approx(250 - 12 * dy)


def test_impossible_leader_is_rejected_before_sampling(monkeypatch):
    def unexpected_probe(*args):
        pytest.fail("A guide beyond the search radius should never be sampled")

    monkeypatch.setattr(to_svg, "_hard_conflicts", unexpected_probe)
    label = to_svg._LabelPlacement(250, 116, "12°", "black", "middle")
    empty = to_svg._LabelObstacles([], [], [], [], [])
    # A signed, nearly zero direction divisor once produced this scale in a mutation.
    assert not to_svg._leader_clear((250, 225, 239, -6.8e16), label, empty)
