"""Free-text labels should survive stroke clearance in crowded regions."""
import itertools
from xml.etree import ElementTree as ET

import pytest

from geometry_diagrams.ir import ir, to_svg
from geometry_diagrams.ir.to_sympy import compile_defs


def render(diagram):
    before = diagram.model_dump()
    sym = compile_defs(diagram)
    svg = to_svg.ir_to_svg(diagram, sym)
    assert diagram.model_dump() == before
    assert svg == to_svg.ir_to_svg(diagram, sym)
    root = ET.fromstring(svg)
    labels = root.findall(".//*[@data-bbox]")
    boxes = [tuple(map(float, el.get("data-bbox").split(","))) for el in labels]
    for a, b in itertools.combinations(boxes, 2):
        assert not to_svg._bboxes_overlap(a, b)
    notes = [(el.get("data-label-text"), box) for el, box in zip(labels, boxes)
             if el.get("data-role") == "label-free-text"]
    assert [t for t, _ in notes] == [op.text for op in diagram.render if op.kind == "label_free_text"]
    dots = {el.get("data-ir-id"): (float(el.get("cx")), float(el.get("cy")))
            for el in root.findall(".//*[@data-type='point']")}
    return root, dots, notes


def points(xy):
    return [ir.PointFixed(id=k, x=x, y=y) for k, (x, y) in xy.items()]


def inside(box, triangle):
    for x, y in itertools.product(box[::2], box[1::2]):
        turns = [(bx - ax) * (y - ay) - (by - ay) * (x - ax)
                 for (ax, ay), (bx, by) in zip(triangle, triangle[1:] + triangle[:1])]
        assert min(turns) > 0 or max(turns) < 0, (box, triangle)


def test_shared_radius_notes_keep_both_copies_clear_of_each_other_and_the_cone():
    d = ir.DiagramIR(
        canvas=ir.Canvas(xmin=-22, xmax=10, ymin=-7, ymax=10),
        define=[*points(dict(L=(-5, 0), R=(5, 0), T=(0, 7))),
                ir.Triangle(id="cone", a="L", b="R", c="T")],
        render=[ir.Draw(obj="cone"), ir.DrawPoints(points=list("LRT")),
                ir.LabelFreeText(text="Radius 5", at=[-2.7, .65]),
                ir.LabelFreeText(text="Cone height 7", at=[.35, 3.7]),
                ir.LabelFreeText(text="Radius 5", at=[2.4, .65])],
    )
    root, dots, notes = render(d)
    for _, box in notes:
        inside(box, list(dots.values()))
    assert notes[0][1][2] < dots["T"][0] < notes[2][1][0]
    assert notes[1][1][3] < min(notes[0][1][1], notes[2][1][1])
    assert float(root.get("width")) <= 1420


@pytest.mark.parametrize("numbered", [True, False])
@pytest.mark.parametrize("reverse", [True, False])
def test_distinct_triangle_names_in_a_narrow_fan(numbered, reverse):
    xy = dict(A=(0, 0), B=(1, 2), C=(3, 2), D=(4, 0), E=(3, -2), F=(1, -2))
    faces = ["ABC", "ACD", "ADE", "AEF"]
    notes = [ir.LabelFreeText(text="△" + (str(i) if numbered else face), at=at)
             for i, (face, at) in enumerate(zip(faces, [[1.15, 1.3], [2.15, .5], [2.15, -.5], [1.15, -1.3]]), 1)]
    d = ir.DiagramIR(
        canvas=ir.Canvas(xmin=-13, xmax=6, ymin=-4, ymax=4),
        define=[*points(xy), ir.Polygon(id="hex", points=list(xy)),
                *(ir.Segment(id="A"+v, a="A", b=v) for v in "CDE")],
        render=[*(ir.Draw(obj=k) for k in ["hex", "AC", "AD", "AE"]),
                ir.DrawPoints(points=list(xy)), *(ir.LabelPoint(p=v) for v in xy),
                *(reversed(notes) if reverse else notes)],
    )
    _, dots, placements = render(d)
    for text, box in placements:
        face = faces[int(text[1:])-1] if numbered else text[1:]
        inside(box, [dots[v] for v in face])


def test_clear_note_keeps_normal_canvas_and_authored_position():
    d = ir.DiagramIR(canvas=ir.Canvas(xmin=-5, xmax=5, ymin=-5, ymax=5),
                     define=points(dict(A=(0, 0))),
                     render=[ir.LabelFreeText(text="note", at=[1, 2])])
    root, _, notes = render(d)
    assert float(root.get("width")) == 500
    (text, (l, t, r, b)), = notes
    assert ((l + r) / 2, (t + b) / 2) == pytest.approx((296, 158))


def test_local_repair_stays_on_authored_side_and_leaves_clear_notes_alone():
    # Two names have been pushed to the same spot by a horizontal stroke.
    def note(text, origin, position):
        return to_svg._LabelPlacement(
            *position, text, "black", "middle", attrs={"data-role": "label-free-text"},
            free_origin=origin, width_est=32, height_est=14,
        )

    a = note("left", (96, 99), (100, 86))
    b = note("right", (104, 99), (100, 86))
    other = note("below", (100, 102), (100, 114))
    obs = to_svg._LabelObstacles(
        segments=[(0, 100, 200, 100)], circles=[], ellipses=[], boxes=[],
        labels=[a, b, other], canvas_size=(200, 200),
    )
    assert to_svg._place_free_text(obs, iter(()), retry=False) == (0, 0)
    assert (other.x, other.y) == (100, 114)
    for lp in (a, b):
        assert to_svg._label_bbox(lp)[3] < 100
        assert to_svg._hard_conflicts(lp, lp.x, lp.y, obs) == 0


def test_partial_set_of_triangle_names_does_not_override_explicit_position():
    # Only one triangle is named. Respect the authored anchor rather than
    # inferring which region the author wants to label.
    d = ir.DiagramIR(
        canvas=ir.Canvas(xmin=-5, xmax=5, ymin=-5, ymax=5),
        define=[*points(dict(A=(-4, -4), B=(4, -4), C=(4, 4), D=(-4, 4))),
                ir.Polygon(id="quad", points=list("ABCD")), ir.Segment(id="ac", a="A", b="C")],
        render=[ir.Draw(obj="quad"), ir.Draw(obj="ac"), ir.LabelFreeText(text="△1", at=[-2, 2])],
    )
    root, _, notes = render(d)
    assert float(root.get("width")) == 500
    left, top, right, bottom = notes[0][1]
    assert ((left + right) / 2, (top + bottom) / 2) == pytest.approx((158, 158))
