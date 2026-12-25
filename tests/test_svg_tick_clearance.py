"""Axis numbers are ordinary SVG text, outside the data-bbox label pipeline."""
import xml.etree.ElementTree as ET

import pytest

from geometry_diagrams.ir import ir, to_svg as svg
from geometry_diagrams.ir.to_sympy import compile_defs


@pytest.mark.parametrize("anchor,x", [("middle", 110), ("end", 140), ("middle", 90), ("start", 60)])
def test_tick_clearance_uses_label_bounds(anchor, x):
    label = svg._LabelPlacement(x=x, y=100, anchor=anchor, text="test", color="black",
                                width_est=60, height_est=14)
    tick = (95, 94, 105, 106)
    assert svg._bboxes_overlap(svg._label_bbox(label), tick)
    svg._nudge_labels_from_fixed_boxes([label], [tick])
    once = svg._label_bbox(label)
    assert not svg._bboxes_overlap(once, tick)
    assert label.anchor == anchor
    svg._nudge_labels_from_fixed_boxes([label], [tick])
    assert svg._label_bbox(label) == pytest.approx(once)


def _diagram(x, y, pos, coords, step=5):
    return ir.DiagramIR(
        canvas=ir.Canvas(xmin=-20, xmax=20, ymin=-20, ymax=20, axes=True,
                         show_ticks=True, show_tick_labels=True, tick_step=step),
        define=[ir.PointFixed(id="A", x=x, y=y)],
        render=[ir.DrawPoints(points=["A"]), ir.LabelPoint(p="A", text="A′", pos=pos, show_coords=coords)],
    )


def _render(d, warnings=None):
    return svg.ir_to_svg(d, compile_defs(d), warnings=warnings)


def _tick_boxes(root):
    # Read actual emitted positions. Approximate the NunitoSans line boxes
    # measured in Chromium (15px high at 11px, hanging or central baseline).
    for t in root.findall(".//{*}text[@font-size='11']"):
        x, y = float(t.get("x")), float(t.get("y"))
        width = len(t.text) * 11 * 0.65
        if t.get("dominant-baseline") == "hanging":
            yield x - width / 2, y - 2.2, x + width / 2, y + 12.8
        else:
            yield x - width, y - 7.5, x, y + 7.5


@pytest.mark.parametrize("args", [
    (-12, -1, "left", False), (-4, -10, "right", False),  # negative multi-digit x and y ticks
    (-9, -1, "right", True), (-1, -1, "left", True),  # wide label, reattachment near origin
    (4, 0, "right", True), (-3, -2, "below", True, 2), (-1, -1, "left", True, 2),  # neighbouring ticks
])
def test_final_point_label_clears_ticks(args):
    d = _diagram(*args)
    output = _render(d)
    assert output == _render(d)
    root = ET.fromstring(output)
    label = root.find(".//{*}text[@data-for='A']")
    assert "".join(label.itertext()) == label.get("data-label-text")
    left, top, right, bottom = map(float, label.get("data-bbox").split(","))
    anchor = {"start": left, "middle": (left + right) / 2, "end": right}
    assert float(label.get("x")) == pytest.approx(anchor[label.get("text-anchor")], abs=.01)
    assert float(label.get("y")) == pytest.approx((top + bottom) / 2, abs=.01)
    ticks = list(_tick_boxes(root))
    assert ticks
    # Plain 14px NunitoSans line boxes measure 19px high.
    assert not any(svg._bboxes_overlap((left, top - 2.5, right, bottom + 2.5), t) for t in ticks)
    point = root.find(".//{*}circle[@data-ir-id='A']")
    x, y = float(point.get("cx")), float(point.get("cy"))
    assert 4 <= svg._bbox_gap_to_point((left, top, right, bottom), x, y) <= 20
    for axis in root.findall(".//{*}line[@marker-end]"):
        x1, y1, x2, y2 = (float(axis.get(k)) for k in ("x1", "y1", "x2", "y2"))
        assert not (x1 == x2 and left < x1 < right or y1 == y2 and top < y1 < bottom)


def test_edit_and_hidden_ticks_preserve_geometry():
    d = _diagram(-12, -1, "left", False)
    d.define.append(ir.PointFixed(id="B", x=-10, y=-2))
    d.render[0].points.append("B")
    d.render.append(ir.LabelPoint(p="B", text="B′", pos="below"))
    before = ET.fromstring(_render(d))
    edited = ir.DiagramIR.model_validate_json(d.model_dump_json())
    edited.render[1].show_coords = True
    after = ET.fromstring(_render(edited))
    for tag in ("line", "circle", "text[@font-size='11']"):
        assert [e.attrib for e in before.findall(".//{*}" + tag)] == [
            e.attrib for e in after.findall(".//{*}" + tag)]
    labels = after.findall(".//{*}text[@data-for]")
    assert [e.get("data-for") for e in labels] == ["A", "B"]
    boxes = [tuple(map(float, e.get("data-bbox").split(","))) for e in labels]
    assert not svg._bboxes_overlap(*boxes)
    points = [(float(e.get("cx")), float(e.get("cy"))) for e in after.findall(".//{*}circle")]
    for i, box in enumerate(boxes):
        assert not any(svg._bboxes_overlap(box, tick) for tick in _tick_boxes(after))
        assert svg._bbox_gap_to_point(box, *points[i]) < svg._bbox_gap_to_point(box, *points[1-i])
    edited.canvas.show_tick_labels = False
    assert not list(_tick_boxes(ET.fromstring(_render(edited))))


def test_unobstructed_point_is_unchanged():
    d = _diagram(-12, 9, "left", False)
    visible = ET.fromstring(_render(d))
    d.canvas.show_tick_labels = False
    hidden = ET.fromstring(_render(d))

    # Hiding tick numbers also changes the canvas margin.
    for root in (visible, hidden):
        point = root.find(".//{*}circle[@data-ir-id='A']")
        label = root.find(".//{*}text[@data-for]")
        assert label.get("text-anchor") == "end"
        assert float(point.get("cx")) - float(label.get("x")) == pytest.approx(12)
        assert label.get("y") == point.get("cy")


def test_blocked_point_keeps_its_label_and_warns(monkeypatch):
    # Force a fixed obstacle covering every slot, even after the nudge passes.
    def block_slots(labels, boxes):
        boxes[:] = [(0, 0, 500, 500)]

    monkeypatch.setattr(svg, "_nudge_labels_from_fixed_boxes", block_slots)
    warnings = []
    root = ET.fromstring(_render(_diagram(-12, -1, "left", False), warnings))
    assert root.find(".//{*}text[@data-for='A']").get("data-label-text") == "A′"
    assert any("'A' overlaps an axis tick label" in w for w in warnings)
