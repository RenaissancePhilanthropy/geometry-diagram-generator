"""Angle marks need strokes at the vertex, including on the correct side."""
import pytest

from geometry_diagrams.facade import verify_geometry_diagram
from geometry_diagrams.ir import ir
from geometry_diagrams.ir.renderer import SVGRenderer
from geometry_diagrams.strategies.ir_pipeline import PipelineError, run_ir_pipeline


def _diagram(mark=ir.MarkRightAngles):
    # tangent_line(circ, at=T) constructs the line OT without drawing it.
    coords = {"O": (0, 0), "T": (0, 2), "P": (4, 2), "U": (0, 3), "D": (0, -1), "M": (0, 1)}
    return ir.DiagramIR(
        define=[
            *(ir.PointFixed(id=k, x=x, y=y) for k, (x, y) in coords.items()),
            ir.CircleCenterRadius(id="circ", center="O", radius=2),
            ir.LineThrough(id="radius_line", p="O", q="T"),
            ir.LinePerpendicularThrough(id="tan", through="T", to_line="radius_line"),
        ],
        render=[ir.Draw(obj="circ"), ir.Draw(obj="tan"),
                mark(angles=[ir.AngleSpec(a="P", o="T", b="O")])],
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("mark", [ir.MarkRightAngles, ir.MarkAngles])
async def test_hidden_radius_does_not_support_a_mark(mark):
    d = _diagram(mark)
    d.render.extend([ir.DrawPoints(points=["T", "O"]), ir.LabelPoint(p="O", text="center")])
    report = verify_geometry_diagram(d.model_dump())
    assert not report["ok"]
    (error,) = report["invalid_angle_triples"]
    assert "missing drawn arm from 'T' toward 'center'" in error
    with pytest.raises(PipelineError, match="missing drawn arm"):
        await run_ir_pipeline(d, SVGRenderer())


@pytest.mark.parametrize("stroke,valid", [
    (ir.Segment(id="s", a="O", b="T"), True),
    (ir.Segment(id="s", a="U", b="D"), True),  # both points inside a longer edge
    (ir.Segment(id="s", a="T", b="M"), True),  # helper O beyond the drawn arm
    (ir.Segment(id="s", a="T", b="U"), False),
    (ir.Segment(id="s", a="D", b="M"), False),  # stops short of T
    (ir.LineThrough(id="s", p="D", q="O"), True),
    (ir.Ray(id="s", a="T", b="U"), False),
    (ir.Ray(id="s", a="U", b="T"), True),
    (ir.Ray(id="s", a="M", b="U"), True),  # extends back to M
    (ir.Triangle(id="s", a="U", b="D", c="P"), True),
    (ir.PolylineOpen(id="s", points=["U", "P", "D"]), False),
    (ir.PolylineOpen(id="s", points=["U", "D", "P"]), True),
    (ir.SectorCenterStartEnd(id="s", center="T", start="O", end="P"), True),
])
def test_arm_coverage(stroke, valid):
    d = _diagram()
    d.define.append(stroke)
    d.render.append(ir.Draw(obj="s"))
    report = verify_geometry_diagram(d.model_dump())
    assert report["ok"] is valid, report
    if not valid:
        assert len(report["invalid_angle_triples"]) == 1


def test_own_extent_stops_before_vertex():
    d = _diagram()
    d.define.append(ir.LineThrough(id="s", p="D", q="O"))
    d.styles["short"] = {"clip": "own_extent"}
    d.render.append(ir.Draw(obj="s", style="short"))
    assert verify_geometry_diagram(d.model_dump())["invalid_angle_triples"]


def test_standalone_angle_label_keeps_structural_check():
    d = _diagram()
    d.render[-1] = ir.LabelAngle(angle=ir.AngleSpec(a="P", o="T", b="O"), text="x")
    assert verify_geometry_diagram(d.model_dump())["ok"]
