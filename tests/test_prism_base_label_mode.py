"""SVG placement of prism-owned base text, independent of the authored IR."""
from xml.etree import ElementTree as ET

import pytest

from geometry_diagrams.config import GeometryConfig, resolve_config
from geometry_diagrams.facade import _make_renderer
from geometry_diagrams.ir import ir
from geometry_diagrams.ir.to_svg import ir_to_svg
from geometry_diagrams.ir.to_sympy import compile_defs


def diagram(dims=(1, 1, 10), side="left", note="B = lw", solid=False, width_label="1 cm"):
    length, width, height = dims
    prism = ir.RectangularPrism(
        id="P", origin="O", view="oblique", side=side, length=length, width=width,
        height=height, base_area_label=note, length_label=f"{length} cm",
        width_label=width_label, height_label=f"{height} cm",
    )
    faces = ["P_front", "P_top", f"P_{side}"]
    render = ([ir.Fill(obj=f) for f in faces] + [ir.Draw(obj=f) for f in faces]
              if solid else [ir.Draw(obj="P")])
    return ir.DiagramIR(define=[ir.PointFixed(id="O", x=0, y=0), prism], render=render)


def render(d, mode):
    return ir_to_svg(d, compile_defs(d), prism_base_label_mode=mode)


def boxes(root, role):
    return [tuple(map(float, el.get("data-bbox").split(",")))
            for el in root.findall(f".//*[@data-role='{role}']")]


@pytest.mark.parametrize("mode", ["caption", "leader"])
@pytest.mark.parametrize("side", ["left", "right"])
def test_cramped_base(mode, side):
    d = diagram(side=side)
    before = d.model_dump()
    svg = render(d, mode)
    assert render(d, mode) == svg
    assert d.model_dump() == before
    root = ET.fromstring(svg)
    base = root.find(".//*[@data-role='label-free-text']")
    assert base.get("data-base-placement") == mode
    assert base.get("data-for") == "P_bottom"
    assert base.get("data-label-text") == "B = lw"
    assert len(root.findall(".//*[@data-role='base-leader']")) == int(mode == "leader")
    x, y, w, h = map(float, root.get("viewBox").split())
    (l, t, r, b), = boxes(root, "label-free-text")
    assert x <= l < r <= x + w and y <= t < b <= y + h
    assert t > max(float(p.split(",")[1]) for face in root.findall(".//{*}polygon")
                   for p in face.get("points").split())
    dims = boxes(root, "label-segment")
    assert len(dims) == 3
    assert all(r <= left or right <= l or b <= top or bottom <= t
               for left, top, right, bottom in dims)
    d.define[1].base_area_label = None
    assert boxes(ET.fromstring(render(d, mode)), "label-segment") == dims
    assert render(d, mode) == render(d, "center")
    d.define[1].base_area_label = "B = lw"
    assert render(d, mode) == svg


@pytest.mark.parametrize("mode", ["leader", "caption"])
def test_fitting_base_only_when_visible(mode):
    for solid in (False, True):
        d = diagram((3, 5, 2), solid=solid, width_label="5 cm")
        root = ET.fromstring(render(d, mode))
        base = root.find(".//*[@data-role='label-free-text']")
        assert (base.get("data-base-placement") is not None) == solid


def test_blocked_leader_and_authored_note():
    d = diagram((1, 1, 20), width_label="width = 1 cm")
    assert 'data-base-placement="caption"' in render(d, "leader")
    d.define[1].base_area_label = None
    d.render.append(ir.LabelFreeText(centroid_of="P_bottom", text="author"))
    assert render(d, "center") == render(d, "leader") == render(d, "caption")


def test_configuration(monkeypatch):
    d = diagram(note=r"$x^2$")
    assert ir_to_svg(d, compile_defs(d)) == render(d, "center")
    monkeypatch.setenv("DIAGRAM_PRISM_BASE_LABEL_MODE", "leader")
    cfg = GeometryConfig.from_env()
    assert cfg.prism_base_label_mode == "leader"
    renderer = _make_renderer(resolve_config(cfg, renderer="svg", prism_base_label_mode="caption"))
    svg = renderer.render(d, compile_defs(d)).output
    assert 'data-base-placement="caption"' in svg
    assert svg == render(d, "caption")
    with pytest.raises(ValueError, match="prism_base_label_mode"):
        render(d, "typo")


def test_adjacent_isometric_prisms_keep_separate_captions():
    note = "Base area = 1 cm²"
    d = ir.DiagramIR(
        define=[ir.PointFixed(id="O", x=0, y=0), ir.PointFixed(id="T", x=2, y=0)] + [
            ir.RectangularPrism(id=name, origin=origin, view="isometric", length=1,
                                width=1, height=15, base_area_label=note)
            for name, origin in [("P", "O"), ("Q", "T")]
        ],
        render=[ir.Draw(obj="P"), ir.Draw(obj="Q")],
    )
    root = ET.fromstring(render(d, "caption"))
    labels = root.findall(".//*[@data-base-placement='caption']")
    assert {el.get("data-for") for el in labels} == {"P_bottom", "Q_bottom"}
    first, second = boxes(root, "label-free-text")
    assert first[3] < second[1] or second[3] < first[1]


def test_obstructed_caption_warns_and_protects_text():
    d = diagram(note="Base area = 1 cm²")
    d.define.extend([ir.PointFixed(id="A", x=0, y=-8), ir.Segment(id="line", a="O", b="A")])
    d.render.extend([ir.Draw(obj="line"), ir.LabelFreeText(at=(1, -1), text="note")])
    warnings = []
    root = ET.fromstring(ir_to_svg(d, compile_defs(d), warnings=warnings,
                                   prism_base_label_mode="caption"))
    assert any("No clear caption" in message for message in warnings)
    note, caption = boxes(root, "label-free-text")
    assert note[3] < caption[1]
