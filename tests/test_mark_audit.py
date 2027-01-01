"""Warnings about contradictory declared relations and identical rendered symbols."""
import asyncio
import json

import pytest

from geometry_diagrams import verify_geometry_diagram
from geometry_diagrams.ir import ir
from geometry_diagrams.ir.angle_audit import AnglePolicy
from geometry_diagrams.ir.mark_audit import audit_marks
from geometry_diagrams.ir.renderer import SVGRenderer
from geometry_diagrams.ir.to_sympy import compile_defs
from geometry_diagrams.strategies.ir_pipeline import run_ir_pipeline


def drawing(*ops):
    xy = {"A": (0, 0), "B": (2, 0), "C": (2, 1), "D": (0, 1),
          "E": (4, 1), "F": (0, 2), "G": (-2, 0)}
    return ir.DiagramIR(
        canvas=ir.Canvas(xmin=-3, xmax=5, ymin=-1, ymax=3),
        define=[*(ir.PointFixed(id=k, x=x, y=y) for k, (x, y) in xy.items()),
                *(ir.Segment(id=k, a=k[0], b=k[1]) for k in ("AB", "CD", "AD", "BC", "DE")),
                ir.ArcCenterStartEnd(id="quarter", center="A", start="B", end="F"),
                ir.ArcCenterStartEnd(id="half", center="A", start="B", end="G")],
        render=[*(ir.Draw(obj=k) for k in ("AB", "CD", "AD", "BC", "DE")), *ops],
    )


def mark(*items, group="equal_1", **kwargs):
    return ir.MarkSegments(segs=list(items), group=group, **kwargs)


def kinds(d, request=None):
    return [f.kind for f in audit_marks(d, compile_defs(d), request)]


def test_duplicate_counts_across_valid_calls_are_warned_once_per_symbol():
    d = drawing(mark("AB", "CD", ticks=1), mark("AD", "BC", group="equal_2", ticks=1),
                mark("AB", "CD", group="parallel1"), mark("AD", "BC", group="parallel1"))
    report = verify_geometry_diagram(d.model_dump())
    assert report["ok"]
    assert [f["kind"] for f in report["mark_findings"]] == ["symbol_reuse", "symbol_reuse"]
    assert "tick" in report["warnings"][0] and "chevron" in report["warnings"][1]
    assert report["mark_findings"][1]["groups"] == ["parallel1", "parallel1"]
    json.dumps(report)
    result = asyncio.run(run_ir_pipeline(d, renderer=SVGRenderer(), angle_policy=AnglePolicy("retry")))
    assert result.svg and result.warnings == report["warnings"]


def test_automatic_symbols_reversed_parallel_directions_and_separate_colors():
    assert kinds(drawing(mark("AB", "CD"), mark("AD", "BC", group="equal_2"),
                         mark("AB", "CD", group="parallel1"))) == []
    assert kinds(drawing(mark("AB", ticks=1), mark("AD", group="equal_2", ticks=1, style="blue"))) == []
    assert kinds(drawing(mark("AB", ticks=1), mark("AD", group="equal_2"))) == ["symbol_reuse"]
    assert kinds(drawing(mark("AB", group="tick6"), mark("AD", group="tick7"))) == ["symbol_reuse"]
    assert kinds(drawing(mark("AB", group="tick4"), mark("AD", group="equal_2", ticks=1))) == []


def test_segment_and_arc_claims():
    assert kinds(drawing(mark("AB", "AD"))) == ["unequal_lengths"]
    assert kinds(drawing(mark("AB", "AD", group="parallel1"))) == ["nonparallel"]
    assert kinds(drawing(mark("AB", "AD", group="parallel1", ticks=2))) == ["unequal_lengths"]
    assert kinds(drawing(ir.MarkArcs(arcs=["quarter", "half"], group="equal_1"))) == ["incongruent_arcs"]
    assert kinds(drawing(mark("AB"), ir.MarkArcs(arcs=["quarter"], group="equal_1"))) == ["unequal_lengths"]


def test_correspondence_exception_is_specific_to_the_named_sides():
    assert kinds(drawing(mark("AB", "DE", group="proportional_1"))) == []
    d = drawing(mark("AB", "DE", ticks=1))
    request = "Draw similar triangles. Put one tick mark on AB and DE."
    assert kinds(d, request) == []
    assert kinds(d, request.replace("DE", "CD")) == ["unequal_lengths"]
    assert kinds(d, request.replace("one", "two")) == ["unequal_lengths"]
    assert kinds(d, "Draw similar triangles.") == ["unequal_lengths"]
    assert kinds(d) == ["unequal_lengths"]


@pytest.mark.parametrize("delta, expected", [(.009, []), (.012, ["unequal_lengths"])])
def test_relative_length_tolerance(delta, expected):
    d = drawing(mark("AB", "CD"))
    next(o for o in d.define if o.id == "C").x = 2 + delta
    assert kinds(d) == expected
