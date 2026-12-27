"""Prime notation belongs to default point labels only."""
from xml.etree import ElementTree as ET

import pytest
from matplotlib.ft2font import FT2Font

from geometry_diagrams.ir.font import FontConfig
from geometry_diagrams.ir.ir import Canvas
from geometry_diagrams.ir.to_svg import ir_to_svg
from geometry_diagrams.ir.to_sympy import compile_defs
from geometry_diagrams.ir.to_tikz import ir_to_tikz
from geometry_diagrams.recipe.dsl import RecipeDSL
from geometry_diagrams.recipe.lower import lower_to_ir


def _recipe(pid, labels):
    return RecipeDSL.model_validate(dict(
        mode="grid",
        construction=[dict(op="point", id=pid, coords=[1, 2])],
        annotations=dict(auto_label_points=True, labels=labels),
    ))


@pytest.mark.parametrize("pid,override,expected", [
    ("A_prime", None, "A′"),
    ("a_double_prime", None, "a″"),
    ("A_prime", "A2", "A2"),
    ("A_prime", "A_prime", "A_prime"),
    ("A2", None, "A2"),
    ("Ap", None, "Ap"),
    ("App", None, "App"),
    ("A_p", None, "A_p"),
    ("base_prime", None, "base_prime"),
    ("A_prime_extra", None, "A_prime_extra"),
    ("B_double_prime", None, "B″"),
    ("z_prime", None, "z′"),
])
def test_default_point_name(pid, override, expected):
    labels = [] if override is None else [
        dict(kind="label_point", point=pid, text=override)
    ]
    ir = lower_to_ir(_recipe(pid, labels))
    root = ET.fromstring(ir_to_svg(ir, compile_defs(ir)))
    label, = [e for e in root.iter() if e.get("data-role") == "label-point"]
    assert label.get("data-for") == pid
    assert label.get("data-label-text") == expected
    tex = expected.replace("′", "'").replace("″", "''")
    assert rf"\tkzLabelPoint({pid}){{${tex}$}}" in ir_to_tikz(ir, compile_defs(ir))
    if expected.endswith(("′", "″")):
        assert "".join(label.itertext()) == expected


@pytest.mark.parametrize("pid,display,tex", [
    ("A_prime", "A′", "A'"),
    ("a_double_prime", "a″", "a''"),
])
def test_explicit_op_with_coords_and_edit(pid, display, tex):
    recipe = _recipe(pid, [dict(kind="label_point", point=pid, show_coords=True)])
    for coords, suffix in [([1, 2], "(1, 2)"), ([3.5, 4], "(3.5, 4)")]:
        saved = recipe.model_dump()
        saved["construction"][0]["coords"] = coords
        diagram = lower_to_ir(RecipeDSL.model_validate(saved))
        sym = compile_defs(diagram)
        assert pid in sym and display not in sym
        before = diagram.model_dump()
        svg = ir_to_svg(diagram, sym, font_config=FontConfig("NunitoSans"))
        root = ET.fromstring(svg)
        label, = root.findall(".//*[@data-role='label-point']")
        assert label.get("data-for") == pid
        assert label.get("data-label-text") == "".join(label.itertext()) == display + suffix
        assert label.get("font-family") == "NunitoSans"
        x, y, w, h = map(float, root.get("viewBox").split())
        left, top, right, bottom = map(float, label.get("data-bbox").split(","))
        assert x <= left < right <= x + w and y <= top < bottom <= y + h
        tikz = ir_to_tikz(diagram, sym)
        assert rf"\tkzLabelPoint({pid}){{${tex}{suffix}$}}" in tikz
        assert diagram.model_dump() == before

        # Default and literal prime marks must have identical metrics and placement.
        saved["annotations"]["labels"][0]["text"] = display
        literal = lower_to_ir(RecipeDSL.model_validate(saved))
        assert ir_to_svg(literal, compile_defs(literal), font_config=FontConfig("NunitoSans")) == svg

    saved["annotations"]["labels"][0]["text"] = "Q"
    edited = lower_to_ir(RecipeDSL.model_validate(saved))
    sym = compile_defs(edited)
    assert 'data-label-text="Q(3.5, 4)"' in ir_to_svg(edited, sym)
    assert rf"\tkzLabelPoint({pid}){{$Q(3.5, 4)$}}" in ir_to_tikz(edited, sym)


def test_nunito_sans_has_visible_prime_glyphs():
    font = FT2Font(str(FontConfig("NunitoSans").file_path("Regular")))
    for mark in "′″":
        assert font.get_char_index(ord(mark))
        glyph = font.load_char(ord(mark))
        assert glyph.width > 0 and glyph.height > 0


@pytest.mark.parametrize("pid", ["A_prime", "a_double_prime"])
@pytest.mark.parametrize("coords", [False, True])
def test_prime_at_right_edge(pid, coords):
    diagram = lower_to_ir(_recipe(pid, [
        dict(kind="label_point", point=pid, pos="right", show_coords=coords)
    ]))
    diagram.canvas = Canvas(xmin=-4, xmax=1, ymin=-2, ymax=3, axes=False)
    root = ET.fromstring(ir_to_svg(diagram, compile_defs(diagram), font_config=FontConfig("NunitoSans")))
    label = root.find(".//*[@data-role='label-point']")
    left, top, right, bottom = map(float, label.get("data-bbox").split(","))
    x, y, w, h = map(float, root.get("viewBox").split())
    assert x <= left < right <= x + w and y <= top < bottom <= y + h
    if not coords:
        assert right - left < 20  # A letter and a mark, without the suffix word.
