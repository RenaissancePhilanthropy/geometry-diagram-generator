"""Opt-in fitting must preserve label ownership, coordinates and scale."""
from xml.etree import ElementTree as ET

import pytest

from geometry_diagrams.config import GeometryConfig, resolve_config
from geometry_diagrams.facade import _make_renderer
from geometry_diagrams.ir import ir
from geometry_diagrams.ir.display_layout import fit_display
from geometry_diagrams.ir.label_bounds import find_out_of_bounds_labels
from geometry_diagrams.ir.to_svg import ir_to_svg
from geometry_diagrams.ir.to_sympy import compile_defs


def panels(connected=False):
    xy = dict(A=(0, 0), B=(2, 0), C=(1, 2), D=(7, 0), E=(9, 0), F=(8, 2))
    d = ir.DiagramIR(
        canvas=ir.Canvas(xmin=-1, xmax=10, ymin=-1, ymax=3),
        define=[*(ir.PointFixed(id=k, x=x, y=y) for k, (x, y) in xy.items()),
                ir.Polygon(id="one", points=list("ABC")),
                ir.Polygon(id="two", points=list("DEF")), ir.Segment(id="link", a="B", b="D")],
        render=[ir.Draw(obj="one"), ir.Draw(obj="two"), ir.DrawPoints(points=list(xy)),
                *(ir.LabelPoint(p=v) for v in xy)],
    )
    if connected:
        d.render.append(ir.Draw(obj="link"))
    return d


def test_display_wrap_through_config_and_facade():
    d = panels()
    before = d.model_dump()
    sym = compile_defs(d)
    original = ir_to_svg(d, sym)
    assert original == ir_to_svg(d, sym, display_width_px=700)
    cfg = resolve_config(GeometryConfig(renderer="svg", display_width_px=450), display_width_px=220)
    svg = _make_renderer(cfg).render(d, sym).output
    assert svg == ir_to_svg(d, sym, display_width_px=220)
    assert not find_out_of_bounds_labels(svg)
    assert d.model_dump() == before
    root = ET.fromstring(svg)
    assert float(root.get("width")) <= 220
    assert float(root.get("height")) > 220
    dots = {el.get("data-ir-id"): (float(el.get("cx")), float(el.get("cy")))
            for el in root.findall(".//*[@data-type='point']")}
    assert dots["A"][1] < dots["F"][1]
    for poly in root.findall(".//*[@data-type='polygon']"):
        vertices = [tuple(map(float, p.split(","))) for p in poly.get("points").split()]
        assert vertices == [dots[k] for k in poly.get("data-vertices").split(",")]
    for el in root.findall(".//*[@data-bbox]"):
        x, y = dots[el.get("data-for")]
        l, t, r, b = map(float, el.get("data-bbox").split(","))
        assert l <= float(el.get("x")) <= r
        assert t <= float(el.get("y")) <= b
        assert abs(x - (l+r)/2) < 25 and abs(y - (t+b)/2) < 25


def test_connected_figure_only_scales():
    d = panels(connected=True)
    sym = compile_defs(d)
    before = ET.fromstring(ir_to_svg(d, sym))
    after = ET.fromstring(ir_to_svg(d, sym, display_width_px=250))
    assert float(after.get("width")) == 250
    assert float(after.get("height")) == pytest.approx(float(before.get("height")) / 2, abs=.001)
    assert before.get("viewBox") == after.get("viewBox")
    assert list(map(ET.tostring, before)) == list(map(ET.tostring, after))


@pytest.mark.parametrize("width", [0, -1, 1.5, True, "500"])
def test_invalid_width(width):
    with pytest.raises(ValueError, match="display_width_px"):
        resolve_config(display_width_px=width)


def test_half_ellipse_endpoints_follow_panel():
    root = ET.fromstring('''<svg width="500" height="100" viewBox="0 0 500 100">
      <rect/><polygon points="20,10 80,10 80,90"/>
      <text x="50" y="20" data-bbox="45,15,55,25">A</text>
      <polygon points="420,10 480,10 480,90"/>
      <path data-type="arc" d="M 420 90 A 30 20 0 0 0 480 90"/>
      <text x="450" y="20" data-bbox="445,15,455,25">B</text>
    </svg>''')
    fit_display(root, root.find("rect"), 120)
    end = root.find("path").get("d").split()[-2:]
    assert end == root.findall("polygon")[1].get("points").split()[-1].split(",")
    assert float(end[1]) + 20 < float(root.get("height"))


def test_first_two_panels_share_a_row_and_last_is_centered():
    root = ET.fromstring('''<svg width="500" height="120" viewBox="0 0 500 120">
      <rect/><polygon points="20,10 80,10 80,90"/>
      <text x="50" y="20" data-bbox="45,15,55,25">A</text>
      <polygon points="220,10 280,10 280,90"/>
      <text x="250" y="20" data-bbox="245,15,255,25">B</text>
      <polygon points="420,10 480,10 480,90"/>
      <text x="450" y="20" data-bbox="445,15,455,25">C</text>
    </svg>''')
    fit_display(root, root.find("rect"), 200)
    a, b, c = root.findall("text")
    assert float(a.get("y")) == float(b.get("y")) < float(c.get("y"))
    assert float(a.get("x")) < float(b.get("x"))
    assert float(c.get("x")) == float(root.get("width")) / 2


def test_unsupported_shape_prevents_partial_wrap():
    root = ET.fromstring('''<svg width="500" height="100" viewBox="0 0 500 100">
      <rect/><polygon points="20,10 80,10 80,90"/>
      <text x="50" y="20" data-bbox="45,15,55,25">A</text>
      <polygon points="420,10 480,10 480,90"/>
      <text x="450" y="20" data-bbox="445,15,455,25">B</text>
      <g transform="translate(240 30)"><path d="M 0 0 L 40 10"/></g>
    </svg>''')
    before = list(map(ET.tostring, root))
    fit_display(root, root.find("rect"), 200)
    assert float(root.get("width")) == 200
    assert float(root.get("height")) == 40
    assert list(map(ET.tostring, root)) == before
