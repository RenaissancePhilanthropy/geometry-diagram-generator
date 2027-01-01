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


@pytest.mark.parametrize("segments,ellipses", [
    ([(100, 0, 100, 200)], []),
    ([], [(60, 100, 36, 24)]),
    ([], [(60, 100, 45, 20, .8)]),
])
def test_isolated_note_returns_to_original_region(segments, ellipses):
    note = to_svg._make_label_placement(
        x=150, y=100, text="face", color="black", anchor="middle", attrs={})
    note.free_origin = (60, 100)
    obs = to_svg._LabelObstacles(segments, [], ellipses, [], [note])
    assert not to_svg._hard_conflicts(note, note.x, note.y, obs)
    assert to_svg._place_free_text(obs, iter(()), retry=False) == (0, 0)
    assert (note.x, note.y) == note.free_origin


def test_undrawn_concave_owner_keeps_note_inside_an_arm():
    xy = dict(A=(0, 0), B=(6, 0), C=(6, 2), D=(2, 2), E=(2, 6), F=(0, 6))
    d = ir.DiagramIR(
        canvas=ir.Canvas(xmin=-1, xmax=7, ymin=-1, ymax=7),
        define=[*points(xy), ir.Polygon(id="face", points=list(xy))],
        render=[ir.DrawPoints(points=list(xy)), ir.LabelFreeText(text="face", centroid_of="face")])
    root, dots, [(_, (l, t, r, b))] = render(d)
    assert root.find(".//*[@data-centroid-of='face']") is not None
    assert dots["A"][0] < l < r < dots["B"][0]
    assert dots["F"][1] < t < b < dots["A"][1]
    assert r < dots["D"][0] or t > dots["D"][1]


def test_reflex_sector_annotation_avoids_excluded_quadrant():
    d = ir.DiagramIR(
        canvas=ir.Canvas(xmin=-5, xmax=5, ymin=-5, ymax=5),
        define=[*points(dict(O=(0, 0), A=(4, 0), B=(0, 4))),
                ir.SectorCenterStartEnd(id="pie", center="O", start="A", end="B", reflex=True)],
        render=[ir.Draw(obj="pie"), ir.DrawPoints(points=["O"]),
                ir.LabelFreeText(text="pie", centroid_of="pie")])
    _, dots, [(_, (_, top, right, _))] = render(d)
    assert right < dots["O"][0] and top > dots["O"][1]


def test_partial_ellipse_does_not_enclose_a_region(monkeypatch):
    d = ir.DiagramIR(
        canvas=ir.Canvas(xmin=-5, xmax=5, ymin=-5, ymax=5),
        define=[*points(dict(O=(0, 0), A=(4, 0), B=(0, 2))),
                ir.EllipticalArcCenterStartEnd(id="arc", center="O", start="A", end="B",
                                               hradius=4, vradius=2),
                ir.EllipseCenterAxes(id="oval", center="O", hradius=1, vradius=2)],
        render=[ir.Draw(obj="arc"), ir.Draw(obj="oval"), ir.LabelFreeText(text="Q", at=[0, 0])])
    place = to_svg._place_free_text

    def check(obs, polygons, *, retry):
        assert len(obs.ellipses) == 1 and obs.segments
        assert obs.ellipses[0][2] < obs.ellipses[0][3]
        return place(obs, polygons, retry=retry)

    monkeypatch.setattr(to_svg, "_place_free_text", check)
    render(d)


def test_ellipse_corner_clearance_and_boundary_anchor():
    obs = to_svg._LabelObstacles([], [], [(100, 100, 50, 20)], [], [])
    assert to_svg._overflows_ellipse((55, 90, 145, 110), obs)
    assert not to_svg._overflows_ellipse((60, 90, 140, 110), obs)
    assert not to_svg._crosses_boundary((150, 100), 100, 100, obs)
    assert not to_svg._crosses_boundary((150, 100), 200, 100, obs)


@pytest.mark.parametrize("shape", [
    ir.CircleCenterRadius(id="region", center="O", radius=1),
    ir.EllipseCenterAxes(id="region", center="O", hradius=2, vradius=1, rotation_deg=70),
])
def test_long_note_for_small_undrawn_owner_gets_a_guide(shape):
    d = ir.DiagramIR(
        canvas=ir.Canvas(xmin=-10, xmax=10, ymin=-10, ymax=10),
        define=[*points(dict(O=(0, 0))), shape],
        render=[ir.LabelFreeText(text="This is the highlighted region", centroid_of="region")])
    root, _, _ = render(d)
    note = root.find(".//*[@data-centroid-of='region']")
    assert note.get("data-guide") is not None
    assert root.find(".//*[@data-role='note-leader']").get("data-guide") == note.get("data-guide")
    assert float(root.get("width")) <= 730
