"""Final SVG placement of nearby point labels with competing anchors."""
from itertools import combinations
from xml.etree import ElementTree as ET

import pytest

from geometry_diagrams.ir import ir, to_svg
from geometry_diagrams.ir.to_sympy import compile_defs


def _diagram(spacing, directions, *, coords=False, axes=False, line=False, y=0):
    ids = list("ABC"[:len(directions)])
    # The 10-unit plot spans 460 SVG pixels.
    points = [ir.PointFixed(id=p, x=1 + i * spacing / 46, y=y) for i, p in enumerate(ids)]
    return ir.DiagramIR(
        canvas=ir.Canvas(xmin=-5, xmax=5, ymin=-5, ymax=5, axes=axes,
                         show_ticks=axes, show_tick_labels=axes, tick_step=1),
        define=[*points, ir.Segment(id="edge", a=ids[0], b=ids[-1])],
        render=[
            *([ir.Draw(obj="edge")] if line else []),
            ir.DrawPoints(points=ids),
            *(ir.LabelPoint(p=p, pos=pos, show_coords=coords) for p, pos in zip(ids, directions)),
        ],
    )


def _check(d):
    sym = compile_defs(d)
    output = to_svg.ir_to_svg(d, sym)
    assert to_svg.ir_to_svg(d, sym) == output
    root = ET.fromstring(output)
    dots = {el.get("data-ir-id"): (float(el.get("cx")), float(el.get("cy")))
            for el in root.findall(".//{*}circle[@data-type='point']")}
    labels = root.findall(".//{*}text[@data-role='label-point']")
    assert [label.get("data-for") for label in labels] == list(dots)
    boxes = {}
    for label in labels:
        owner = label.get("data-for")
        assert "".join(label.itertext()).startswith(owner)
        left, top, right, bottom = map(float, label.get("data-bbox").split(","))
        # A plain 14px NunitoSans line measures 19px in Chromium.
        box = boxes[owner] = (left, top - 2.5, right, bottom + 2.5)
        gap = to_svg._bbox_gap_to_point(box, *dots[owner])
        assert 2.49 <= gap <= 20.01
        for p, dot in dots.items():
            if owner != p:
                assert to_svg._bbox_gap_to_point(box, *dot) >= gap - .01
        for line in root.findall(".//{*}line"):
            ends = tuple(float(line.get(k)) for k in ("x1", "y1", "x2", "y2"))
            assert not to_svg._box_hits_segment(box, ends, shrink=0)
    for a, b in combinations(boxes.values(), 2):
        assert not to_svg._bboxes_overlap(a, b)
    return boxes


@pytest.mark.parametrize("spacing", [8, 23, 24, 25, 40])
def test_facing_anchors_keep_both_distinct_points(spacing):
    _check(_diagram(spacing, ["right", "left"]))


def test_two_wide_coordinates_exchange_slots_above_axis_ticks():
    _check(_diagram(23, ["above right", "above left"], axes=True, coords=True, line=True))


def test_middle_coordinate_can_span_neighbours_if_centred_on_its_owner():
    boxes = _check(_diagram(9, ["left", "above left", "below right"], coords=True, line=True))
    left, _, right, _ = boxes["B"]
    assert (left + right) / 2 == pytest.approx(305, abs=.01)


def test_three_names_do_not_swap_across_a_short_segment():
    _check(_diagram(9, ["above", "left", "left"], line=True))


@pytest.mark.parametrize("pos,dx,dy", [
    ("right", 1, 0), ("left", -1, 0), ("above", 0, 1), ("below", 0, -1),
])
@pytest.mark.parametrize("spacing", [8, 12, 16, 20, 24, 28, 36, 60])
def test_unlabeled_dot_cannot_steal_a_point_name(pos, dx, dy, spacing):
    """Sweep past the inner edge, through the text, and beyond the outer edge."""
    d = ir.DiagramIR(
        canvas=ir.Canvas(xmin=-5, xmax=5, ymin=-5, ymax=5, axes=False),
        define=[ir.PointFixed(id="A", x=0, y=0),
                ir.PointFixed(id="B", x=dx * spacing / 46, y=dy * spacing / 46)],
        render=[ir.DrawPoints(points=["A", "B"]), ir.LabelPoint(p="A", pos=pos)],
    )
    sym = compile_defs(d)

    def render():
        root = ET.fromstring(to_svg.ir_to_svg(d, sym))
        label, = root.findall(".//*[@data-role='label-point']")
        assert label.get("data-for") == "A"
        return tuple(map(float, label.get("data-bbox").split(",")))

    box = render()
    left, top, right, bottom = box
    visible = (left, top - 2.5, right, bottom + 2.5)
    gap = to_svg._bbox_gap_to_point(visible, 250, 250)
    other = to_svg._bbox_gap_to_point(visible, 250 + dx * spacing, 250 - dy * spacing)
    assert 2.49 <= gap <= 20.01
    # A technically closer dot can still be ambiguous. In this open
    # layout every orientation has room for at least a 6 px advantage.
    assert other >= gap + 5.99
    if spacing in (28, 36) and dx:
        assert (left + right) / 2 == pytest.approx(250, abs=.01)
    if spacing == 28 and dy:
        assert (top + bottom) / 2 == pytest.approx(250, abs=.01)
    # An undrawn construction point has no ink. The far controls must
    # retain the requested position with or without that dot.
    d.render[0].points = ["A"]
    alone = render()
    if spacing == 60:
        assert box == alone
    d.render[0].points = ["B", "A"]
    assert render() == box


def test_keep_clear_position_when_the_dots_are_less_than_six_pixels_apart():
    # No box can have a distance advantage larger than the dot spacing.
    # A already sits outside the pair, so leave the requested side alone.
    d = _diagram(5.5, ["left", "right"])
    d.render.pop()  # B is drawn without a name.
    sym = compile_defs(d)

    def placement():
        root = ET.fromstring(to_svg.ir_to_svg(d, sym))
        return root.find(".//*[@data-for='A']").get("data-bbox")

    both = placement()
    d.render[0].points = ["A"]
    assert placement() == both
