"""A corner is a placement preference on an owned free-text label."""
from xml.etree import ElementTree as ET

import pytest

from geometry_diagrams.ir import ir, to_svg
from geometry_diagrams.ir.to_sympy import compile_defs
from geometry_diagrams.ir.to_tikz import ir_to_tikz
from geometry_diagrams.pydsl.api import circle, label_text, point, polygon
from geometry_diagrams.pydsl.builder import new_builder_context
from geometry_diagrams.pydsl.sandbox import run_script


def test_script_preserves_owner_and_center_compatibility():
    result = run_script("""
plane = polygon(point(0, 0), point(7, 0), point(8, 4), point(1, 4))
draw(plane)
label_text("P", shape=plane, placement="corner")
label_text("Q", shape=plane)
label_text("Q", centroid_of=plane)
""", timeout_seconds=10)
    assert result.error is None, result.error
    diagram = ir.DiagramIR.model_validate_json(result.diagram_ir.model_dump_json())
    draw, corner, center, old = diagram.render
    assert center == old
    assert corner.corner_of == center.centroid_of == draw.obj
    assert corner.centroid_of is None and corner.at is None


def test_shape_and_placement_validation():
    with new_builder_context():
        a = point(0, 0)
        region = polygon(a, point(4, 0), point(0, 4))
        for kw in [dict(shape=region, at=(0, 0)), dict(shape=region, centroid_of=region)]:
            with pytest.raises(ValueError, match="exactly one"):
                label_text("P", **kw)
        for kw in [dict(at=(1, 1)), dict(centroid_of=region), dict(shape=circle(a, 2))]:
            with pytest.raises(ValueError, match="Triangle or Polygon"):
                label_text("P", placement="corner", **kw)
        with pytest.raises(ValueError, match="placement"):
            label_text("P", shape=region, placement="corener")
    with pytest.raises(ValueError, match="exactly one"):
        ir.LabelFreeText(text="P", corner_of="p", centroid_of="p")


def plane(vertices="ABCD", obstacles=(), text="P"):
    xy = dict(A=(1, 1), B=(9, 1), C=(9, 6), D=(1, 6),
              X=(1.32, 5.63), Y=(8.68, 5.63), Z=(1.32, 1.37), W=(8.68, 1.37))
    return ir.DiagramIR(
        canvas=ir.Canvas(xmin=0, xmax=10, ymin=0, ymax=7),
        define=[*(ir.PointFixed(id=k, x=x, y=y) for k, (x, y) in xy.items()),
                ir.Polygon(id="plane", points=list(vertices))],
        render=[ir.Draw(obj="plane"), ir.LabelFreeText(text=text, corner_of="plane"),
                ir.DrawPoints(points=[*vertices, *obstacles])])


def render(d):
    before = d.model_dump()
    svg = to_svg.ir_to_svg(d, compile_defs(d))
    assert before == d.model_dump()
    root = ET.fromstring(svg)
    label = root.find(".//*[@data-shape='plane']")
    assert label.get("data-placement") == "corner"
    assert label.get("data-centroid-of") is None
    box = tuple(map(float, label.get("data-bbox").split(",")))
    points = {o.get("data-ir-id"): (float(o.get("cx")), float(o.get("cy")))
              for o in root.findall(".//*[@data-type='point']")}
    return box, points


@pytest.mark.parametrize("order", ["ABCD", "DCBA", "BCDA"])
def test_blocked_corner_uses_next_clear_corner_in_either_winding(order):
    box, pts = render(plane(order, "X"))
    l, t, r, b = box
    x, y = pts["C"]
    assert x - 35 < l < r < x
    assert y < t < b < y + 35


def test_all_corners_blocked_keeps_center():
    (l, t, r, b), pts = render(plane(obstacles="XYZW"))
    assert (l + r, t + b) == pytest.approx(tuple(a + b for a, b in zip(pts["A"], pts["C"])), abs=.02)


def test_tikz_uses_an_inset_node():
    d = plane()
    assert r"\node at (1.31,5.62) {P};" in ir_to_tikz(d, compile_defs(d))


def test_triangle_corner_clears_sloping_edge():
    (l, t, r, b), pts = render(plane("ABD"))
    assert pts["D"][0] < l and pts["D"][1] < t
    assert t - pts["D"][1] > (r - pts["D"][0]) * 5 / 8
    assert b < pts["D"][1] + 60


def test_corner_hint_does_not_move_center_label():
    d = plane()
    d.render.append(ir.LabelFreeText(text="Center", centroid_of="plane"))
    svg = ET.fromstring(to_svg.ir_to_svg(d, compile_defs(d)))
    label = svg.find(".//*[@data-centroid-of='plane']")
    l, _, r, _ = map(float, label.get("data-bbox").split(","))
    assert (l + r) / 2 == pytest.approx(250)
    assert svg.find(".//*[@data-shape='plane']") is not None
