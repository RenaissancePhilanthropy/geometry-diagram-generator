"""Compare related SVG renders without prescribing a single golden layout."""

import math
from xml.etree import ElementTree as ET

import pytest

from geometry_diagrams.ir import ir
from tests.test_prism_base_label_mode import diagram as prism, render as render_prism
from tests.test_segment_note_clearance import _diagram as bars
from tests.test_svg_placement_cases import _angle, _box, _figure, _gap, _line, _render


def _placements(root):
    """Match by role, owner and text, independent of SVG paint order."""
    result = {}
    for element in root.iter():
        role = element.get("data-role", "")
        if element.get("data-bbox"):
            coords = _box(element)
        elif role.endswith("-leader"):
            coords = _line(element)
        else:
            continue
        key = role, element.get("data-for"), element.get("data-label-text")
        assert key not in result
        result[key] = coords
    return result


def _compare(before, after, *, dx=0, dy=0, sx=1, sy=1):
    # These fixed canvases have their center at (250, 250). Reflection
    # reverses box extrema but must preserve the direction of a leader.
    assert before and before.keys() == after.keys()
    for key, (x1, y1, x2, y2) in before.items():
        if not key[0].endswith("-leader"):
            if sx < 0:
                x1, x2 = x2, x1
            if sy < 0:
                y1, y2 = y2, y1
        expected = tuple(
            250 + sign * (v - 250) + delta
            for v, sign, delta in ((x1, sx, dx), (y1, sy, dy), (x2, sx, dx), (y2, sy, dy))
        )
        # Each data-bbox is rounded independently to hundredths of a pixel.
        assert after[key] == pytest.approx(expected, abs=0.011), key


@pytest.mark.parametrize("sx,sy", [(-1, 1), (1, -1), (-1, -1)])
@pytest.mark.parametrize("degrees", [5, 60])
def test_reflect_angle_and_guide(sx, sy, degrees):
    original = _placements(_render(_angle(35, 70, degrees)))
    assert len(original) == 1 + (degrees == 5)
    # _angle builds the arms in counterclockwise order in every quadrant.
    angle = 35 if sx == 1 else 145
    reflected = _placements(_render(_angle(sy * angle, 70, degrees)))
    _compare(original, reflected, sx=sx, sy=sy)


@pytest.mark.parametrize("rise", [0, 42, -84, 160])
@pytest.mark.parametrize("fraction", [0.2, 0.65])
def test_reversing_segment_with_complementary_fraction_preserves_label(rise, fraction):
    def place(ends, pos):
        d = _figure(
            dict(A=(-90, -rise / 2), B=(90, rise / 2)),
            dict(base=ends),
            [ir.LabelSegment(seg="base", text="8 cm", direction="above", pos=pos)],
        )
        return _placements(_render(d))

    forward = place(("A", "B"), fraction)
    assert ("label-segment", "base", "8 cm") in forward
    _compare(forward, place(("B", "A"), 1 - fraction))
    # A renderer silently pinning all fractions to the midpoint would also agree.
    assert forward != place(("A", "B"), 1 - fraction)


def test_reordering_definitions_preserves_crowded_edge_and_note():
    d = bars()
    original = _placements(_render(d))
    assert len(original) == 2
    # Reverse dependencies too, while keeping authored drawing order fixed.
    d.define.reverse()
    _compare(original, _placements(_render(d)))


@pytest.mark.parametrize("side", ["left", "right"])
@pytest.mark.parametrize("mode", ["leader", "caption"])
def test_translating_prism_moves_dimensions_and_base_together(side, mode):
    d = prism(side=side)
    d.canvas = ir.Canvas(xmin=-6, xmax=6, ymin=-1, ymax=11, axes=False)
    original = _placements(ET.fromstring(render_prism(d, mode)))
    assert len(original) == 4 + (mode == "leader")
    origin = d.define[0]
    origin.x, origin.y = 1, 0.25
    moved = _placements(ET.fromstring(render_prism(d, mode)))
    scale = 460 / 12
    _compare(original, moved, dx=scale, dy=-0.25 * scale)


@pytest.mark.parametrize("dx,dy", [(3, 0), (0, 3), (3, 2)])
def test_reflect_close_points_preserves_unambiguous_guides(dx, dy):
    # Equally valid compass slots can break symmetry. Compare ownership and
    # clearance across reflections instead of requiring identical slots.
    def associations(x, y):
        d = _figure(dict(A=(0, 0), B=(x, y)), {}, [ir.LabelPoint(p="A"), ir.LabelPoint(p="B")], dots=True)
        root = _render(d)
        dots = {
            dot.get("data-ir-id"): (float(dot.get("cx")), float(dot.get("cy")))
            for dot in root.findall(".//*[@data-type='point']")
        }
        placements = _placements(root)
        a, b = (placements["label-point", pid, pid] for pid in ("A", "B"))
        assert a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1]
        owners = {}
        for leader in root.findall(".//*[@data-role='point-leader']"):
            pid = leader.get("data-for")
            start_x, start_y, end_x, end_y = _line(leader)
            start = start_x, start_y
            end_gaps = {name: _gap(box, end_x, end_y) for name, box in (("A", a), ("B", b))}
            assert end_gaps[pid] < end_gaps["B" if pid == "A" else "A"]
            distances = {pid: math.dist(start, dot) for pid, dot in dots.items()}
            assert distances["A"] != distances["B"]
            owners[pid] = min(distances, key=distances.get)
        return owners

    original = associations(dx, dy)
    assert original == {"A": "A", "B": "B"}
    for x, y in {(-dx, dy), (dx, -dy), (-dx, -dy)}:
        assert associations(x, y) == original, (x, y)


@pytest.mark.parametrize("offset", [-0.01, 0, 0.01])
def test_nearly_vertical_guides_reflect_across_horizontal_axis(offset):
    up = _placements(_render(_angle(90 + offset, 180, 12)))
    down = _placements(_render(_angle(270 - offset, 180, 12)))
    assert ("angle-leader", "A,O,B", None) in up
    _compare(up, down, sy=-1)
