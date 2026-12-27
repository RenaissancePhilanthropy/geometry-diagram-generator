"""Segment reattachment must preserve clearance from nearby notes."""
from xml.etree import ElementTree as ET

import pytest

from geometry_diagrams.ir import to_svg as svg
from geometry_diagrams.ir.to_sympy import compile_defs
from geometry_diagrams.ir.to_svg import ir_to_svg
from geometry_diagrams.recipe.dsl import RecipeDSL
from geometry_diagrams.recipe.lower import lower_to_ir


def _diagram(reverse=False, note=(0.45, -0.3)):
    ops = [dict(op="canvas", id="canvas", x_range=[-5, 5], y_range=[-5, 5],
                grid=False, axes=False, show_ticks=False, show_tick_labels=False)]
    for i in range(7):
        for prefix, y in [("P", 0), ("Q", 2)]:
            ops.append(dict(op="point", id=f"{prefix}{i}", coords=[i/4, y]))
        ops.append(dict(op="segment", id=f"bar{i}", endpoints=[f"P{i}", f"Q{i}"]))
    ends = ["P6", "P0"] if reverse else ["P0", "P6"]
    ops.append(dict(op="segment", id="edge", endpoints=ends))
    recipe = RecipeDSL.model_validate(dict(
        mode="grid", construction=ops, annotations=dict(
            auto_label_points=False,
            draws=[dict(obj=o["id"]) for o in ops if o["op"] == "segment"],
            labels=[
                dict(kind="label_segment", endpoints=ends, text="Lower edge", pos="below"),
                dict(kind="label_free_text", text="N", at=note),
            ],
        ),
    ))
    return lower_to_ir(recipe)


def test_lower_edge():
    ir = _diagram()
    root = ET.fromstring(ir_to_svg(ir, compile_defs(ir)))
    boxes = {t.get("data-label-text", t.text): tuple(map(float, t.attrib["data-bbox"].split(",")))
             for t in root.iter() if t.get("data-bbox")}
    a, b = boxes["Lower edge"], boxes["N"]
    assert a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1], boxes


def _render(ir):
    return ir_to_svg(ir, compile_defs(ir))


def _bounds(label):
    return tuple(map(float, label.get("data-bbox").split(",")))


@pytest.mark.parametrize("reverse,note,fraction", [
    (False, (0.45, -0.3), None),
    (True, (0.45, -0.3), None),
    (False, (0.45, -0.3), 0.4),
    (False, (1.2, -0.5), 0.4),
    (False, (0.75, -0.3), None),
])
def test_reattachment_preserves_the_edge_and_note(reverse, note, fraction):
    ir = _diagram(reverse, note)
    op = next(o for o in ir.render if o.kind == "label_segment")
    assert op.direction == "below" and op.pos is None
    op.pos = fraction
    output = _render(ir)
    assert output == _render(ir)
    root = ET.fromstring(output)
    edge = root.find(".//{*}line[@data-ir-id='edge']")
    x1, y, x2 = (float(edge.get(k)) for k in ("x1", "y1", "x2"))
    label = root.find(".//{*}text[@data-for='edge']")
    free = root.find(".//{*}text[@data-role='label-free-text']")
    assert "".join(label.itertext()) == "Lower edge"
    assert "".join(free.itertext()) == "N"
    left, top, right, bottom = _bounds(label)
    x = float(label.get("x"))
    assert x == pytest.approx((left + right) / 2, abs=.01)
    assert float(label.get("y")) == pytest.approx((top + bottom) / 2, abs=.01)
    assert 0 < left < right < float(root.get("width"))
    assert y < top < bottom < float(root.get("height"))
    assert 0 <= (x - x1) / (x2 - x1) <= 1
    if fraction is not None:
        assert (x - x1) / (x2 - x1) == pytest.approx(fraction, abs=.001)
    elif note == (0.45, -0.3):
        assert float(label.get("y")) - y <= 20
    # The plain text line boxes are 5px taller than their nominal em.
    assert not svg._bboxes_overlap((left - 1, top - 5, right + 1, bottom + 5), _bounds(free))


def test_edit_note_matches_a_fresh_render_and_preserves_geometry():
    ir = _diagram(note=(-1, -0.3))
    control = _render(ir)
    edited = type(ir).model_validate_json(ir.model_dump_json())
    free = next(o for o in edited.render if o.kind == "label_free_text")
    free.at = (0.45, -0.3)
    changed = _render(edited)
    assert changed == _render(_diagram())
    def lines(output):
        return [line.attrib for line in ET.fromstring(output).findall(".//{*}line")]

    assert lines(control) == lines(changed)
    free.at = (-1, -0.3)
    assert _render(edited) == control


def test_blocked_slots_keep_clear_text():
    # The only fraction is boxed in by a note below, a stroke above and
    # ticks below the note. The original label is readable off to the side.
    label = svg._LabelPlacement(x=155, y=80, text="edge", color="black", anchor="middle",
                                width_est=30, attach_segment=(20, 50, 120, 50),
                                attach_normal=(0, 1), attach_slots=(.5,))
    note = svg._LabelPlacement(x=70, y=62, text="N", color="black", anchor="middle", width_est=10)
    obs = svg._LabelObstacles([(70, 0, 70, 50)], [], [], [(65, 78, 75, 92)], [label, note],
                              canvas_size=(180, 100))
    svg._reattach_segment_label(label, obs)
    assert (label.x, label.y) == (155, 80)


def test_attached_label_allows_for_visible_line_height():
    ir = _diagram(note=(0.8, -0.5))
    op = next(o for o in ir.render if o.kind == "label_segment")
    op.text, op.pos = "6 cm", 0.4
    root = ET.fromstring(_render(ir))
    label = root.find(".//{*}text[@data-for='edge']")
    note = root.find(".//{*}text[@data-role='label-free-text']")
    edge = root.find(".//{*}line[@data-ir-id='edge']")
    x1, x2 = float(edge.get("x1")), float(edge.get("x2"))
    assert float(label.get("x")) == pytest.approx(x1 + 0.4 * (x2 - x1), abs=.01)
    assert float(note.get("y")) - float(label.get("y")) >= 19


def test_rejects_slots_on_ticks_and_past_canvas():
    lp = svg._LabelPlacement(x=50, y=50, text="edge", color="black", anchor="middle", width_est=30)
    obs = svg._LabelObstacles([], [], [], [(40, 60, 60, 75)], [lp], canvas_size=(100, 100))
    assert svg._segment_slot_clear(lp, 50, 50, obs)
    assert not svg._segment_slot_clear(lp, 50, 62, obs)
    assert not svg._segment_slot_clear(lp, 90, 50, obs)
