"""
Unit tests for ir/to_sympy.py compile_defs.
No Docker or renderer required — pure Python / SymPy logic.
"""
from __future__ import annotations

import math
from random import Random

import pytest
import sympy as sp
import sympy.geometry as spg

from geometry_diagrams.ir.ir import (
    Canvas, Params,
    DiagramIR,
    PointFixed, PointFree, PointOn, PointMidpoint, PointFoot, PointRotate, PointReflect, PointDilate,
    PointTriangleCenter, PointIntersection, PointBetween,
    Segment, Ray,
    LineThrough, LineParallelThrough, LinePerpendicularThrough,
    LineAngleBisector, LineTangent,
    CircleCenterPoint, CircleCenterRadius, CircleThrough3,
    EllipseCenterAxes, EllipseBBox, EllipseFoci, EllipseCenterEccentricity,
    Triangle, Polygon, PolygonExterior, PolylineOpen,
    ArcCenterStartEnd, SectorCenterStartEnd,
    EllipticalArcCenterStartEnd, EllipticalSectorCenterStartEnd,
    PointOnParam, PointOnRandom, PointOnIntent,
    SameSideConstraint, NotNearConstraint, ArcBetweenConstraint,
    PickIndex, PickClosestTo, PickOnObject,
)
from geometry_diagrams.ir.to_sympy import compile_defs
from geometry_diagrams.ir.errors import IRCompileError, UndefinedRefError, IntersectionError, PickError, ExprEvalError
from geometry_diagrams.ir.auto_checks import generate_auto_checks, run_auto_checks

# Import the scenario registry populated at module load time
import geometry_diagrams.ir.test_scenarios as _ts
SCENARIOS = _ts.SCENARIOS


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _compile(*stmts, **kwargs) -> dict:
    """Compile a DiagramIR built from the given define statements."""
    return compile_defs(DiagramIR(define=list(stmts), **kwargs))


def approx(a, b, tol=1e-9) -> bool:
    return abs(float(a) - float(b)) < tol


# ---------------------------------------------------------------------------
# 1. Basic definitions
# ---------------------------------------------------------------------------

def test_point_fixed():
    sym = _compile(PointFixed(id="A", x=3, y=4))
    assert isinstance(sym["A"], spg.Point)
    assert sym["A"] == spg.Point(3, 4)


def test_point_fixed_str_expr():
    sym = _compile(PointFixed(id="A", x="2+1", y="sqrt(2)"))
    assert sym["A"].x == sp.Integer(3)
    assert sym["A"].y == sp.sqrt(2)


def test_point_free_with_hint():
    sym = _compile(PointFree(id="P", hint_xy=(1.0, 2.0)))
    assert approx(sym["P"].x, 1.0)
    assert approx(sym["P"].y, 2.0)


def test_point_free_random_within_canvas():
    canvas = Canvas(xmin=-5, xmax=5, ymin=-5, ymax=5)
    sym = compile_defs(
        DiagramIR(define=[PointFree(id="P")], canvas=canvas),
        rng=Random(0),
    )
    x, y = float(sym["P"].x), float(sym["P"].y)
    assert -5 <= x <= 5
    assert -5 <= y <= 5


def test_segment():
    sym = _compile(
        PointFixed(id="A", x=0, y=0),
        PointFixed(id="B", x=3, y=0),
        Segment(id="s", a="A", b="B"),
    )
    assert isinstance(sym["s"], spg.Segment)
    assert sym["s"].length == sp.Integer(3)


def test_ray():
    sym = _compile(
        PointFixed(id="A", x=0, y=0),
        PointFixed(id="B", x=1, y=0),
        Ray(id="r", a="A", b="B"),
    )
    assert isinstance(sym["r"], spg.Ray)


def test_line_through():
    sym = _compile(
        PointFixed(id="A", x=0, y=0),
        PointFixed(id="B", x=1, y=1),
        LineThrough(id="l", p="A", q="B"),
    )
    assert isinstance(sym["l"], spg.Line)


def test_triangle():
    sym = _compile(
        PointFixed(id="A", x=0, y=0),
        PointFixed(id="B", x=4, y=0),
        PointFixed(id="C", x=0, y=3),
        Triangle(id="T", a="A", b="B", c="C"),
    )
    assert isinstance(sym["T"], spg.Triangle)


def test_polygon():
    sym = _compile(
        PointFixed(id="A", x=0, y=0),
        PointFixed(id="B", x=2, y=0),
        PointFixed(id="C", x=2, y=2),
        PointFixed(id="D", x=0, y=2),
        Polygon(id="sq", points=["A", "B", "C", "D"]),
    )
    assert isinstance(sym["sq"], spg.Polygon)


def test_polyline_open_compiles_to_plain_point_list():
    sym = _compile(
        PointFixed(id="a", x=0, y=0),
        PointFixed(id="b", x=1, y=0),
        PointFixed(id="c", x=1, y=1),
        PolylineOpen(id="pl1", points=["a", "b", "c"]),
    )
    result = sym["pl1"]
    assert isinstance(result, list)
    assert len(result) == 3
    assert all(isinstance(p, spg.Point) for p in result)
    assert not isinstance(result, spg.Polygon)


# ---------------------------------------------------------------------------
# 2. Derived points
# ---------------------------------------------------------------------------

def test_point_between_float_ratio():
    """ratio=0.25 → 1/4 of the way from A to B."""
    sym = _compile(
        PointFixed(id="A", x=0, y=0),
        PointFixed(id="B", x=4, y=0),
        PointBetween(id="D", a="A", b="B", ratio=0.25),
    )
    assert approx(sym["D"].x, 1.0)
    assert approx(sym["D"].y, 0.0)


def test_point_between_string_ratio():
    """'1:2' → 1/(1+2) = 1/3 from A to B."""
    sym = _compile(
        PointFixed(id="A", x=0, y=0),
        PointFixed(id="B", x=3, y=0),
        PointBetween(id="D", a="A", b="B", ratio="1:2"),
    )
    assert approx(sym["D"].x, 1.0)
    assert approx(sym["D"].y, 0.0)


def test_point_between_default_midpoint():
    """ratio=None defaults to 0.5 (midpoint)."""
    sym = _compile(
        PointFixed(id="A", x=0, y=0),
        PointFixed(id="B", x=4, y=0),
        PointBetween(id="M", a="A", b="B"),
    )
    assert approx(sym["M"].x, 2.0)
    assert approx(sym["M"].y, 0.0)


def test_point_between_diagonal():
    """Works for non-axis-aligned segments."""
    sym = _compile(
        PointFixed(id="A", x=0, y=0),
        PointFixed(id="B", x=4, y=4),
        PointBetween(id="D", a="A", b="B", ratio=0.5),
    )
    assert approx(sym["D"].x, 2.0)
    assert approx(sym["D"].y, 2.0)


def test_point_between_fraction_string_ratio():
    """'1/3' fraction string → 1/3 of the way from A to B."""
    sym = _compile(
        PointFixed(id="A", x=0, y=0),
        PointFixed(id="B", x=3, y=0),
        PointBetween(id="D", a="A", b="B", ratio="1/3"),
    )
    assert approx(sym["D"].x, 1.0)
    assert approx(sym["D"].y, 0.0)

def test_point_midpoint():
    sym = _compile(
        PointFixed(id="A", x=0, y=0),
        PointFixed(id="B", x=4, y=0),
        Segment(id="s", a="A", b="B"),
        PointMidpoint(id="M", p="A", q="B"),
    )
    assert sym["M"] == spg.Point(2, 0)


def test_point_rotate_numeric():
    sym = _compile(
        PointFixed(id="O", x=0, y=0),
        PointFixed(id="P", x=1, y=0),
        PointRotate(id="R", center="O", source="P", angle=math.pi / 2),
    )
    assert approx(sym["R"].x, 0.0)
    assert approx(sym["R"].y, 1.0)


def test_point_rotate_str_angle():
    sym = _compile(
        PointFixed(id="O", x=0, y=0),
        PointFixed(id="P", x=1, y=0),
        PointRotate(id="R", center="O", source="P", angle="pi/2"),
    )
    # symbolic rotation: x component is cos(pi/2) = 0
    assert sym["R"].x.simplify() == sp.Integer(0)
    assert sym["R"].y.simplify() == sp.Integer(1)


def test_point_rotate_angle_expr_can_reference_sym_via_radius():
    # angle expressions resolve against already-compiled defs (not just
    # params), e.g. a constant-chord tick: half_angle = asin(chord / (2*r)).
    sym = _compile(
        PointFixed(id="O", x=0, y=0),
        CircleCenterRadius(id="c", center="O", radius=2),
        PointFixed(id="P", x=2, y=0),
        PointRotate(id="R", center="O", source="P", angle="asin(1/radius(c))"),
    )
    # chord/2 = 1, radius = 2 -> half_angle = asin(0.5) = pi/6
    assert approx(sym["R"].x, 2 * math.cos(math.pi / 6))
    assert approx(sym["R"].y, 2 * math.sin(math.pi / 6))


def test_point_fixed_trig_functions():
    sym = _compile(PointFixed(id="A", x="asin(1)", y="cos(0)"))
    assert approx(sym["A"].x, math.pi / 2)
    assert approx(sym["A"].y, 1.0)


def test_point_dilate_numeric():
    sym = _compile(
        PointFixed(id="O", x=1, y=1),
        PointFixed(id="P", x=3, y=1),
        PointDilate(id="D", center="O", source="P", ratio=2),
    )
    # O + 2*(P-O) = (1,1) + 2*(2,0) = (5, 1)
    assert approx(sym["D"].x, 5.0)
    assert approx(sym["D"].y, 1.0)


def test_point_dilate_ratio_one_is_identity():
    sym = _compile(
        PointFixed(id="O", x=0, y=0),
        PointFixed(id="P", x=3, y=4),
        PointDilate(id="D", center="O", source="P", ratio=1),
    )
    assert approx(sym["D"].x, 3.0)
    assert approx(sym["D"].y, 4.0)


def test_point_dilate_negative_ratio_reflects_through_center():
    sym = _compile(
        PointFixed(id="O", x=1, y=1),
        PointFixed(id="P", x=3, y=1),
        PointDilate(id="D", center="O", source="P", ratio=-1),
    )
    # O + (-1)*(P-O) = (1,1) - (2,0) = (-1, 1)
    assert approx(sym["D"].x, -1.0)
    assert approx(sym["D"].y, 1.0)


def test_point_dilate_str_ratio():
    sym = _compile(
        PointFixed(id="O", x=0, y=0),
        PointFixed(id="P", x=2, y=0),
        PointDilate(id="D", center="O", source="P", ratio="1/2"),
    )
    assert sym["D"].x.simplify() == sp.Integer(1)
    assert sym["D"].y.simplify() == sp.Integer(0)


def test_point_triangle_center_circumcenter():
    # Right triangle: circumcenter is midpoint of hypotenuse
    sym = _compile(
        PointFixed(id="A", x=0, y=0),
        PointFixed(id="B", x=4, y=0),
        PointFixed(id="C", x=0, y=3),
        Triangle(id="T", a="A", b="B", c="C"),
        PointTriangleCenter(id="O", tri="T", which="circumcenter"),
    )
    assert approx(sym["O"].x, 2.0)
    assert approx(sym["O"].y, 1.5)


def test_point_triangle_center_centroid():
    sym = _compile(
        PointFixed(id="A", x=0, y=0),
        PointFixed(id="B", x=6, y=0),
        PointFixed(id="C", x=0, y=3),
        Triangle(id="T", a="A", b="B", c="C"),
        PointTriangleCenter(id="G", tri="T", which="centroid"),
    )
    assert approx(sym["G"].x, 2.0)
    assert approx(sym["G"].y, 1.0)


def test_point_triangle_center_all():
    sym = _compile(
        PointFixed(id="A", x=0, y=0),
        PointFixed(id="B", x=4, y=0),
        PointFixed(id="C", x=1, y=3),
        Triangle(id="T", a="A", b="B", c="C"),
        PointTriangleCenter(id="Oc", tri="T", which="circumcenter"),
        PointTriangleCenter(id="I", tri="T", which="incenter"),
        PointTriangleCenter(id="G", tri="T", which="centroid"),
        PointTriangleCenter(id="H", tri="T", which="orthocenter"),
    )
    for key in ("Oc", "I", "G", "H"):
        assert isinstance(sym[key], spg.Point), f"{key} should be a Point"


def test_point_triangle_center_on_non_polygon_raises_clear_error():
    """PointTriangleCenter (e.g. the 'centroid' op) on an object with no such
    property — a segment, line, or circle instead of a triangle/polygon —
    used to crash with a bare AttributeError ('Segment2D' object has no
    attribute 'centroid'). It should raise a clear, actionable IRCompileError
    instead, since this is exactly the kind of mistake an LLM-driven caller
    can make (e.g. referencing a segment id where a triangle id was needed)."""
    with pytest.raises(IRCompileError, match="centroid"):
        _compile(
            PointFixed(id="A", x=0, y=0),
            PointFixed(id="B", x=4, y=0),
            Segment(id="seg_AB", a="A", b="B"),
            PointTriangleCenter(id="G", tri="seg_AB", which="centroid"),
        )


# ---------------------------------------------------------------------------
# 3. Lines
# ---------------------------------------------------------------------------

def test_line_parallel_through():
    sym = _compile(
        PointFixed(id="A", x=0, y=0),
        PointFixed(id="B", x=1, y=0),
        LineThrough(id="l_AB", p="A", q="B"),
        PointFixed(id="P", x=0, y=2),
        LineParallelThrough(id="l_par", through="P", to_line="l_AB"),
    )
    # Parallel to x-axis through (0,2): every point has y=2
    l = sym["l_par"]
    assert l.contains(spg.Point(5, 2))
    assert not l.contains(spg.Point(5, 0))


def test_line_perpendicular_through():
    sym = _compile(
        PointFixed(id="A", x=0, y=0),
        PointFixed(id="B", x=1, y=0),
        LineThrough(id="l_AB", p="A", q="B"),
        PointFixed(id="P", x=2, y=0),
        LinePerpendicularThrough(id="l_perp", through="P", to_line="l_AB"),
    )
    # Perpendicular to x-axis through (2,0): x=2
    l = sym["l_perp"]
    assert l.contains(spg.Point(2, 5))
    assert not l.contains(spg.Point(3, 5))


def test_line_angle_bisector():
    # 90-degree angle at origin, legs along negative x and positive y
    sym = _compile(
        PointFixed(id="A", x=-1, y=0),
        PointFixed(id="V", x=0, y=0),
        PointFixed(id="B", x=0, y=1),
        LineAngleBisector(id="bis", a="A", vertex="V", b="B"),
    )
    l = sym["bis"]
    assert isinstance(l, spg.Line)
    assert l.contains(spg.Point(0, 0))
    # Bisector of this 90-degree angle goes through (-1, 1) direction
    assert l.contains(spg.Point(-1, 1))


# ---------------------------------------------------------------------------
# 4. Circles
# ---------------------------------------------------------------------------

def test_circle_center_point():
    sym = _compile(
        PointFixed(id="O", x=0, y=0),
        PointFixed(id="P", x=3, y=0),
        CircleCenterPoint(id="c", center="O", through="P"),
    )
    assert isinstance(sym["c"], spg.Circle)
    assert sym["c"].radius == sp.Integer(3)


def test_circle_center_radius():
    sym = _compile(
        PointFixed(id="O", x=1, y=2),
        CircleCenterRadius(id="c", center="O", radius=5),
    )
    assert sym["c"].radius == sp.Integer(5)
    assert sym["c"].center == spg.Point(1, 2)


def test_circle_through3():
    # Three points on a circle of radius 1 centered at origin
    sym = _compile(
        PointFixed(id="A", x=1, y=0),
        PointFixed(id="B", x=0, y=1),
        PointFixed(id="C", x=-1, y=0),
        CircleThrough3(id="c", a="A", b="B", c="C"),
    )
    assert isinstance(sym["c"], spg.Circle)
    assert sym["c"].center == spg.Point(0, 0)
    assert sym["c"].radius == sp.Integer(1)


# ---------------------------------------------------------------------------
# Ellipses
# ---------------------------------------------------------------------------

def test_ellipse_center_axes():
    sym = _compile(
        PointFixed(id="O", x=1, y=3),
        EllipseCenterAxes(id="E", center="O", hradius=1.5, vradius=2),
    )
    assert isinstance(sym["E"], spg.Ellipse)
    assert not isinstance(sym["E"], spg.Circle)
    assert approx(float(sym["E"].hradius), 1.5)
    assert approx(float(sym["E"].vradius), 2.0)
    assert sym["E"].center == spg.Point(1, 3)


def test_ellipse_bbox():
    sym = _compile(
        PointFixed(id="C1", x=0, y=1),
        PointFixed(id="C2", x=3, y=5),
        EllipseBBox(id="E", corner1="C1", corner2="C2"),
    )
    assert isinstance(sym["E"], spg.Ellipse)
    assert approx(float(sym["E"].center.x), 1.5)
    assert approx(float(sym["E"].center.y), 3.0)
    assert approx(float(sym["E"].hradius), 1.5)
    assert approx(float(sym["E"].vradius), 2.0)


def test_ellipse_foci_major_axis():
    # Ellipse with foci at (-3,0) and (3,0) and major_axis=10 (a=5, c=3, b=4)
    sym = _compile(
        PointFixed(id="F1", x=-3, y=0),
        PointFixed(id="F2", x=3, y=0),
        EllipseFoci(id="E", focus1="F1", focus2="F2", major_axis=10),
    )
    assert isinstance(sym["E"], spg.Ellipse)
    assert approx(float(sym["E"].center.x), 0.0)
    assert approx(float(sym["E"].center.y), 0.0)
    assert approx(float(sym["E"].hradius), 5.0)
    assert approx(float(sym["E"].vradius), 4.0)


def test_ellipse_foci_through_point():
    # Same ellipse but specified via a through-point at (5, 0)
    sym = _compile(
        PointFixed(id="F1", x=-3, y=0),
        PointFixed(id="F2", x=3, y=0),
        PointFixed(id="P", x=5, y=0),
        EllipseFoci(id="E", focus1="F1", focus2="F2", through="P"),
    )
    assert isinstance(sym["E"], spg.Ellipse)
    assert approx(float(sym["E"].hradius), 5.0)
    assert approx(float(sym["E"].vradius), 4.0)


def test_ellipse_foci_non_axis_aligned_raises():
    from geometry_diagrams.ir.errors import IRCompileError
    with pytest.raises(IRCompileError, match="axis-aligned"):
        _compile(
            PointFixed(id="F1", x=0, y=0),
            PointFixed(id="F2", x=1, y=1),
            EllipseFoci(id="E", focus1="F1", focus2="F2", major_axis=4),
        )


def test_ellipse_center_eccentricity_horizontal():
    # a=5, e=0.6, b = 5*sqrt(1-0.36) = 5*sqrt(0.64) = 4
    sym = _compile(
        PointFixed(id="O", x=0, y=0),
        EllipseCenterEccentricity(id="E", center="O", semi_major=5, eccentricity=0.6, orientation="horizontal"),
    )
    assert isinstance(sym["E"], spg.Ellipse)
    assert approx(float(sym["E"].hradius), 5.0)
    assert approx(float(sym["E"].vradius), 4.0)


def test_ellipse_center_eccentricity_vertical():
    sym = _compile(
        PointFixed(id="O", x=0, y=0),
        EllipseCenterEccentricity(id="E", center="O", semi_major=5, eccentricity=0.6, orientation="vertical"),
    )
    assert isinstance(sym["E"], spg.Ellipse)
    assert approx(float(sym["E"].hradius), 4.0)
    assert approx(float(sym["E"].vradius), 5.0)


# ---------------------------------------------------------------------------
# 5. PointOn — parametric placement
# ---------------------------------------------------------------------------

def test_point_on_segment_start():
    sym = _compile(
        PointFixed(id="A", x=0, y=0),
        PointFixed(id="B", x=4, y=0),
        Segment(id="s", a="A", b="B"),
        PointOn(id="P", on="s", how=PointOnParam(t=0)),
    )
    assert sym["P"] == spg.Point(0, 0)


def test_point_on_segment_end():
    sym = _compile(
        PointFixed(id="A", x=0, y=0),
        PointFixed(id="B", x=4, y=0),
        Segment(id="s", a="A", b="B"),
        PointOn(id="P", on="s", how=PointOnParam(t=1)),
    )
    assert sym["P"] == spg.Point(4, 0)


def test_point_on_segment_midpoint():
    sym = _compile(
        PointFixed(id="A", x=0, y=0),
        PointFixed(id="B", x=4, y=0),
        Segment(id="s", a="A", b="B"),
        PointOn(id="P", on="s", how=PointOnParam(t=0.5)),
    )
    assert sym["P"] == spg.Point(2, 0)


def test_point_on_segment_beyond():
    # t=1.5 extends 50% past endpoint — used for exterior-angle construction
    sym = _compile(
        PointFixed(id="A", x=0, y=0),
        PointFixed(id="B", x=2, y=0),
        Segment(id="s", a="A", b="B"),
        PointOn(id="D", on="s", how=PointOnParam(t=1.5)),
    )
    assert approx(sym["D"].x, 3.0)
    assert approx(sym["D"].y, 0.0)


def test_point_on_circle_zero():
    sym = _compile(
        PointFixed(id="O", x=0, y=0),
        CircleCenterRadius(id="c", center="O", radius=3),
        PointOn(id="P", on="c", how=PointOnParam(t=0)),
    )
    assert approx(sym["P"].x, 3.0)
    assert approx(sym["P"].y, 0.0)


def test_point_on_circle_quarter():
    sym = _compile(
        PointFixed(id="O", x=0, y=0),
        CircleCenterRadius(id="c", center="O", radius=3),
        PointOn(id="P", on="c", how=PointOnParam(t=math.pi / 2)),
    )
    assert approx(sym["P"].x, 0.0)
    assert approx(sym["P"].y, 3.0)


def test_point_on_ray_param():
    sym = _compile(
        PointFixed(id="A", x=0, y=0),
        PointFixed(id="B", x=1, y=0),
        Ray(id="r", a="A", b="B"),
        PointOn(id="P", on="r", how=PointOnParam(t=0.5)),
    )
    assert isinstance(sym["P"], spg.Point)


def test_point_on_random_deterministic():
    diag = DiagramIR(define=[
        PointFixed(id="O", x=0, y=0),
        CircleCenterRadius(id="c", center="O", radius=1),
        PointOn(id="P", on="c", how=PointOnRandom()),
    ])
    sym1 = compile_defs(diag, rng=Random(7))
    sym2 = compile_defs(diag, rng=Random(7))
    assert approx(sym1["P"].x, sym2["P"].x)
    assert approx(sym1["P"].y, sym2["P"].y)


# ---------------------------------------------------------------------------
# 6. Intersections and pick rules
# ---------------------------------------------------------------------------

def test_intersection_line_line_unique():
    # y=x and y=2-x intersect at (1,1)
    sym = _compile(
        PointFixed(id="A", x=0, y=0),
        PointFixed(id="B", x=2, y=2),
        LineThrough(id="l1", p="A", q="B"),
        PointFixed(id="C", x=0, y=2),
        PointFixed(id="D", x=2, y=0),
        LineThrough(id="l2", p="C", q="D"),
        PointIntersection(id="P", obj1="l1", obj2="l2"),
    )
    assert sym["P"] == spg.Point(1, 1)


def test_intersection_line_circle_pick_index():
    # Horizontal line y=0 intersects unit circle at (-1,0) and (1,0)
    sym0 = _compile(
        PointFixed(id="O", x=0, y=0),
        CircleCenterRadius(id="c", center="O", radius=1),
        PointFixed(id="L", x=-2, y=0),
        PointFixed(id="R", x=2, y=0),
        LineThrough(id="l", p="L", q="R"),
        PointIntersection(id="P", obj1="l", obj2="c", pick=PickIndex(k=0)),
    )
    sym1 = _compile(
        PointFixed(id="O", x=0, y=0),
        CircleCenterRadius(id="c", center="O", radius=1),
        PointFixed(id="L", x=-2, y=0),
        PointFixed(id="R", x=2, y=0),
        LineThrough(id="l", p="L", q="R"),
        PointIntersection(id="P", obj1="l", obj2="c", pick=PickIndex(k=1)),
    )
    p0, p1 = sym0["P"], sym1["P"]
    assert p0 != p1
    assert {approx(p0.x, -1) or approx(p0.x, 1), approx(p1.x, -1) or approx(p1.x, 1)}


def test_pick_closest_to():
    sym = _compile(
        PointFixed(id="O", x=0, y=0),
        CircleCenterRadius(id="c", center="O", radius=1),
        PointFixed(id="L", x=-2, y=0),
        PointFixed(id="R", x=2, y=0),
        LineThrough(id="l", p="L", q="R"),
        PointFixed(id="ref", x=2, y=0),  # close to (1,0)
        PointIntersection(id="P", obj1="l", obj2="c", pick=PickClosestTo(p="ref")),
    )
    assert approx(sym["P"].x, 1.0)


def test_pick_on_object():
    # Circle-line intersects at (-1,0) and (1,0); pick the one on the segment [0,2]-[2,0] side
    sym = _compile(
        PointFixed(id="O", x=0, y=0),
        CircleCenterRadius(id="c", center="O", radius=1),
        PointFixed(id="L", x=-2, y=0),
        PointFixed(id="R", x=2, y=0),
        LineThrough(id="l", p="L", q="R"),
        PointFixed(id="segA", x=0, y=0),
        PointFixed(id="segB", x=2, y=0),
        Segment(id="s", a="segA", b="segB"),
        PointIntersection(id="P", obj1="l", obj2="c", pick=PickOnObject(obj="s")),
    )
    # (1,0) lies on segment [0,0]-[2,0]; (-1,0) does not
    assert approx(sym["P"].x, 1.0)


# ---------------------------------------------------------------------------
# 7. LineTangent
# ---------------------------------------------------------------------------

def test_line_tangent():
    sym = _compile(
        PointFixed(id="O", x=0, y=0),
        CircleCenterRadius(id="c", center="O", radius=1),
        PointFixed(id="P", x=3, y=0),
        LineTangent(id="t", point="P", circle="c", pick=PickIndex(k=0)),
    )
    tang = sym["t"]
    assert isinstance(tang, spg.Line)
    assert tang.contains(spg.Point(3, 0))


def test_line_tangent_with_pick_closest_to_selects_correct_tangent():
    """Regression test for a real bug found during pydsl derived-constructions
    spec review: LineTangent's pick handling only understood PickIndex and
    PickUpperOfLine/PickLowerOfLine — PickClosestTo silently fell through to
    `case _: return tangents[0]`, always returning SymPy's arbitrary first
    tangent regardless of what the pick asked for."""
    from geometry_diagrams.ir.ir import PickClosestTo

    sym = _compile(
        PointFixed(id="O", x=0, y=0),
        CircleCenterRadius(id="c", center="O", radius=1),
        PointFixed(id="P", x=3, y=0),
        # Two tangent lines from P=(3,0) to the unit circle at O touch at
        # approximately (1/3, +-2*sqrt(2)/3) ~= (0.333, +-0.943).
        PointFixed(id="Q", x=0, y=5),  # far above -> closest touch point is the +y one
        LineTangent(id="t", point="P", circle="c", pick=PickClosestTo(p="Q")),
    )
    tang = sym["t"]
    touch_points = tang.intersection(sym["c"])
    assert len(touch_points) == 1
    touch = touch_points[0]
    assert float(touch.y.evalf()) > 0, (
        f"expected the tangent touching above the x-axis (closest to Q=(0,5)), "
        f"got touch point {touch}"
    )


# ---------------------------------------------------------------------------
# 8. Error cases
# ---------------------------------------------------------------------------

def test_undefined_ref():
    with pytest.raises(UndefinedRefError):
        _compile(Segment(id="s", a="missing_A", b="missing_B"))


def test_no_intersection_parallel_lines():
    with pytest.raises(IntersectionError):
        _compile(
            PointFixed(id="A", x=0, y=0),
            PointFixed(id="B", x=1, y=0),
            LineThrough(id="l1", p="A", q="B"),
            PointFixed(id="C", x=0, y=1),
            PointFixed(id="D", x=1, y=1),
            LineThrough(id="l2", p="C", q="D"),
            PointIntersection(id="P", obj1="l1", obj2="l2"),
        )


def test_ambiguous_pick_no_rule():
    # With auto-pick heuristic, no PickError is raised; one of the two
    # candidates is returned deterministically via centroid tiebreaker.
    sym = _compile(
        PointFixed(id="O", x=0, y=0),
        CircleCenterRadius(id="c", center="O", radius=1),
        PointFixed(id="L", x=-2, y=0),
        PointFixed(id="R", x=2, y=0),
        LineThrough(id="l", p="L", q="R"),
        PointIntersection(id="P", obj1="l", obj2="c"),  # no pick, uses auto-pick
    )
    P = sym["P"]
    assert isinstance(P, spg.Point)
    assert approx(P.y, 0.0)
    assert abs(abs(float(P.x)) - 1.0) < 1e-9


def test_auto_pick_line_circle_no_pick_rule():
    """With no pick rule and 2 intersection candidates, auto-pick should resolve
    to one candidate without raising PickError."""
    canvas = Canvas(xmin=-5, xmax=5, ymin=-5, ymax=5)
    sym = compile_defs(DiagramIR(
        canvas=canvas,
        define=[
            PointFixed(id="O", x=0, y=0),
            PointFixed(id="R", x=2, y=0),
            CircleCenterPoint(id="c", center="O", through="R"),
            PointFixed(id="P", x=0, y=-3),
            PointFixed(id="Q", x=0, y=3),
            LineThrough(id="l", p="P", q="Q"),
            # No pick rule — should use auto-pick heuristic
            PointIntersection(id="T", obj1="c", obj2="l"),
        ]
    ))
    T = sym["T"]
    # Should be one of (0, 2) or (0, -2)
    assert approx(T.x, 0.0)
    assert abs(abs(float(T.y)) - 2.0) < 1e-9


def test_bad_expr():
    with pytest.raises(ExprEvalError):
        _compile(PointFixed(id="A", x="not_valid!!!@#", y=0))


# ---------------------------------------------------------------------------
# 9. Full scenario round-trips
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("scenario_id,diagram", SCENARIOS, ids=[s for s, _ in SCENARIOS])
def test_scenario_compiles(scenario_id: str, diagram: DiagramIR):
    sym = compile_defs(diagram)
    assert isinstance(sym, dict)
    # sym may have more entries than define when primitives register sub-points
    # (e.g. PolygonExterior registers {id}_v{i} for each vertex)
    assert len(sym) >= len(diagram.define), (
        f"{scenario_id}: expected at least {len(diagram.define)} objects, got {len(sym)}"
    )
    assert all(stmt.id in sym for stmt in diagram.define), (
        f"{scenario_id}: not all define IDs are in sym"
    )


# ---------------------------------------------------------------------------
# 10. PointReflect
# ---------------------------------------------------------------------------

def test_point_reflect_across_point():
    """Reflection of A=(1,2) across O=(3,3) should be (5,4)."""
    sym = _compile(
        PointFixed(id="A", x=1, y=2),
        PointFixed(id="O", x=3, y=3),
        PointReflect(id="A_prime", source="A", across="O"),
    )
    assert approx(sym["A_prime"].x, 5.0)
    assert approx(sym["A_prime"].y, 4.0)


def test_point_reflect_across_line():
    """Reflection of A=(2,0) across the y-axis (x=0) should be (-2,0)."""
    sym = _compile(
        PointFixed(id="A", x=2, y=0),
        PointFixed(id="P", x=0, y=0),
        PointFixed(id="Q", x=0, y=1),
        LineThrough(id="y_axis", p="P", q="Q"),
        PointReflect(id="A_prime", source="A", across="y_axis"),
    )
    assert approx(sym["A_prime"].x, -2.0)
    assert approx(sym["A_prime"].y, 0.0)


def test_point_reflect_across_segment():
    """Reflection across a segment should use the underlying line."""
    sym = _compile(
        PointFixed(id="A", x=0, y=2),
        PointFixed(id="P", x=0, y=0),
        PointFixed(id="Q", x=4, y=0),
        Segment(id="seg", a="P", b="Q"),
        PointReflect(id="A_prime", source="A", across="seg"),
    )
    assert approx(sym["A_prime"].x, 0.0)
    assert approx(sym["A_prime"].y, -2.0)


# ---------------------------------------------------------------------------
# 11. Params
# ---------------------------------------------------------------------------

def test_params_assign():
    diag = DiagramIR(
        params=Params(assign={"a": 3}),
        define=[PointFixed(id="P", x="a", y="a+1")],
    )
    sym = compile_defs(diag)
    assert sym["P"].x == sp.Integer(3)
    assert sym["P"].y == sp.Integer(4)


# ---------------------------------------------------------------------------
# 12. PointOnIntent — constraint-based placement
# ---------------------------------------------------------------------------

def test_point_on_intent_same_side():
    """PointOnIntent with same_side constraint: point on circle must be
    on the same side of the x-axis as reference point ref=(0,1)."""
    canvas = Canvas(xmin=-5, xmax=5, ymin=-5, ymax=5)
    sym = compile_defs(DiagramIR(
        canvas=canvas,
        define=[
            PointFixed(id="O", x=0, y=0),
            PointFixed(id="R", x=2, y=0),
            PointFixed(id="L", x=-2, y=0),
            LineThrough(id="x_axis", p="R", q="L"),
            CircleCenterPoint(id="c", center="O", through="R"),
            PointFixed(id="ref", x=0, y=1),  # above x-axis
            PointOn(id="P", on="c", how=PointOnIntent(constraints=[
                SameSideConstraint(line=["R", "L"], ref="ref"),
            ])),
        ]
    ), rng=Random(1))
    P = sym["P"]
    # P should be on the upper semicircle (y > 0)
    assert float(P.y) > 0


def test_point_on_intent_not_near():
    """PointOnIntent with not_near constraint."""
    canvas = Canvas(xmin=-5, xmax=5, ymin=-5, ymax=5)
    sym = compile_defs(DiagramIR(
        canvas=canvas,
        define=[
            PointFixed(id="A", x=0, y=0),
            PointFixed(id="B", x=4, y=0),
            Segment(id="s", a="A", b="B"),
            PointOn(id="D", on="s", how=PointOnIntent(constraints=[
                NotNearConstraint(point="A", min_dist=1.5),
            ])),
        ]
    ), rng=Random(0))
    D = sym["D"]
    d = math.sqrt(float(D.x)**2 + float(D.y)**2)
    assert d > 1.5


# ---------------------------------------------------------------------------
# 13. Auto-checks
# ---------------------------------------------------------------------------

def test_auto_checks_intersection_contains():
    """Auto-checks for PointIntersection verify containment on both parents."""
    diag = DiagramIR(define=[
        PointFixed(id="A", x=0, y=0),
        PointFixed(id="B", x=4, y=0),
        PointFixed(id="C", x=2, y=-2),
        PointFixed(id="D", x=2, y=2),
        Segment(id="s_AB", a="A", b="B"),
        Segment(id="s_CD", a="C", b="D"),
        PointIntersection(id="I", obj1="s_AB", obj2="s_CD"),
    ])
    sym = compile_defs(diag)
    checks = generate_auto_checks(diag)
    # Should have 2 contains checks (I on s_AB and I on s_CD)
    assert len([c for c in checks if c.kind == "contains"]) == 2
    results = run_auto_checks(diag, sym)
    assert all(r.passed for r in results), [r.message for r in results if not r.passed]


def test_auto_checks_foot_contains():
    """Auto-checks for PointFoot verify foot lies on the target line."""
    diag = DiagramIR(define=[
        PointFixed(id="A", x=0, y=0),
        PointFixed(id="B", x=4, y=0),
        PointFixed(id="C", x=2, y=3),
        LineThrough(id="l_AB", p="A", q="B"),
        PointFoot(id="H", source="C", onto="l_AB"),
    ])
    sym = compile_defs(diag)
    results = run_auto_checks(diag, sym)
    assert all(r.passed for r in results)


# ---------------------------------------------------------------------------
# PolygonExterior
# ---------------------------------------------------------------------------

def _cross_sign_float(ax, ay, bx, by, px, py) -> float:
    """Sign of cross product (b-a) x (p-a)."""
    return (bx - ax) * (py - ay) - (by - ay) * (px - ax)


class TestPolygonExterior:
    """Verify PolygonExterior places the polygon on the exterior side of the edge."""

    def _square_on_edge(self, a, b, ref):
        """Compile a square on edge a-b, exterior to ref point."""
        stmts = [
            PointFixed(id="A", x=a[0], y=a[1]),
            PointFixed(id="B", x=b[0], y=b[1]),
            PointFixed(id="C", x=ref[0], y=ref[1]),
            PolygonExterior(id="sq", a="A", b="B", ref="C", sides=4),
        ]
        return compile_defs(DiagramIR(define=stmts))

    def test_square_returns_polygon(self):
        sym = self._square_on_edge((0, 0), (1, 0), (0.5, 1))
        assert isinstance(sym["sq"], spg.Polygon)

    def test_square_has_four_vertices(self):
        sym = self._square_on_edge((0, 0), (1, 0), (0.5, 1))
        assert len(sym["sq"].vertices) == 4

    def test_sub_points_registered(self):
        sym = self._square_on_edge((0, 0), (1, 0), (0.5, 1))
        for i in range(4):
            assert f"sq_v{i}" in sym, f"sq_v{i} not in sym"
        assert isinstance(sym["sq_v2"], spg.Point)
        assert isinstance(sym["sq_v3"], spg.Point)

    def test_exterior_vertices_opposite_side_from_ref(self):
        """New vertices (v2, v3) must be on opposite side of edge AB from ref C."""
        a, b, ref = (0.0, 0.0), (1.0, 0.0), (0.5, 1.0)
        sym = self._square_on_edge(a, b, ref)
        ax, ay = a
        bx, by = b
        ref_sign = _cross_sign_float(ax, ay, bx, by, ref[0], ref[1])
        for i in (2, 3):
            vx = float(sym[f"sq_v{i}"].x.evalf())
            vy = float(sym[f"sq_v{i}"].y.evalf())
            v_sign = _cross_sign_float(ax, ay, bx, by, vx, vy)
            assert ref_sign * v_sign < 0, f"sq_v{i} is on same side as ref (wrong side)"

    def test_exterior_opposite_winding_ccw(self):
        """Works for CCW-wound triangle: ref below edge."""
        a, b, ref = (0.0, 0.0), (1.0, 0.0), (0.5, -1.0)
        sym = self._square_on_edge(a, b, ref)
        ax, ay = a
        bx, by = b
        ref_sign = _cross_sign_float(ax, ay, bx, by, ref[0], ref[1])
        for i in (2, 3):
            vx = float(sym[f"sq_v{i}"].x.evalf())
            vy = float(sym[f"sq_v{i}"].y.evalf())
            v_sign = _cross_sign_float(ax, ay, bx, by, vx, vy)
            assert ref_sign * v_sign < 0, f"sq_v{i} is on same side as ref (wrong side)"

    def test_pythagorean_all_squares_exterior(self):
        """All three squares on the Pythagorean right triangle are on the exterior."""
        stmts = [
            PointFixed(id="A", x=0, y=3),
            PointFixed(id="B", x=4, y=0),
            PointFixed(id="C", x=0, y=0),
            PolygonExterior(id="sq_AB", a="A", b="B", ref="C", sides=4),
            PolygonExterior(id="sq_AC", a="A", b="C", ref="B", sides=4),
            PolygonExterior(id="sq_BC", a="B", b="C", ref="A", sides=4),
        ]
        sym = compile_defs(DiagramIR(define=stmts))
        for sq_id, (ax, ay), (bx, by), (refx, refy) in [
            ("sq_AB", (0, 3), (4, 0), (0, 0)),
            ("sq_AC", (0, 3), (0, 0), (4, 0)),
            ("sq_BC", (4, 0), (0, 0), (0, 3)),
        ]:
            ref_sign = _cross_sign_float(ax, ay, bx, by, refx, refy)
            for i in (2, 3):
                vx = float(sym[f"{sq_id}_v{i}"].x.evalf())
                vy = float(sym[f"{sq_id}_v{i}"].y.evalf())
                v_sign = _cross_sign_float(ax, ay, bx, by, vx, vy)
                assert ref_sign * v_sign < 0, (
                    f"{sq_id}_v{i} is on same side as ref — square is interior, not exterior"
                )

    def test_ref_on_line_raises(self):
        from geometry_diagrams.ir.errors import IRCompileError
        stmts = [
            PointFixed(id="A", x=0, y=0),
            PointFixed(id="B", x=2, y=0),
            PointFixed(id="C", x=1, y=0),  # C is on line AB
            PolygonExterior(id="sq", a="A", b="B", ref="C", sides=4),
        ]
        with pytest.raises(IRCompileError):
            compile_defs(DiagramIR(define=stmts))

    def test_chained_polygon_exterior_no_circular_dependency(self):
        """Two polygon_exterior ops sharing base vertices must not create a self-loop.

        Regression test: previously the second polygon_exterior overwrote the
        poly_vertex_to_poly entries for its base vertices (D, E), making the
        dependency resolver think sq_DEFG depended on itself.
        """
        stmts = [
            PointFixed(id="A", x=0, y=3),
            PointFixed(id="B", x=0, y=0),
            PointFixed(id="C", x=4, y=0),
            # Square on edge B-C, exterior to A
            PolygonExterior(id="sq_BC", a="B", b="C", ref="A", sides=4),
            # Second square on edge formed by new vertices of sq_BC, exterior to B
            PolygonExterior(
                id="sq_DE",
                a="sq_BC_v2",
                b="sq_BC_v3",
                ref="B",
                sides=4,
            ),
        ]
        sym = compile_defs(DiagramIR(define=stmts))
        assert isinstance(sym["sq_BC"], spg.Polygon)
        assert isinstance(sym["sq_DE"], spg.Polygon)
        # All new vertices from both polygons must be registered
        for name in ("sq_BC_v2", "sq_BC_v3", "sq_DE_v2", "sq_DE_v3"):
            assert name in sym, f"{name} missing from sym"

    def test_chained_polygon_exterior_explicit_vertex_names(self):
        """Chained polygon_exterior with explicit vertex_names (e.g. ['D','E','F','G']).

        Regression test: when vertex_names lists all n vertices including the base
        pair, registering those base names for the second polygon overwrote their
        parent polygon's ownership, causing a spurious self-loop in toposort.
        """
        stmts = [
            PointFixed(id="A", x=0, y=3),
            PointFixed(id="B", x=0, y=0),
            PointFixed(id="C", x=4, y=0),
            # Square with explicit names for all 4 vertices
            PolygonExterior(
                id="sq_CBDE",
                a="C", b="B", ref="A", sides=4,
                vertex_names=["C", "B", "D", "E"],
            ),
            # Second square using D, E as its base — explicit names for all 4
            PolygonExterior(
                id="sq_DEFG",
                a="D", b="E", ref="C", sides=4,
                vertex_names=["D", "E", "F", "G"],
            ),
        ]
        sym = compile_defs(DiagramIR(define=stmts))
        for name in ("D", "E", "F", "G", "sq_CBDE", "sq_DEFG"):
            assert name in sym, f"{name} missing from sym"
        # D and E are outputs of sq_CBDE; they must equal sq_CBDE's vertices[2]/[3]
        cbde_verts = sym["sq_CBDE"].vertices
        assert float(sym["D"].distance(cbde_verts[2]).evalf()) < 1e-9
        assert float(sym["E"].distance(cbde_verts[3]).evalf()) < 1e-9

    def test_sides_less_than_3_raises(self):
        from geometry_diagrams.ir.errors import IRCompileError
        stmts = [
            PointFixed(id="A", x=0, y=0),
            PointFixed(id="B", x=1, y=0),
            PointFixed(id="C", x=0.5, y=1),
            PolygonExterior(id="sq", a="A", b="B", ref="C", sides=2),
        ]
        with pytest.raises(IRCompileError):
            compile_defs(DiagramIR(define=stmts))

    def test_equilateral_triangle_exterior(self):
        """polygon_exterior with sides=3 builds an equilateral triangle exterior to ref."""
        stmts = [
            PointFixed(id="A", x=0, y=0),
            PointFixed(id="B", x=2, y=0),
            PointFixed(id="C", x=1, y=math.sqrt(3)),  # equilateral triangle above edge
            PolygonExterior(id="tri_ext", a="A", b="B", ref="C", sides=3),
        ]
        sym = compile_defs(DiagramIR(define=stmts))
        assert isinstance(sym["tri_ext"], spg.Polygon)
        assert len(sym["tri_ext"].vertices) == 3
        # v2 should be below the x-axis (opposite from C which is above)
        v2y = float(sym["tri_ext_v2"].y.evalf())
        assert v2y < 0, f"Exterior triangle vertex should be below x-axis, got y={v2y}"
        # All edges must be equal length (actually equilateral)
        verts = [(float(sym[f"tri_ext_v{i}"].x.evalf()), float(sym[f"tri_ext_v{i}"].y.evalf())) for i in range(3)]
        edge_lengths = [math.hypot(verts[(i+1)%3][0]-verts[i][0], verts[(i+1)%3][1]-verts[i][1]) for i in range(3)]
        assert abs(edge_lengths[0] - 2.0) < 1e-9, f"Edge 0 length {edge_lengths[0]} != 2"
        assert abs(edge_lengths[1] - edge_lengths[0]) < 1e-9, f"Edges not equal: {edge_lengths}"
        assert abs(edge_lengths[2] - edge_lengths[0]) < 1e-9, f"Edges not equal: {edge_lengths}"

    def test_pentagon_exterior(self):
        """polygon_exterior with sides=5 builds a regular pentagon exterior to ref."""
        stmts = [
            PointFixed(id="A", x=0, y=0),
            PointFixed(id="B", x=2, y=0),
            PointFixed(id="ref", x=1, y=1),  # ref above edge
            PolygonExterior(id="pent", a="A", b="B", ref="ref", sides=5),
        ]
        sym = compile_defs(DiagramIR(define=stmts))
        assert isinstance(sym["pent"], spg.Polygon)
        assert len(sym["pent"].vertices) == 5
        # All sub-points registered
        for i in range(5):
            assert f"pent_v{i}" in sym
        # All edges must be equal length (regular pentagon)
        verts = [(float(sym[f"pent_v{i}"].x.evalf()), float(sym[f"pent_v{i}"].y.evalf())) for i in range(5)]
        edge_len = math.hypot(verts[1][0]-verts[0][0], verts[1][1]-verts[0][1])
        for i in range(1, 5):
            l = math.hypot(verts[(i+1)%5][0]-verts[i][0], verts[(i+1)%5][1]-verts[i][1])
            assert abs(l - edge_len) < 1e-9, f"Pentagon edge {i} length {l} != {edge_len}"
        # Vertices v2..v4 should be below the x-axis (opposite side from ref)
        for i in range(2, 5):
            vy = float(sym[f"pent_v{i}"].y.evalf())
            assert vy < 0, f"pent_v{i} should be below x-axis, got y={vy}"


# ---------------------------------------------------------------------------
# Topological sort and forward reference tests
# ---------------------------------------------------------------------------

class TestToposort:
    def test_forward_reference_resolves(self):
        """compile_defs handles forward references by sorting topologically."""
        # M references A and B, but is listed before them — should still work.
        stmts = [
            PointMidpoint(id="M", p="A", q="B"),
            PointFixed(id="A", x=0, y=0),
            PointFixed(id="B", x=4, y=0),
        ]
        sym = compile_defs(DiagramIR(define=stmts))
        assert approx(float(sym["M"].x), 2.0)
        assert approx(float(sym["M"].y), 0.0)

    def test_correct_order_unchanged(self):
        """Definitions already in correct order compile as before."""
        stmts = [
            PointFixed(id="A", x=0, y=0),
            PointFixed(id="B", x=4, y=0),
            PointMidpoint(id="M", p="A", q="B"),
        ]
        sym = compile_defs(DiagramIR(define=stmts))
        assert approx(float(sym["M"].x), 2.0)

    def test_circular_dependency_raises(self):
        """Circular dependencies raise IRCompileError."""
        # PointReflect A across B, and B across A — direct cycle
        stmts = [
            PointFixed(id="P", x=0, y=0),
            PointReflect(id="A", source="P", across="B"),
            PointReflect(id="B", source="P", across="A"),
        ]
        with pytest.raises(IRCompileError, match="Circular dependency"):
            compile_defs(DiagramIR(define=stmts))

    def test_undefined_id_error(self):
        """Truly undefined IDs (not defined anywhere) still raise UndefinedRefError."""
        stmts = [
            PointMidpoint(id="M", p="A", q="NONEXISTENT"),
            PointFixed(id="A", x=0, y=0),
        ]
        with pytest.raises(UndefinedRefError, match="undefined id 'NONEXISTENT'"):
            compile_defs(DiagramIR(define=stmts))

    def test_forward_reference_error_message(self):
        """When toposort is bypassed (e.g. cycles prevent it), error is descriptive."""
        # This tests the _resolve path — with toposort active this won't normally
        # trigger, but if it does the message should be clear. We verify the
        # undefined-id path still works with a genuinely missing reference.
        stmts = [PointMidpoint(id="M", p="X", q="Y")]
        with pytest.raises(UndefinedRefError):
            compile_defs(DiagramIR(define=stmts))

    def test_reflection_over_bisector_forward_ref(self):
        """Real-world pattern: reflect D over perpendicular bisector 'axis' defined later."""
        # This mirrors what the LLM generates for isosceles trapezoid:
        # D and C defined before 'axis', but axis is listed after them in DSL.
        from geometry_diagrams.ir.ir import LineThrough, LinePerpendicularThrough
        stmts = [
            PointFixed(id="A", x=-2, y=0),
            PointFixed(id="B", x=2, y=0),
            PointFixed(id="D", x=-1, y=2),
            PointReflect(id="C", source="D", across="axis"),   # forward ref to axis
            PointMidpoint(id="M", p="A", q="B"),
            LineThrough(id="__axis_base", p="A", q="B"),
            LinePerpendicularThrough(id="axis", through="M", to_line="__axis_base"),
        ]
        sym = compile_defs(DiagramIR(define=stmts))
        # C should be the mirror of D over the y-axis (perpendicular bisector of AB)
        assert approx(float(sym["C"].x), 1.0)   # mirrored: -1 -> +1
        assert approx(float(sym["C"].y), 2.0)   # y unchanged

    def test_arc_with_rotation_forward_ref(self):
        """Arc defined before its end point (a PointRotate) — topo sort must reorder."""
        from geometry_diagrams.ir.ir import ArcCenterStartEnd
        import math
        stmts = [
            PointFixed(id="O", x=0, y=0),
            PointFixed(id="A", x=1, y=0),
            ArcCenterStartEnd(id="arc1", center="O", start="A", end="B"),  # B not yet defined
            PointRotate(id="B", center="O", source="A", angle=math.pi / 4),
        ]
        sym = compile_defs(DiagramIR(define=stmts))
        assert "arc1" in sym


# ---------------------------------------------------------------------------
# def_references for ArcCenterStartEnd
# ---------------------------------------------------------------------------

def test_def_references_arc_includes_start_end():
    from geometry_diagrams.ir.refs import def_references
    from geometry_diagrams.ir.ir import ArcCenterStartEnd
    refs = def_references(ArcCenterStartEnd(id="arc1", center="O", start="A", end="B"))
    assert refs == {"O", "A", "B"}


def test_compute_dependents_inverts_def_references():
    from geometry_diagrams.ir.refs import compute_dependents

    diagram = DiagramIR(
        define=[
            PointFixed(id="a", x=0.0, y=0.0),
            PointFixed(id="b", x=1.0, y=0.0),
            Segment(id="seg", a="a", b="b"),
        ],
        render=[],
    )
    dependents = compute_dependents(diagram)
    assert dependents["a"] == {"seg"}
    assert dependents["b"] == {"seg"}
    assert dependents["seg"] == set()


def test_downstream_of_is_transitive_closure_including_changed_ids():
    from geometry_diagrams.ir.refs import compute_dependents, downstream_of

    diagram = DiagramIR(
        define=[
            PointFixed(id="a", x=0.0, y=0.0),
            PointFixed(id="b", x=1.0, y=0.0),
            PointFixed(id="c", x=0.5, y=1.0),
            Segment(id="seg", a="a", b="b"),
            PointFoot(id="foot", source="c", onto="seg"),
        ],
        render=[],
    )
    dependents = compute_dependents(diagram)
    downstream = downstream_of(dependents, {"a"})
    assert downstream == {"a", "seg", "foot"}
    # "c" feeds "foot" too, but isn't downstream of "a" — it's a separate input.
    assert "c" not in downstream


# ---------------------------------------------------------------------------
# PolygonOnEdge compilation
# ---------------------------------------------------------------------------

def test_polygon_on_edge_equilateral_triangle_above():
    """Equilateral triangle on AB (ref below) → C above the baseline."""
    from geometry_diagrams.ir.ir import PointFixed, PolygonOnEdge
    defs = [
        PointFixed(id="A", x=0.0, y=0.0),
        PointFixed(id="B", x=5.0, y=0.0),
        PointFixed(id="R", x=2.5, y=-1.0),  # below AB → triangle goes above
        PolygonOnEdge(
            id="tri",
            a="A", b="B", ref="R",
            vertex_names=["A","B","C"],
            side_lengths=[5.0, 5.0],   # BC and CA
            angles=[60.0, 60.0, 60.0],
        ),
    ]
    sym = compile_defs(DiagramIR(define=defs))
    assert "C" in sym
    cy = float(sym["C"].y.evalf())
    assert cy > 0, f"C.y={cy:.4f} should be > 0 (above AB)"
    # |AC| ≈ 5, |BC| ≈ 5
    ac = float(sym["A"].distance(sym["C"]).evalf())
    bc = float(sym["B"].distance(sym["C"]).evalf())
    assert abs(ac - 5.0) < 1e-3, f"|AC|={ac:.6f}"
    assert abs(bc - 5.0) < 1e-3, f"|BC|={bc:.6f}"

def test_polygon_on_edge_ref_flips_side():
    """Flipping ref_point to the other side places the polygon on the other side."""
    from geometry_diagrams.ir.ir import PointFixed, PolygonOnEdge
    defs_ref_below = [
        PointFixed(id="A", x=0.0, y=0.0),
        PointFixed(id="B", x=5.0, y=0.0),
        PointFixed(id="R", x=2.5, y=-1.0),
        PolygonOnEdge(id="tri", a="A", b="B", ref="R",
            vertex_names=["A","B","C"], side_lengths=[5.0, 5.0],
            angles=[60.0, 60.0, 60.0]),
    ]
    defs_ref_above = [
        PointFixed(id="A", x=0.0, y=0.0),
        PointFixed(id="B", x=5.0, y=0.0),
        PointFixed(id="R", x=2.5, y=1.0),  # above AB
        PolygonOnEdge(id="tri", a="A", b="B", ref="R",
            vertex_names=["A","B","C"], side_lengths=[5.0, 5.0],
            angles=[60.0, 60.0, 60.0]),
    ]
    sym_below = compile_defs(DiagramIR(define=defs_ref_below))
    sym_above = compile_defs(DiagramIR(define=defs_ref_above))
    cy_ref_below = float(sym_below["C"].y.evalf())
    cy_ref_above = float(sym_above["C"].y.evalf())
    assert cy_ref_below > 0, f"ref below → C above: cy={cy_ref_below:.4f}"
    assert cy_ref_above < 0, f"ref above → C below: cy={cy_ref_above:.4f}"

def test_polygon_on_edge_claimed_base_length_wrong_raises():
    """Wrong claimed_base_length raises IRCompileError with hint."""
    from geometry_diagrams.ir.ir import PointFixed, PolygonOnEdge
    from geometry_diagrams.ir.errors import IRCompileError
    defs = [
        PointFixed(id="A", x=0.0, y=0.0),
        PointFixed(id="B", x=5.0, y=0.0),
        PointFixed(id="R", x=2.5, y=-1.0),
        PolygonOnEdge(id="tri", a="A", b="B", ref="R",
            vertex_names=["A","B","C"], side_lengths=[5.0, 5.0],
            angles=[60.0, 60.0, 60.0],
            claimed_base_length=4.0),  # wrong: actual |AB|=5
    ]
    with pytest.raises(IRCompileError, match="Omit side_lengths"):
        compile_defs(DiagramIR(define=defs))

def test_polygon_on_edge_parallelogram_correct_shape():
    """Parallelogram anchored to a base edge has correct side lengths."""
    from geometry_diagrams.ir.ir import PointFixed, PolygonOnEdge
    defs = [
        PointFixed(id="A", x=0.0, y=0.0),
        PointFixed(id="B", x=5.0, y=0.0),
        PointFixed(id="R", x=2.5, y=-1.0),
        PolygonOnEdge(id="para", a="A", b="B", ref="R",
            vertex_names=["A","B","C","D"],
            side_lengths=[5.0, 5.0, 5.0],  # BC, CD, DA
            angles=[100.0, 80.0, 100.0, 80.0]),
    ]
    sym = compile_defs(DiagramIR(define=defs))
    assert "C" in sym and "D" in sym
    for p1_id, p2_id, expected in [("A","B",5.0),("B","C",5.0),("C","D",5.0),("D","A",5.0)]:
        d = float(sym[p1_id].distance(sym[p2_id]).evalf())
        assert abs(d - expected) < 1e-3, f"|{p1_id}{p2_id}|={d:.4f}, expected {expected}"


def test_polygon_on_edge_mismatched_lengths_raises():
    """side_lengths/angles shorter than required by vertex_names raise IRCompileError
    instead of a raw IndexError."""
    from geometry_diagrams.ir.ir import PointFixed, PolygonOnEdge
    defs = [
        PointFixed(id="A", x=0.0, y=0.0),
        PointFixed(id="B", x=5.0, y=0.0),
        PointFixed(id="R", x=2.5, y=-1.0),
        PolygonOnEdge(id="tri", a="A", b="B", ref="R",
            vertex_names=["A", "B", "C"], side_lengths=[5.0],  # missing one angle
            angles=[60.0, 60.0]),
    ]
    with pytest.raises(IRCompileError, match="expected"):
        compile_defs(DiagramIR(define=defs))


def test_polygon_on_edge_collapsed_vertex_raises():
    """A 180° interior angle collapses a vertex (SymPy drops collinear vertices);
    this must raise IRCompileError, not a raw IndexError during registration."""
    from geometry_diagrams.ir.ir import PointFixed, PolygonOnEdge
    defs = [
        PointFixed(id="A", x=0.0, y=0.0),
        PointFixed(id="B", x=5.0, y=0.0),
        PointFixed(id="R", x=2.5, y=-1.0),
        PolygonOnEdge(id="quad", a="A", b="B", ref="R",
            vertex_names=["A", "B", "C", "D"], side_lengths=[5.0, 5.0, 5.0],
            angles=[60.0, 60.0, 180.0, 60.0]),
    ]
    with pytest.raises(IRCompileError, match="collapsed|degenerate"):
        compile_defs(DiagramIR(define=defs))


def test_line_parallel_through_wrong_type_raises():
    from geometry_diagrams.ir.ir import PointFixed, CircleCenterRadius, LineParallelThrough
    with pytest.raises(IRCompileError, match="to_line"):
        _compile(
            PointFixed(id="O", x=0, y=0),
            PointFixed(id="P", x=1, y=1),
            CircleCenterRadius(id="c", center="O", radius=3),
            LineParallelThrough(id="L", through="P", to_line="c"),
        )


def test_line_perpendicular_through_wrong_type_raises():
    from geometry_diagrams.ir.ir import PointFixed, CircleCenterRadius, LinePerpendicularThrough
    with pytest.raises(IRCompileError, match="to_line"):
        _compile(
            PointFixed(id="O", x=0, y=0),
            PointFixed(id="P", x=1, y=1),
            CircleCenterRadius(id="c", center="O", radius=3),
            LinePerpendicularThrough(id="L", through="P", to_line="c"),
        )


def test_line_tangent_wrong_type_raises():
    from geometry_diagrams.ir.ir import PointFixed, LineThrough, LineTangent
    with pytest.raises(IRCompileError, match="circle"):
        _compile(
            PointFixed(id="A", x=0, y=0),
            PointFixed(id="B", x=1, y=1),
            PointFixed(id="P", x=5, y=5),
            LineThrough(id="L", p="A", q="B"),
            LineTangent(id="T", point="P", circle="L"),
        )


def test_point_rotate_non_point_center_raises():
    from geometry_diagrams.ir.ir import PointFixed, CircleCenterRadius, PointRotate
    with pytest.raises(IRCompileError, match="center"):
        _compile(
            PointFixed(id="O", x=0, y=0),
            PointFixed(id="P", x=1, y=1),
            CircleCenterRadius(id="c", center="O", radius=3),
            PointRotate(id="P2", center="c", source="P", angle=90),
        )


def test_circle_center_point_zero_radius_raises():
    with pytest.raises(IRCompileError, match="same point"):
        _compile(
            PointFixed(id="O", x=1, y=1),
            PointFixed(id="P", x=1, y=1),
            CircleCenterPoint(id="c", center="O", through="P"),
        )


def test_circle_center_radius_nonpositive_raises():
    with pytest.raises(IRCompileError, match="positive"):
        _compile(
            PointFixed(id="O", x=0, y=0),
            CircleCenterRadius(id="c", center="O", radius=0),
        )


def test_circle_through3_collinear_raises():
    with pytest.raises(IRCompileError, match="collinear"):
        _compile(
            PointFixed(id="A", x=0, y=0),
            PointFixed(id="B", x=1, y=1),
            PointFixed(id="C", x=2, y=2),
            CircleThrough3(id="c", a="A", b="B", c="C"),
        )


def test_triangle_collinear_raises():
    with pytest.raises(IRCompileError, match="degenerate triangle"):
        _compile(
            PointFixed(id="A", x=0, y=0),
            PointFixed(id="B", x=1, y=1),
            PointFixed(id="C", x=2, y=2),
            Triangle(id="tri", a="A", b="B", c="C"),
        )


def test_polygon_collinear_raises():
    with pytest.raises(IRCompileError, match=r"degenerate polygon.*vertex 2 at \(1, 0\)"):
        _compile(
            PointFixed(id="A", x=0, y=0),
            PointFixed(id="B", x=1, y=0),
            PointFixed(id="C", x=2, y=0),
            PointFixed(id="D", x=1, y=1),
            Polygon(id="poly", points=["A", "B", "C", "D"]),
        )


def test_ellipse_center_axes_nonpositive_raises():
    with pytest.raises(IRCompileError, match="positive"):
        _compile(
            PointFixed(id="O", x=0, y=0),
            EllipseCenterAxes(id="e", center="O", hradius=0, vradius=3),
        )


def test_ellipse_center_eccentricity_nonpositive_semimajor_raises():
    with pytest.raises(IRCompileError, match="semi_major"):
        _compile(
            PointFixed(id="O", x=0, y=0),
            EllipseCenterEccentricity(id="e", center="O", semi_major=0, eccentricity=0.5),
        )


def test_pick_between_coincident_endpoints_raises():
    from geometry_diagrams.ir.ir import PickBetween
    with pytest.raises(PickError, match="same point"):
        _compile(
            PointFixed(id="O1", x=0, y=0),
            PointFixed(id="O2", x=3, y=0),
            PointFixed(id="A", x=1, y=0),
            CircleCenterRadius(id="c1", center="O1", radius=2),
            CircleCenterRadius(id="c2", center="O2", radius=2),
            PointIntersection(id="X", obj1="c1", obj2="c2", pick=PickBetween(a="A", b="A")),
        )


def test_sector_ir_kind():
    from geometry_diagrams.ir.ir import SectorCenterStartEnd
    s = SectorCenterStartEnd(id="sec", center="O", start="A", end="B")
    assert s.kind == "sector_center_start_end"
    assert s.reflex is False


def test_sector_ir_reflex_flag():
    from geometry_diagrams.ir.ir import SectorCenterStartEnd
    s = SectorCenterStartEnd(id="sec", center="O", start="A", end="B", reflex=True)
    assert s.reflex is True


def test_sector_compiles_to_sector_wrapper():
    from geometry_diagrams.ir.ir import PointFixed, SectorCenterStartEnd
    from geometry_diagrams.ir.to_sympy import Sector
    sym = _compile(
        PointFixed(id="O", x=0, y=0),
        PointFixed(id="A", x=3, y=0),
        PointFixed(id="B", x=0, y=3),
        SectorCenterStartEnd(id="sec", center="O", start="A", end="B"),
    )
    assert "sec" in sym
    sector = sym["sec"]
    assert isinstance(sector, Sector)
    assert float(sector.radius) == pytest.approx(3.0)
    assert sector.reflex is False


# ---------------------------------------------------------------------------
# Fix 3: LinearEntity ValueError → descriptive IRCompileError
# ---------------------------------------------------------------------------

def test_intersection_circle_and_line_normal():
    """Circle-line intersection with a proper LineThrough produces two points."""
    from geometry_diagrams.ir.ir import PickIndex
    sym = _compile(
        PointFixed(id="O", x=0, y=0),
        PointFixed(id="A", x=3, y=0),
        PointFixed(id="P", x=-1, y=0),
        PointFixed(id="Q", x=1, y=0),
        CircleCenterRadius(id="c", center="O", radius=3),
        LineThrough(id="L", p="P", q="Q"),
        PointIntersection(id="X", obj1="c", obj2="L", pick=PickIndex(k=0)),
    )
    assert "X" in sym
    assert isinstance(sym["X"], spg.Point)


def test_intersection_two_circles_descriptive_error_on_no_points():
    """Two non-intersecting circles raise IntersectionError with meaningful message."""
    from geometry_diagrams.ir.errors import IntersectionError
    with pytest.raises(IntersectionError, match="no intersection"):
        _compile(
            PointFixed(id="O1", x=0, y=0),
            PointFixed(id="O2", x=10, y=0),
            CircleCenterRadius(id="c1", center="O1", radius=1),
            CircleCenterRadius(id="c2", center="O2", radius=1),
            PointIntersection(id="X", obj1="c1", obj2="c2"),
        )


# ---------------------------------------------------------------------------
# Coincident-point guards for LineThrough / Segment / Ray / PointMidpoint
# ---------------------------------------------------------------------------

def test_line_through_coincident_points_raises_ir_compile_error():
    """Two points resolving to the same location raise a catchable IRCompileError,
    not a raw SymPy ValueError."""
    with pytest.raises(IRCompileError, match="same point"):
        _compile(
            PointFixed(id="A", x=1, y=1),
            PointFixed(id="B", x=1, y=1),
            LineThrough(id="L", p="A", q="B"),
        )


def test_segment_coincident_points_raises_ir_compile_error():
    with pytest.raises(IRCompileError, match="same point"):
        _compile(
            PointFixed(id="A", x=2, y=3),
            PointFixed(id="B", x=2, y=3),
            Segment(id="S", a="A", b="B"),
        )


def test_ray_coincident_points_raises_ir_compile_error():
    with pytest.raises(IRCompileError, match="same point"):
        _compile(
            PointFixed(id="A", x=-1, y=0),
            PointFixed(id="B", x=-1, y=0),
            Ray(id="R", a="A", b="B"),
        )


def test_point_midpoint_coincident_points_raises_ir_compile_error():
    with pytest.raises(IRCompileError, match="same point"):
        _compile(
            PointFixed(id="A", x=0, y=0),
            PointFixed(id="B", x=0, y=0),
            PointMidpoint(id="M", p="A", q="B"),
        )


def test_diagram_ir_accepts_pending_angle_pairs():
    from geometry_diagrams.ir.ir import PendingAnglePair
    ir_obj = DiagramIR(
        define=[PointFixed(id="A", x=0, y=0), PointFixed(id="B", x=1, y=0)],
        pending_angle_pairs=[
            PendingAnglePair(
                v1="A", v2="B", relation="corresponding",
                ray_ref_v1="A", ray_ref_v2="B", group="1",
            ),
        ],
    )
    assert len(ir_obj.pending_angle_pairs) == 1
    assert ir_obj.pending_angle_pairs[0].relation == "corresponding"

def test_diagram_ir_pending_angle_pairs_defaults_empty():
    ir_obj = DiagramIR(define=[PointFixed(id="A", x=0, y=0)])
    assert ir_obj.pending_angle_pairs == []


def test_elliptical_arc_compiles_to_marker_with_positive_radii():
    from geometry_diagrams.ir.ir import EllipticalArcCenterStartEnd
    from geometry_diagrams.ir.to_sympy import EllipticalArc

    sym = _compile(
        PointFixed(id="c", x=0, y=0),
        PointFixed(id="s", x=4, y=0),
        PointFixed(id="e", x=0, y=1),
        EllipticalArcCenterStartEnd(id="ea1", center="c", hradius=4, vradius=1, start="s", end="e"),
    )
    obj = sym["ea1"]
    assert isinstance(obj, EllipticalArc)
    assert float(obj.hradius) == 4.0
    assert float(obj.vradius) == 1.0


def test_elliptical_arc_rejects_non_positive_hradius():
    from geometry_diagrams.ir.ir import EllipticalArcCenterStartEnd

    with pytest.raises(IRCompileError, match="hradius and vradius must be positive"):
        _compile(
            PointFixed(id="c", x=0, y=0),
            PointFixed(id="s", x=4, y=0),
            PointFixed(id="e", x=0, y=1),
            EllipticalArcCenterStartEnd(id="ea1", center="c", hradius=0, vradius=1, start="s", end="e"),
        )


def test_elliptical_sector_compiles_to_marker():
    from geometry_diagrams.ir.ir import EllipticalSectorCenterStartEnd
    from geometry_diagrams.ir.to_sympy import EllipticalSector

    sym = _compile(
        PointFixed(id="c", x=0, y=0),
        PointFixed(id="s", x=4, y=0),
        PointFixed(id="e", x=0, y=1),
        EllipticalSectorCenterStartEnd(
            id="es1", center="c", hradius=4, vradius=1, start="s", end="e", reflex=True
        ),
    )
    obj = sym["es1"]
    assert isinstance(obj, EllipticalSector)
    assert obj.reflex is True



# ---------------------------------------------------------------------------
# CircleTangentAt
# ---------------------------------------------------------------------------

class TestCircleTangentAt:
    """A circle of a given radius, tangent to a reference circle at a boundary point."""

    # Reference circle: centre O=(0,0), radius 3; tangency point P=(3,0) on it.
    def _defs(self, **kwargs):
        from geometry_diagrams.ir.ir import CircleTangentAt

        return [
            PointFixed(id="O", x=0, y=0),
            CircleCenterRadius(id="c1", center="O", radius=3),
            PointFixed(id="P", x=3, y=0),
            CircleTangentAt(id="tc", circle="c1", point="P", **kwargs),
        ]

    def _compile_tangent(self, **kwargs):
        return compile_defs(DiagramIR(define=self._defs(**kwargs)))

    def test_external_tangency_places_centre_beyond_the_touch_point(self):
        sym = self._compile_tangent(radius=1)
        circ = sym["tc"]
        assert isinstance(circ, spg.Circle)
        assert approx(circ.radius, 1)
        # centres are r_ref + r_new apart, on the ray O -> P
        assert approx(sym["O"].distance(circ.center), 4)
        assert approx(circ.center.x, 4) and approx(circ.center.y, 0)
        # and the two circles really touch at P
        assert approx(circ.center.distance(sym["P"]), 1)

    def test_internal_tangency_nests_the_smaller_circle_inside(self):
        sym = self._compile_tangent(radius=1, tangency="internal")
        circ = sym["tc"]
        assert approx(circ.radius, 1)
        # centres are |r_ref - r_new| apart
        assert approx(sym["O"].distance(circ.center), 2)
        assert approx(circ.center.x, 2) and approx(circ.center.y, 0)
        assert approx(circ.center.distance(sym["P"]), 1)

    def test_internal_tangency_with_larger_radius_encloses_the_reference(self):
        sym = self._compile_tangent(radius=5, tangency="internal")
        circ = sym["tc"]
        assert approx(circ.radius, 5)
        d = sym["O"].distance(circ.center)
        assert approx(d, 2)  # |r_ref - r_new| = |3 - 5|
        # reference circle lies inside the new one: d + r_ref == r_new
        assert approx(d + 3, 5)
        assert approx(circ.center.x, -2) and approx(circ.center.y, 0)
        assert approx(circ.center.distance(sym["P"]), 5)

    def test_tangency_point_is_off_the_ray_when_it_is_elsewhere_on_the_circle(self):
        """The centre follows the touch point, not the x-axis."""
        from geometry_diagrams.ir.ir import CircleTangentAt

        sym = compile_defs(DiagramIR(define=[
            PointFixed(id="O", x=0, y=0),
            CircleCenterRadius(id="c1", center="O", radius=3),
            PointFixed(id="P", x=0, y=3),
            CircleTangentAt(id="tc", circle="c1", point="P", radius=2),
        ]))
        circ = sym["tc"]
        assert approx(circ.center.x, 0) and approx(circ.center.y, 5)

    def test_symbolic_radius_resolves_through_params(self):
        from geometry_diagrams.ir.ir import CircleTangentAt

        sym = compile_defs(DiagramIR(
            params=Params(assign={"r": 2}),
            define=[
                PointFixed(id="O", x=0, y=0),
                CircleCenterRadius(id="c1", center="O", radius=3),
                PointFixed(id="P", x=3, y=0),
                CircleTangentAt(id="tc", circle="c1", point="P", radius="r/2"),
            ],
        ))
        assert approx(sym["tc"].radius, 1)

    # --- the derived, addressable centre ---

    def test_centre_is_registered_under_the_derived_id(self):
        from geometry_diagrams.ir.ir import tangent_circle_center_id

        sym = self._compile_tangent(radius=1)
        cid = tangent_circle_center_id("tc")
        assert cid in sym, f"{cid} not in sym"
        assert isinstance(sym[cid], spg.Point)
        assert sym[cid] == sym["tc"].center

    def test_later_definition_can_reference_the_derived_centre(self):
        """A forward reference to the derived centre must sort after its owner.

        The referencing statement is deliberately listed BEFORE the
        CircleTangentAt that derives the name, so only the dependency-graph
        substitution can order it correctly.
        """
        from geometry_diagrams.ir.ir import CircleTangentAt

        sym = compile_defs(DiagramIR(define=[
            Segment(id="axis", a="O", b="tc_center"),
            PointFixed(id="O", x=0, y=0),
            CircleCenterRadius(id="c1", center="O", radius=3),
            PointFixed(id="P", x=3, y=0),
            CircleTangentAt(id="tc", circle="c1", point="P", radius=1),
        ]))
        assert isinstance(sym["axis"], spg.Segment)
        assert approx(sym["axis"].length, 4)

    def test_an_explicit_statement_of_the_same_name_wins_over_the_derived_centre(self):
        """A real DefStmt named `tc_center` is not clobbered by the derivation."""
        from geometry_diagrams.ir.ir import CircleTangentAt

        sym = compile_defs(DiagramIR(define=[
            PointFixed(id="O", x=0, y=0),
            CircleCenterRadius(id="c1", center="O", radius=3),
            PointFixed(id="P", x=3, y=0),
            PointFixed(id="tc_center", x=9, y=9),
            CircleTangentAt(id="tc", circle="c1", point="P", radius=1),
        ]))
        assert sym["tc_center"] == spg.Point(9, 9)

    # --- rejections ---

    def test_point_not_on_the_reference_circle_is_rejected(self):
        from geometry_diagrams.ir.ir import CircleTangentAt

        with pytest.raises(IRCompileError, match="not on circle"):
            compile_defs(DiagramIR(define=[
                PointFixed(id="O", x=0, y=0),
                CircleCenterRadius(id="c1", center="O", radius=3),
                PointFixed(id="P", x=2, y=0),  # inside the circle
                CircleTangentAt(id="tc", circle="c1", point="P", radius=1),
            ]))

    def test_point_within_tolerance_of_the_boundary_is_accepted(self):
        from geometry_diagrams.ir.ir import CircleTangentAt

        sym = compile_defs(DiagramIR(define=[
            PointFixed(id="O", x=0, y=0),
            CircleCenterRadius(id="c1", center="O", radius=3),
            PointFixed(id="P", x=3 + 1e-9, y=0),
            CircleTangentAt(id="tc", circle="c1", point="P", radius=1),
        ]))
        assert approx(sym["O"].distance(sym["tc"].center), 4, tol=1e-6)

    def test_elliptical_reference_is_rejected(self):
        from geometry_diagrams.ir.ir import CircleTangentAt

        with pytest.raises(IRCompileError, match="genuine circle"):
            compile_defs(DiagramIR(define=[
                PointFixed(id="O", x=0, y=0),
                EllipseCenterAxes(id="e1", center="O", hradius=4, vradius=2),
                PointFixed(id="P", x=4, y=0),
                CircleTangentAt(id="tc", circle="e1", point="P", radius=1),
            ]))

    def test_internal_tangency_with_the_reference_radius_is_rejected(self):
        from geometry_diagrams.ir.ir import CircleTangentAt

        with pytest.raises(IRCompileError, match="identical"):
            compile_defs(DiagramIR(define=[
                PointFixed(id="O", x=0, y=0),
                CircleCenterRadius(id="c1", center="O", radius=3),
                PointFixed(id="P", x=3, y=0),
                CircleTangentAt(id="tc", circle="c1", point="P", radius=3, tangency="internal"),
            ]))

    def test_external_tangency_with_the_reference_radius_is_allowed(self):
        """Only the internal, identical-circle case is degenerate."""
        sym = self._compile_tangent(radius=3)
        assert approx(sym["O"].distance(sym["tc"].center), 6)

    def test_non_positive_symbolic_radius_is_rejected_at_compile_time(self):
        from geometry_diagrams.ir.ir import CircleTangentAt

        with pytest.raises(IRCompileError, match="radius must be positive"):
            compile_defs(DiagramIR(
                params=Params(assign={"r": 1}),
                define=[
                    PointFixed(id="O", x=0, y=0),
                    CircleCenterRadius(id="c1", center="O", radius=3),
                    PointFixed(id="P", x=3, y=0),
                    CircleTangentAt(id="tc", circle="c1", point="P", radius="r - 1"),
                ],
            ))


# ---------------------------------------------------------------------------
# Arc / sector as an intersection operand
# ---------------------------------------------------------------------------

SQRT2 = math.sqrt(2)
SQRT3 = math.sqrt(3)
# Circle O (radius 2) and circle O2 (center (3,0), radius 2) cross at
# (1.5, +-sqrt(1.75)) -- 41.41 deg / 318.59 deg about O, 138.59 deg / 221.41 deg about O2.
CROSS_Y = math.sqrt(1.75)


def _angle_deg_about(point, cx=0.0, cy=0.0) -> float:
    """Polar angle of `point` about (cx, cy), in [0, 360)."""
    return math.degrees(math.atan2(float(point.y) - cy, float(point.x) - cx)) % 360.0


def _unit_circle_defs():
    """Circle O of radius 2, with its 0 deg / 90 deg boundary points S and E."""
    return [
        PointFixed(id="O", x=0, y=0),
        PointFixed(id="S", x=2, y=0),
        PointFixed(id="E", x=0, y=2),
    ]


class TestArcAsIntersectionOperand:
    """A circular arc/sector intersects like its underlying circle, then the
    raw candidates are filtered to the arc's own angular sweep."""

    def _quarter_arc(self, **kwargs):
        """Minor arc of circle O from (2,0) to (0,2) -- sweep 0 deg .. 90 deg."""
        return [*_unit_circle_defs(), ArcCenterStartEnd(id="arc", center="O", start="S", end="E", **kwargs)]

    def _wide_arc(self):
        """Minor arc of circle O from -60 deg to 60 deg (spans 0 deg)."""
        return [
            PointFixed(id="O", x=0, y=0),
            PointFixed(id="LO", x=1, y=-SQRT3),
            PointFixed(id="HI", x=1, y=SQRT3),
            ArcCenterStartEnd(id="arc", center="O", start="LO", end="HI"),
        ]

    def test_arc_and_line_keeps_only_the_candidate_inside_the_sweep(self):
        """The 45 deg candidate is inside the 0..90 sweep; the 225 deg one is not."""
        sym = _compile(
            *self._quarter_arc(),
            PointFixed(id="P", x=-1, y=-1),
            PointFixed(id="Q", x=1, y=1),
            LineThrough(id="L", p="P", q="Q"),
            PointIntersection(id="X", obj1="arc", obj2="L"),
        )
        assert approx(sym["X"].x, SQRT2, tol=1e-9)
        assert approx(sym["X"].y, SQRT2, tol=1e-9)

    def test_arc_and_segment_with_a_single_candidate_inside_the_sweep(self):
        sym = _compile(
            *self._quarter_arc(),
            PointFixed(id="P", x=0, y=0),
            PointFixed(id="Q", x=3, y=3),
            Segment(id="seg", a="P", b="Q"),
            PointIntersection(id="X", obj1="seg", obj2="arc"),
        )
        assert approx(sym["X"].x, SQRT2, tol=1e-9)

    def test_arc_and_ray_with_a_single_candidate_inside_the_sweep(self):
        sym = _compile(
            *self._quarter_arc(),
            PointFixed(id="P", x=0, y=0),
            PointFixed(id="Q", x=1, y=1),
            Ray(id="r", a="P", b="Q"),
            PointIntersection(id="X", obj1="arc", obj2="r"),
        )
        assert approx(sym["X"].x, SQRT2, tol=1e-9)

    def test_arc_and_circle_keeps_only_the_candidate_inside_the_sweep(self):
        sym = _compile(
            *self._quarter_arc(),
            PointFixed(id="O2", x=3, y=0),
            CircleCenterRadius(id="c2", center="O2", radius=2),
            PointIntersection(id="X", obj1="arc", obj2="c2"),
        )
        assert approx(sym["X"].x, 1.5, tol=1e-9)
        assert approx(sym["X"].y, CROSS_Y, tol=1e-9)

    def test_arc_and_arc_filters_by_both_sweeps(self):
        """Both candidates are inside the first arc's sweep; only one is inside
        the second arc's, so the second operand's sweep decides."""
        sym = _compile(
            *self._wide_arc(),
            PointFixed(id="O2", x=3, y=0),
            PointFixed(id="S2", x=3, y=2),   # 90 deg about O2
            PointFixed(id="E2", x=1, y=0),   # 180 deg about O2
            ArcCenterStartEnd(id="arc2", center="O2", start="S2", end="E2"),
            PointIntersection(id="X", obj1="arc", obj2="arc2"),
        )
        assert approx(sym["X"].x, 1.5, tol=1e-9)
        assert approx(sym["X"].y, CROSS_Y, tol=1e-9)

    def _tangent_circle_defs(self):
        """Circle O2 (center (4,0), radius 2) is externally tangent to circle O
        at exactly one point, (2,0) -- 0 deg about O, 180 deg about O2."""
        return [
            PointFixed(id="O2", x=4, y=0),
            PointFixed(id="T1", x=4, y=2),   # 90 deg about O2
            PointFixed(id="T2", x=4, y=-2),  # 270 deg about O2
        ]

    def test_arc_and_arc_with_zero_raw_candidates_raises(self):
        """Disjoint underlying circles produce no raw candidates at all, so
        neither arc's sweep ever gets consulted."""
        with pytest.raises(IntersectionError, match="no intersection points"):
            _compile(
                *self._quarter_arc(),
                PointFixed(id="FAR", x=10, y=0),
                PointFixed(id="F1", x=11, y=0),
                PointFixed(id="F2", x=10, y=1),
                CircleCenterRadius(id="cfar", center="FAR", radius=1),
                ArcCenterStartEnd(id="arc2", center="FAR", start="F1", end="F2"),
                PointIntersection(id="X", obj1="arc", obj2="arc2"),
            )

    def test_arc_and_arc_with_one_raw_candidate_inside_both_sweeps(self):
        """Tangent underlying circles yield a single raw candidate, (2,0); it
        sits on both sweeps (it's arc's own start point), so it survives."""
        sym = _compile(
            *self._quarter_arc(),
            *self._tangent_circle_defs(),
            ArcCenterStartEnd(id="arc2", center="O2", start="T1", end="T2"),  # 90..270 about O2
            PointIntersection(id="X", obj1="arc", obj2="arc2"),
        )
        assert approx(sym["X"].x, 2.0, tol=1e-9)
        assert approx(sym["X"].y, 0.0, tol=1e-9)

    def test_arc_and_arc_with_one_raw_candidate_outside_a_sweep_raises(self):
        """Same single tangency point, but the first arc now sweeps 90..270
        about O, which excludes the 0 deg candidate."""
        with pytest.raises(IntersectionError, match="sweep"):
            _compile(
                *_unit_circle_defs(),
                PointFixed(id="W", x=0, y=-2),   # 270 deg about O
                ArcCenterStartEnd(id="arc", center="O", start="E", end="W"),  # 90..270 about O
                *self._tangent_circle_defs(),
                ArcCenterStartEnd(id="arc2", center="O2", start="T1", end="T2"),
                PointIntersection(id="X", obj1="arc", obj2="arc2"),
            )

    def test_sector_and_segment_keeps_only_the_candidate_inside_the_sweep(self):
        """The segment spans the whole circle, so it yields TWO raw candidates
        -- 45 deg and 225 deg. Only the first is inside the 0..90 sweep, so
        this genuinely exercises filtering down from two, not a lucky single
        candidate."""
        sym = _compile(
            *_unit_circle_defs(),
            SectorCenterStartEnd(id="sec", center="O", start="S", end="E"),
            PointFixed(id="P", x=-3, y=-3),
            PointFixed(id="Q", x=3, y=3),
            Segment(id="seg", a="P", b="Q"),
            PointIntersection(id="X", obj1="sec", obj2="seg"),
        )
        assert approx(sym["X"].x, SQRT2, tol=1e-9)
        assert approx(sym["X"].y, SQRT2, tol=1e-9)

    def test_sector_and_circle_keeps_only_the_candidate_inside_the_sweep(self):
        sym = _compile(
            *_unit_circle_defs(),
            SectorCenterStartEnd(id="sec", center="O", start="S", end="E"),
            PointFixed(id="O2", x=3, y=0),
            CircleCenterRadius(id="c2", center="O2", radius=2),
            PointIntersection(id="X", obj1="sec", obj2="c2"),
        )
        assert approx(sym["X"].x, 1.5, tol=1e-9)
        assert approx(sym["X"].y, CROSS_Y, tol=1e-9)

    def test_sector_and_sector_filters_by_both_sweeps(self):
        """Sector x sector, the arc x arc case's sector twin: both candidates
        clear the first sector's sweep, the second's picks between them."""
        sym = _compile(
            PointFixed(id="O", x=0, y=0),
            PointFixed(id="LO", x=1, y=-SQRT3),
            PointFixed(id="HI", x=1, y=SQRT3),
            SectorCenterStartEnd(id="sec", center="O", start="LO", end="HI"),
            PointFixed(id="O2", x=3, y=0),
            PointFixed(id="S2", x=3, y=2),   # 90 deg about O2
            PointFixed(id="E2", x=1, y=0),   # 180 deg about O2
            SectorCenterStartEnd(id="sec2", center="O2", start="S2", end="E2"),
            PointIntersection(id="X", obj1="sec", obj2="sec2"),
        )
        assert approx(sym["X"].x, 1.5, tol=1e-9)
        assert approx(sym["X"].y, CROSS_Y, tol=1e-9)

    def test_sector_operand_behaves_like_its_arc(self):
        sym = _compile(
            *_unit_circle_defs(),
            SectorCenterStartEnd(id="sec", center="O", start="S", end="E"),
            PointFixed(id="P", x=-1, y=-1),
            PointFixed(id="Q", x=1, y=1),
            LineThrough(id="L", p="P", q="Q"),
            PointIntersection(id="X", obj1="sec", obj2="L"),
        )
        assert approx(sym["X"].x, SQRT2, tol=1e-9)

    def test_reflex_arc_keeps_the_candidate_in_its_major_sweep(self):
        """The reflex arc from (2,0) to (0,2) sweeps 90 deg .. 360 deg, so it
        keeps the 225 deg candidate rather than the 45 deg one."""
        sym = _compile(
            *self._quarter_arc(reflex=True),
            PointFixed(id="P", x=-1, y=-1),
            PointFixed(id="Q", x=1, y=1),
            LineThrough(id="L", p="P", q="Q"),
            PointIntersection(id="X", obj1="arc", obj2="L"),
        )
        assert approx(sym["X"].x, -SQRT2, tol=1e-9)
        assert approx(sym["X"].y, -SQRT2, tol=1e-9)

    def test_candidate_exactly_on_a_sweep_endpoint_is_included(self):
        """(2,0) is the arc's own start point -- a boundary hit counts as inside."""
        sym = _compile(
            *self._quarter_arc(),
            PointFixed(id="P", x=0, y=0),
            PointFixed(id="Q", x=3, y=0),
            Segment(id="seg", a="P", b="Q"),
            PointIntersection(id="X", obj1="arc", obj2="seg"),
        )
        assert approx(sym["X"].x, 2.0, tol=1e-9)
        assert approx(sym["X"].y, 0.0, tol=1e-9)

    def test_both_candidates_inside_the_sweep_are_kept(self):
        """A vertical line crosses the wide arc twice, at 41.4 deg and 318.6 deg;
        sweep filtering must not drop either one."""
        picked = []
        for k in (0, 1):
            sym = _compile(
                *self._wide_arc(),
                PointFixed(id="P", x=1.5, y=-3),
                PointFixed(id="Q", x=1.5, y=3),
                LineThrough(id="L", p="P", q="Q"),
                PointIntersection(id="X", obj1="arc", obj2="L", pick=PickIndex(k=k)),
            )
            picked.append(sym["X"])
        assert picked[0] != picked[1]
        assert all(approx(p.x, 1.5, tol=1e-9) for p in picked)

    def test_two_arcs_on_the_same_circle_have_no_intersection_points(self):
        """Co-circular arcs overlap rather than crossing -- same treatment as
        two coincident lines: no intersection points at all."""
        with pytest.raises(IntersectionError, match="no intersection points"):
            _compile(
                *_unit_circle_defs(),
                PointFixed(id="W", x=-2, y=0),
                ArcCenterStartEnd(id="arc", center="O", start="S", end="E"),
                ArcCenterStartEnd(id="arc2", center="O", start="E", end="W"),
                PointIntersection(id="X", obj1="arc", obj2="arc2"),
            )

    def test_single_candidate_outside_the_sweep_raises(self):
        with pytest.raises(IntersectionError, match="sweep"):
            _compile(
                *self._quarter_arc(),
                PointFixed(id="P", x=0, y=0),
                PointFixed(id="Q", x=-3, y=-3),
                Segment(id="seg", a="P", b="Q"),
                PointIntersection(id="X", obj1="arc", obj2="seg"),
            )

    def test_both_candidates_outside_the_sweep_raises(self):
        """y = -1 meets circle O at 210 deg and 330 deg, both outside 0..90."""
        with pytest.raises(IntersectionError, match="sweep"):
            _compile(
                *self._quarter_arc(),
                PointFixed(id="P", x=-3, y=-1),
                PointFixed(id="Q", x=3, y=-1),
                LineThrough(id="L", p="P", q="Q"),
                PointIntersection(id="X", obj1="arc", obj2="L"),
            )

    def test_second_operands_sweep_alone_can_reject_every_candidate(self):
        with pytest.raises(IntersectionError, match="sweep"):
            _compile(
                *self._wide_arc(),
                PointFixed(id="O2", x=3, y=0),
                PointFixed(id="S2", x=5, y=0),   # 0 deg about O2
                PointFixed(id="E2", x=3, y=2),   # 90 deg about O2
                ArcCenterStartEnd(id="arc2", center="O2", start="S2", end="E2"),
                PointIntersection(id="X", obj1="arc", obj2="arc2"),
            )

    def test_missed_circles_and_missed_sweep_report_different_messages(self):
        """A model debugging a construction must be able to tell "the circles
        never meet" apart from "they meet, but outside the sweep"."""
        with pytest.raises(IntersectionError) as no_circle_hit:
            _compile(
                *self._quarter_arc(),
                PointFixed(id="FAR", x=10, y=0),
                CircleCenterRadius(id="cfar", center="FAR", radius=1),
                PointIntersection(id="X", obj1="arc", obj2="cfar"),
            )
        with pytest.raises(IntersectionError) as outside_sweep:
            _compile(
                *self._quarter_arc(),
                PointFixed(id="O2", x=-3, y=0),
                CircleCenterRadius(id="c2", center="O2", radius=2),
                PointIntersection(id="X", obj1="arc", obj2="c2"),
            )
        missed = str(no_circle_hit.value)
        outside = str(outside_sweep.value)
        assert missed != outside
        assert "no intersection points" in missed
        assert "sweep" in outside and "sweep" not in missed

    def test_pick_on_object_can_select_a_candidate_by_an_arc(self):
        """Two candidates survive the first arc's sweep; PickOnObject names a
        second arc to choose between them."""
        sym = _compile(
            *self._wide_arc(),
            PointFixed(id="P", x=1.5, y=-3),
            PointFixed(id="Q", x=1.5, y=3),
            LineThrough(id="L", p="P", q="Q"),
            PointFixed(id="O2", x=3, y=0),
            PointFixed(id="S2", x=3, y=2),   # 90 deg about O2
            PointFixed(id="E2", x=1, y=0),   # 180 deg about O2
            ArcCenterStartEnd(id="arc2", center="O2", start="S2", end="E2"),
            PointIntersection(id="X", obj1="arc", obj2="L", pick=PickOnObject(obj="arc2")),
        )
        assert approx(sym["X"].x, 1.5, tol=1e-9)
        assert approx(sym["X"].y, CROSS_Y, tol=1e-9)

    def test_pick_on_object_can_select_a_candidate_by_a_sector(self):
        sym = _compile(
            *self._wide_arc(),
            PointFixed(id="P", x=1.5, y=-3),
            PointFixed(id="Q", x=1.5, y=3),
            LineThrough(id="L", p="P", q="Q"),
            PointFixed(id="O2", x=3, y=0),
            PointFixed(id="S2", x=3, y=-2),  # 270 deg about O2
            PointFixed(id="E2", x=1, y=0),   # 180 deg about O2
            SectorCenterStartEnd(id="sec2", center="O2", start="S2", end="E2"),
            PointIntersection(id="X", obj1="arc", obj2="L", pick=PickOnObject(obj="sec2")),
        )
        assert approx(sym["X"].y, -CROSS_Y, tol=1e-9)

    def test_pick_on_object_respects_the_arcs_sweep(self):
        """Both candidates lie on the pick target's underlying circle, but
        outside the arc it actually draws -- so no candidate qualifies."""
        with pytest.raises(PickError, match="no candidate lies on"):
            _compile(
                *self._wide_arc(),
                PointFixed(id="P", x=1.5, y=-3),
                PointFixed(id="Q", x=1.5, y=3),
                LineThrough(id="L", p="P", q="Q"),
                PointFixed(id="O2", x=3, y=0),
                PointFixed(id="S2", x=5, y=0),   # 0 deg about O2
                PointFixed(id="E2", x=3, y=2),   # 90 deg about O2
                ArcCenterStartEnd(id="arc2", center="O2", start="S2", end="E2"),
                PointIntersection(id="X", obj1="arc", obj2="L", pick=PickOnObject(obj="arc2")),
            )

    # -- elliptical arcs/sectors: x^2/16 + y^2/4 = 1, first quadrant (0 -> 90 deg) --

    def _quarter_ellipse(self, cls):
        return [
            PointFixed(id="O", x=0, y=0),
            PointFixed(id="S", x=4, y=0),
            PointFixed(id="E", x=0, y=2),
            cls(id="ea", center="O", hradius=4, vradius=2, start="S", end="E"),
        ]

    @pytest.mark.parametrize("cls", [EllipticalArcCenterStartEnd, EllipticalSectorCenterStartEnd])
    def test_elliptical_arc_meets_a_line_inside_its_sweep(self, cls):
        # y = x meets the ellipse where x^2/16 + x^2/4 = 1, i.e. at
        # +-(4/sqrt5, 4/sqrt5); only the first-quadrant point is on the arc, so
        # no pick is needed.
        sym = _compile(
            *self._quarter_ellipse(cls),
            PointFixed(id="P", x=-1, y=-1),
            PointFixed(id="Q", x=1, y=1),
            LineThrough(id="L", p="P", q="Q"),
            PointIntersection(id="X", obj1="ea", obj2="L"),
        )
        expected = 4 / math.sqrt(5)
        assert approx(sym["X"].x, expected, 1e-9) and approx(sym["X"].y, expected, 1e-9)

    def test_elliptical_arc_meets_a_circle(self):
        # The r = 3 circle about the origin meets the full ellipse in four
        # points, one per quadrant; only the first-quadrant one is on the arc.
        sym = _compile(
            *self._quarter_ellipse(EllipticalArcCenterStartEnd),
            CircleCenterRadius(id="c", center="O", radius=3),
            PointIntersection(id="X", obj1="ea", obj2="c"),
        )
        x, y = float(sym["X"].x), float(sym["X"].y)
        assert approx(math.hypot(x, y), 3.0, 1e-9)
        assert approx((x / 4) ** 2 + (y / 2) ** 2, 1.0, 1e-9)
        assert x > 0 and y > 0

    def test_elliptical_arc_meets_a_circular_arc(self):
        sym = _compile(
            *self._quarter_ellipse(EllipticalArcCenterStartEnd),
            PointFixed(id="CS", x=3, y=0),
            PointFixed(id="CE", x=0, y=3),
            ArcCenterStartEnd(id="ca", center="O", start="CS", end="CE"),
            PointIntersection(id="X", obj1="ea", obj2="ca"),
        )
        assert approx(math.hypot(float(sym["X"].x), float(sym["X"].y)), 3.0, 1e-9)

    def test_elliptical_arc_with_no_intersection_in_its_sweep_names_the_sweep(self):
        with pytest.raises(IntersectionError, match="sweep"):
            _compile(
                *self._quarter_ellipse(EllipticalArcCenterStartEnd),
                PointFixed(id="P", x=1, y=-1),
                PointFixed(id="Q", x=-1, y=1),
                LineThrough(id="L", p="P", q="Q"),  # y = -x: second and fourth quadrants only
                PointIntersection(id="X", obj1="ea", obj2="L"),
            )

    def test_elliptical_arc_intersection_keeps_both_points_when_both_are_on_the_sweep(self):
        # The vertical line x = 2 meets the ellipse at (2, +-sqrt3). The reflex
        # arc runs 90 -> 360 degrees, so only the lower point is on it.
        sym = _compile(
            PointFixed(id="O", x=0, y=0),
            PointFixed(id="S", x=4, y=0),
            PointFixed(id="E", x=0, y=2),
            EllipticalArcCenterStartEnd(id="ea", center="O", hradius=4, vradius=2, start="S", end="E", reflex=True),
            PointFixed(id="P", x=2, y=-5),
            PointFixed(id="Q", x=2, y=5),
            LineThrough(id="L", p="P", q="Q"),
            PointIntersection(id="X", obj1="ea", obj2="L"),
        )
        assert approx(sym["X"].x, 2.0, 1e-9) and approx(sym["X"].y, -math.sqrt(3), 1e-9)

    @pytest.mark.parametrize("cls", [EllipticalArcCenterStartEnd, EllipticalSectorCenterStartEnd])
    def test_pick_on_object_can_use_an_elliptical_arc_or_sector(self, cls):
        # x = 2 meets the full ellipse at (2, +-sqrt3); the first-quadrant
        # elliptical arc/sector picks the upper point.
        sym = _compile(
            *self._quarter_ellipse(cls),
            EllipseCenterAxes(id="full", center="O", hradius=4, vradius=2),
            PointFixed(id="P", x=2, y=-5),
            PointFixed(id="Q", x=2, y=5),
            LineThrough(id="L", p="P", q="Q"),
            PointIntersection(id="X", obj1="full", obj2="L", pick=PickOnObject(obj="ea")),
        )
        assert approx(sym["X"].x, 2.0, 1e-9) and approx(sym["X"].y, math.sqrt(3), 1e-9)


def test_auto_checks_pass_for_an_arc_arc_intersection():
    """The Contains checks auto-generated for every PointIntersection must hold
    when the operands are arcs -- containment has to understand arcs too."""
    diag = DiagramIR(define=[
        PointFixed(id="O", x=0, y=0),
        PointFixed(id="LO", x=1, y=-SQRT3),
        PointFixed(id="HI", x=1, y=SQRT3),
        ArcCenterStartEnd(id="arc", center="O", start="LO", end="HI"),
        PointFixed(id="O2", x=3, y=0),
        PointFixed(id="S2", x=3, y=2),
        PointFixed(id="E2", x=1, y=0),
        ArcCenterStartEnd(id="arc2", center="O2", start="S2", end="E2"),
        PointIntersection(id="X", obj1="arc", obj2="arc2"),
    ])
    sym = compile_defs(diag)
    results = run_auto_checks(diag, sym)
    assert len(results) == 2
    assert all(r.passed for r in results), [r.message for r in results if not r.passed]


# ---------------------------------------------------------------------------
# ArcBetweenConstraint (PointOnIntent)
# ---------------------------------------------------------------------------

class TestArcBetweenConstraint:
    """A point sampled on a circle can be restricted to one arc's worth of it."""

    def _sample_angles(self, from_xy, to_xy, seeds=range(12)) -> list[float]:
        angles = []
        for seed in seeds:
            sym = compile_defs(DiagramIR(define=[
                PointFixed(id="O", x=0, y=0),
                CircleCenterRadius(id="c", center="O", radius=2),
                PointFixed(id="F", x=from_xy[0], y=from_xy[1]),
                PointFixed(id="T", x=to_xy[0], y=to_xy[1]),
                PointOn(id="P", on="c", how=PointOnIntent(constraints=[
                    ArcBetweenConstraint(from_point="F", to_point="T"),
                ])),
            ]), rng=Random(seed))
            angles.append(_angle_deg_about(sym["P"]))
        return angles

    def test_point_is_restricted_to_the_requested_quarter_of_the_circle(self):
        angles = self._sample_angles((2, 0), (0, 2))  # 0 deg -> 90 deg
        assert all(0.0 <= a <= 90.0 for a in angles), angles

    def test_sweep_runs_counter_clockwise_not_along_the_shorter_arc(self):
        """from=90 deg, to=0 deg means the 270 deg CCW sweep, not the 90 deg one."""
        angles = self._sample_angles((0, 2), (2, 0))  # 90 deg -> 360 deg
        assert all(90.0 <= a <= 360.0 for a in angles), angles

    def test_sweep_wrapping_past_zero_is_handled(self):
        """from=300 deg, to=30 deg spans the 0 deg/360 deg seam."""
        angles = self._sample_angles((1, -SQRT3), (SQRT3, 1))
        assert all(a >= 300.0 or a <= 30.0 for a in angles), angles

    def test_constraint_endpoints_are_dependencies_of_the_point_they_bound(self):
        """The topological sort has to see the constraint's from_point/to_point
        as dependencies. 'F' below is deeper in the DAG than the PointOn is, so
        a sort that only looks at `on=` compiles the PointOn first and blows up
        on a missing symbol."""
        sym = _compile(
            PointFixed(id="O", x=0, y=0),
            CircleCenterRadius(id="c", center="O", radius=2),
            PointFixed(id="T", x=0, y=2),          # 90 deg
            PointFixed(id="Pa", x=-5, y=-1),
            PointFixed(id="Pb", x=5, y=-1),
            PointMidpoint(id="M", p="Pa", q="Pb"),
            PointFixed(id="Pc", x=6, y=0),
            LineThrough(id="L2", p="M", q="Pc"),
            PointIntersection(id="F", obj1="c", obj2="L2", pick=PickIndex(k=0)),
            PointOn(id="P", on="c", how=PointOnIntent(constraints=[
                ArcBetweenConstraint(from_point="F", to_point="T"),
            ])),
        )
        assert approx(sym["P"].distance(sym["O"]), 2.0, tol=1e-9)

    def test_not_near_constraint_refs_are_dependencies_too(self):
        """Same dependency rule, via a different SpatialConstraint member."""
        sym = _compile(
            PointFixed(id="O", x=0, y=0),
            CircleCenterRadius(id="c", center="O", radius=2),
            PointFixed(id="Pa", x=-5, y=0),
            PointFixed(id="Pb", x=5, y=0),
            PointFixed(id="Pc", x=0, y=9),
            PointMidpoint(id="M", p="Pa", q="Pb"),
            LineThrough(id="L2", p="M", q="Pc"),
            PointIntersection(id="R", obj1="c", obj2="L2", pick=PickIndex(k=0)),
            PointOn(id="P", on="c", how=PointOnIntent(constraints=[
                NotNearConstraint(point="R", min_dist=1.0),
            ])),
        )
        assert float(sym["P"].distance(sym["R"]).evalf()) >= 1.0

    def test_same_side_constraint_refs_are_dependencies_too(self):
        """SameSideConstraint is the only member with a LIST-valued id field
        (`line`), so it's the only thing that exercises refs.py's list branch.
        `F`/`G` (the chord's endpoints) and `REF` are all deeper in the DAG
        than the PointOn, so a sort that ignores constraint refs compiles the
        PointOn first and dies on a missing symbol."""
        sym = _compile(
            PointFixed(id="O", x=0, y=0),
            CircleCenterRadius(id="c", center="O", radius=2),
            # The chord y = -1, reached only through a midpoint + a line.
            PointFixed(id="Ca", x=-5, y=-1),
            PointFixed(id="Cb", x=5, y=-1),
            PointMidpoint(id="Cm", p="Ca", q="Cb"),        # (0, -1)
            PointFixed(id="Cc", x=6, y=-1),
            LineThrough(id="chord", p="Cm", q="Cc"),
            PointIntersection(id="F", obj1="c", obj2="chord", pick=PickIndex(k=0)),
            PointIntersection(id="G", obj1="c", obj2="chord", pick=PickIndex(k=1)),
            # A reference point above that chord, also several hops deep.
            PointFixed(id="Ua", x=0, y=16),
            PointFixed(id="Ub", x=0, y=4),
            PointMidpoint(id="U1", p="Ua", q="Ub"),        # (0, 10)
            PointMidpoint(id="U2", p="U1", q="Ub"),        # (0, 7)
            PointMidpoint(id="REF", p="U2", q="Ub"),       # (0, 5.5)
            PointOn(id="P", on="c", how=PointOnIntent(constraints=[
                SameSideConstraint(line=["F", "G"], ref="REF"),
            ])),
        )
        assert approx(sym["P"].distance(sym["O"]), 2.0, tol=1e-9)
        assert float(sym["P"].y.evalf()) > -1.0   # same side of the chord as REF


def test_sweep_membership_treats_both_endpoints_as_inside():
    """The one angular tolerance shared by the intersection filter (to_sympy)
    and the containment check (checks.py), so the two agree at a boundary."""
    from geometry_diagrams.ir.to_sympy import SWEEP_TOL_DEG, angle_within_sweep

    slack = SWEEP_TOL_DEG / 2
    assert angle_within_sweep(0.0, 0.0, 90.0)
    assert angle_within_sweep(90.0, 0.0, 90.0)
    assert angle_within_sweep(-slack, 0.0, 90.0)        # a hair before the start
    assert angle_within_sweep(90.0 + slack, 0.0, 90.0)  # a hair past the end
    assert not angle_within_sweep(90.1, 0.0, 90.0)
    assert not angle_within_sweep(359.9, 0.0, 90.0)
    # A sweep unwrapped past 360 deg (e.g. a reflex arc from 300 deg to 420 deg)
    assert angle_within_sweep(30.0, 300.0, 420.0)
    assert not angle_within_sweep(90.0, 300.0, 420.0)


# ---------------------------------------------------------------------------
# Expression fields contribute dependency edges
# ---------------------------------------------------------------------------

def test_expression_reference_to_later_generation_def_compiles():
    from geometry_diagrams.ir.ir import PointMidpoint
    sym = _compile(
        PointFixed(id="A", x=0, y=0),
        PointFixed(id="B", x=8, y=0),
        PointFixed(id="C", x=1, y=1),
        PointMidpoint(id="M1", p="A", q="B"),
        CircleCenterRadius(id="c1", center="C", radius="length(A, M2)"),
        PointMidpoint(id="M2", p="A", q="M1"),
    )
    assert approx(sym["c1"].radius, 2.0)


def test_expression_reference_cycle_is_reported():
    with pytest.raises(IRCompileError, match="Circular"):
        _compile(
            PointFixed(id="O", x=0, y=0),
            PointFixed(id="P", x="radius(c)", y=0),
            CircleCenterRadius(id="c", center="P", radius=1),
        )


def test_def_references_expression_names_exclude_functions():
    from geometry_diagrams.ir.refs import def_references
    refs = def_references(PointFixed(id="A", x="radius(c) + r * pi", y=0))
    assert refs == {"c", "r", "pi"}


def test_radians_degrees_convert_angle_function_for_point_rotate():
    sym = _compile(
        PointFixed(id="O", x=0, y=0),
        PointFixed(id="A", x=1, y=0),
        PointFixed(id="B", x=0, y=1),
        PointRotate(id="R", center="O", source="A", angle="radians(angle(A, O, B))"),
    )
    assert approx(sym["R"].x, 0.0)
    assert approx(sym["R"].y, 1.0)
    assert approx(_compile(PointFixed(id="D", x="degrees(pi)", y=0))["D"].x, 180.0)


# ---------------------------------------------------------------------------
# length()/radius() stay exact so tangent-by-construction intersects cleanly
# ---------------------------------------------------------------------------

def _one_decimal_cases(n, seed):
    rng = Random(seed)
    for _ in range(n):
        x, y = round(rng.uniform(1, 9), 1), round(rng.uniform(1, 9), 1)
        r1 = round(rng.uniform(0.5, 2.5), 1)
        yield x, y, r1


def test_circle_circle_tangent_via_length_expression_intersects():
    from geometry_diagrams.ir.ir import PointIntersection
    for x, y, r1 in _one_decimal_cases(40, seed=7):
        sym = _compile(
            PointFixed(id="A", x=0, y=0),
            PointFixed(id="B", x=x, y=y),
            CircleCenterRadius(id="c1", center="A", radius=r1),
            CircleCenterRadius(id="c2", center="B", radius=f"length(A, B) - {r1}"),
            PointIntersection(id="T", obj1="c1", obj2="c2"),
        )
        assert approx(sym["T"].distance(sym["A"]), r1, 1e-9)


def test_line_circle_tangent_via_radius_expression_intersects():
    from geometry_diagrams.ir.ir import PointFoot, PointIntersection, LineThrough
    for x, y, _ in _one_decimal_cases(40, seed=11):
        sym = _compile(
            PointFixed(id="O", x=0, y=0),
            PointFixed(id="P", x=x, y=y),
            PointFixed(id="Q", x=y, y=-x),
            LineThrough(id="l", p="P", q="Q"),
            PointFoot(id="F", source="O", onto="l"),
            CircleCenterRadius(id="c", center="O", radius="length(O, F)"),
            PointIntersection(id="T", obj1="l", obj2="c"),
        )
        assert approx(sym["T"].distance(sym["F"]), 0.0, 1e-9)


def test_exact_non_algebraic_expression_result_is_numeric():
    sym = _compile(PointFixed(id="A", x="5*sin(pi/7)", y="asin(3/10)"))
    assert not sym["A"].x.has(sp.sin) and not sym["A"].y.has(sp.asin)


# ---------------------------------------------------------------------------
# point_on over arcs / sectors / elliptical arcs, and expression-valued t
# ---------------------------------------------------------------------------
# On an arc-like object t is the FRACTION of the sweep: 0 = start, 1 = end
# (like a segment), not a radian angle (as on a full circle).

def _quarter_arc_base():
    return [
        PointFixed(id="O", x=0, y=0),
        PointFixed(id="A", x=3, y=0),
        PointFixed(id="B", x=0, y=3),
    ]


@pytest.mark.parametrize("kind", [ArcCenterStartEnd, SectorCenterStartEnd])
@pytest.mark.parametrize("t,expected", [
    (0.0, (3.0, 0.0)),
    (1.0, (0.0, 3.0)),
    (0.5, (3 * math.cos(math.pi / 4), 3 * math.sin(math.pi / 4))),
])
def test_point_on_arc_param_is_sweep_fraction(kind, t, expected):
    sym = _compile(
        *_quarter_arc_base(),
        kind(id="a", center="O", start="A", end="B"),
        PointOn(id="P", on="a", how=PointOnParam(t=t)),
    )
    assert approx(sym["P"].x, expected[0], 1e-6)
    assert approx(sym["P"].y, expected[1], 1e-6)


def test_point_on_reflex_arc_follows_the_drawn_sweep():
    # reflex A->B around O is the 270 degree arc running from B (90 deg) ccw
    # to A (360 deg), so its midpoint is at 225 degrees.
    sym = _compile(
        *_quarter_arc_base(),
        ArcCenterStartEnd(id="a", center="O", start="A", end="B", reflex=True),
        PointOn(id="P", on="a", how=PointOnParam(t=0.5)),
    )
    # sweep is 90 -> 360 deg, midpoint 225 deg
    assert approx(sym["P"].x, 3 * math.cos(math.radians(225)), 1e-6)
    assert approx(sym["P"].y, 3 * math.sin(math.radians(225)), 1e-6)


def test_point_on_arc_lies_on_its_circle_and_sweep():
    sym = _compile(
        *_quarter_arc_base(),
        ArcCenterStartEnd(id="a", center="O", start="A", end="B"),
        PointOn(id="P", on="a", how=PointOnParam(t=0.3)),
    )
    assert approx(sym["P"].distance(sym["O"]), 3.0, 1e-9)


@pytest.mark.parametrize("t,deg", [(-0.5, -45.0), (1.5, 135.0), (-1.0, -90.0), (5.0, 450.0)])
def test_point_on_arc_param_outside_the_sweep_continues_along_the_circle(t, deg):
    # Like a segment's t > 1, t outside [0, 1] runs on past the end points: the
    # point is on the arc's circle but no longer on the drawn arc.
    sym = _compile(
        *_quarter_arc_base(),
        ArcCenterStartEnd(id="a", center="O", start="A", end="B"),
        PointOn(id="P", on="a", how=PointOnParam(t=t)),
    )
    assert approx(sym["P"].x, 3 * math.cos(math.radians(deg)), 1e-6)
    assert approx(sym["P"].y, 3 * math.sin(math.radians(deg)), 1e-6)


def test_point_on_elliptical_arc_param_outside_the_sweep_stays_on_the_ellipse():
    sym = _compile(
        PointFixed(id="O", x=0, y=0), PointFixed(id="A", x=4, y=0), PointFixed(id="B", x=0, y=2),
        EllipticalArcCenterStartEnd(id="a", center="O", hradius=4, vradius=2, start="A", end="B"),
        PointOn(id="P", on="a", how=PointOnParam(t=1.5)),
    )
    x, y = float(sym["P"].x), float(sym["P"].y)
    assert approx((x / 4) ** 2 + (y / 2) ** 2, 1.0, 1e-9)
    assert x < 0 < y  # 135 degrees of parametric angle: second quadrant


@pytest.mark.parametrize("kind", [EllipticalArcCenterStartEnd, EllipticalSectorCenterStartEnd])
def test_point_on_elliptical_arc_param(kind):
    base = [
        PointFixed(id="O", x=0, y=0),
        PointFixed(id="A", x=4, y=0),
        PointFixed(id="B", x=0, y=2),
    ]
    stmt = kind(id="a", center="O", hradius=4, vradius=2, start="A", end="B")
    s0 = _compile(*base, stmt, PointOn(id="P", on="a", how=PointOnParam(t=0.0)))
    s1 = _compile(*base, stmt, PointOn(id="P", on="a", how=PointOnParam(t=1.0)))
    sh = _compile(*base, stmt, PointOn(id="P", on="a", how=PointOnParam(t=0.5)))
    assert (approx(s0["P"].x, 4) and approx(s0["P"].y, 0))
    assert (approx(s1["P"].x, 0, 1e-9) and approx(s1["P"].y, 2))
    # parametric-angle midpoint: (4 cos 45, 2 sin 45), on the ellipse
    x, y = float(sh["P"].x), float(sh["P"].y)
    assert approx((x / 4) ** 2 + (y / 2) ** 2, 1.0, 1e-9)
    assert x > 0 and y > 0


def test_point_on_arc_random_is_deterministic_and_in_sweep():
    stmts = [
        *_quarter_arc_base(),
        ArcCenterStartEnd(id="a", center="O", start="A", end="B"),
        PointOn(id="P", on="a", how=PointOnRandom()),
    ]
    p1 = compile_defs(DiagramIR(define=list(stmts)), rng=Random(7))["P"]
    p2 = compile_defs(DiagramIR(define=list(stmts)), rng=Random(7))["P"]
    assert p1 == p2
    assert float(p1.x) >= -1e-9 and float(p1.y) >= -1e-9  # first quadrant


def test_point_on_arc_intent_stays_in_sweep():
    sym = _compile(
        *_quarter_arc_base(),
        ArcCenterStartEnd(id="a", center="O", start="A", end="B"),
        PointOn(id="P", on="a", how=PointOnIntent(constraints=[
            NotNearConstraint(point="A", min_dist=1.0),
        ])),
    )
    assert float(sym["P"].x) >= -1e-9 and float(sym["P"].y) >= -1e-9
    assert float(sym["P"].distance(sym["A"])) >= 1.0


def test_invert_param_round_trips_on_arcs():
    from geometry_diagrams.ir.to_sympy import _eval_param, _invert_param
    sym = _compile(
        *_quarter_arc_base(),
        ArcCenterStartEnd(id="a", center="O", start="A", end="B", reflex=True),
        EllipticalArcCenterStartEnd(id="e", center="O", hradius=4, vradius=2, start="A", end="B"),
    )
    for oid in ("a", "e"):
        for t in (-0.1, 0.0, 0.25, 0.7, 1.0, 1.1):  # beyond-the-ends values stay within the gap's half-width
            pt = _eval_param(sym[oid], t, "P")
            back = _invert_param(sym[oid], float(pt.x), float(pt.y), "P")
            assert approx(back, t, 1e-9), (oid, t, back)


def test_point_on_param_accepts_expression_string():
    sym = _compile(
        PointFixed(id="O", x=0, y=0),
        CircleCenterRadius(id="c", center="O", radius=3),
        PointOn(id="P", on="c", how=PointOnParam(t="pi/2")),
    )
    assert approx(sym["P"].x, 0.0, 1e-9)
    assert approx(sym["P"].y, 3.0, 1e-9)


def test_point_on_param_expression_can_reference_geometry_and_orders_deps():
    # t reads length(A, B): the dependency must be sorted before the point_on
    # even though P is listed first.
    diag = DiagramIR(define=[
        PointOn(id="P", on="s", how=PointOnParam(t="length(A, B) / 8")),
        PointFixed(id="A", x=0, y=0),
        PointFixed(id="B", x=4, y=0),
        Segment(id="s", a="A", b="B"),
    ])
    sym = compile_defs(diag)
    assert approx(sym["P"].x, 2.0, 1e-9)


def test_point_on_param_expression_on_arc():
    sym = _compile(
        *_quarter_arc_base(),
        ArcCenterStartEnd(id="a", center="O", start="A", end="B"),
        PointOn(id="P", on="a", how=PointOnParam(t="1/2")),
    )
    assert approx(sym["P"].x, 3 * math.cos(math.pi / 4), 1e-6)


# ---------------------------------------------------------------------------
# line_tangent onto arcs / sectors / elliptical arcs
# ---------------------------------------------------------------------------
# The tangent touches the arc's own curve: tangent lines whose touch point lies
# outside the drawn sweep are dropped before the pick rule runs.

def _touch(sym, line_id, curve):
    """The single point where a tangent line meets the full underlying curve."""
    pts = sym[line_id].intersection(curve)
    assert len(pts) == 1
    return pts[0]


@pytest.mark.parametrize("kind", [ArcCenterStartEnd, SectorCenterStartEnd])
def test_line_tangent_to_arc_keeps_only_the_touch_point_inside_the_sweep(kind):
    # Tangents from (6, 0) to the r=3 circle touch at polar angles +-60 degrees;
    # only the +60 one is on the first-quadrant arc, so no pick is needed.
    sym = _compile(
        *_quarter_arc_base(),
        PointFixed(id="X", x=6, y=0),
        kind(id="a", center="O", start="A", end="B"),
        LineTangent(id="t", point="X", circle="a"),
    )
    assert isinstance(sym["t"], spg.Line)
    assert sym["t"].contains(spg.Point(6, 0))
    tp = _touch(sym, "t", spg.Circle(spg.Point(0, 0), 3))
    assert approx(tp.x, 1.5, 1e-9) and approx(tp.y, 3 * math.sqrt(3) / 2, 1e-9)


def test_line_tangent_to_reflex_arc_with_two_touch_points_needs_a_pick():
    base = [
        *_quarter_arc_base(),
        PointFixed(id="X", x=6, y=0),
        ArcCenterStartEnd(id="a", center="O", start="A", end="B", reflex=True),
    ]
    # reflex A->B runs 90 -> 360 degrees: the +60 touch point is in the missing
    # quarter, the -60 (= 300) one is on the arc.
    sym = _compile(*base, LineTangent(id="t", point="X", circle="a"))
    tp = _touch(sym, "t", spg.Circle(spg.Point(0, 0), 3))
    assert approx(tp.y, -3 * math.sqrt(3) / 2, 1e-9)


def test_line_tangent_to_arc_with_several_candidates_still_applies_the_pick():
    # Start the arc at 270 so that both +-60 degree touch points are inside it.
    base = [
        PointFixed(id="O", x=0, y=0),
        PointFixed(id="A", x=0, y=-3),
        PointFixed(id="B", x=-3, y=0),
        PointFixed(id="X", x=6, y=0),
        ArcCenterStartEnd(id="a", center="O", start="A", end="B", reflex=True),
    ]
    with pytest.raises(PickError, match="ambiguous"):
        _compile(*base, LineTangent(id="t", point="X", circle="a"))
    sym = _compile(*base, LineTangent(id="t", point="X", circle="a", pick=PickIndex(k=1)))
    assert sym["t"].contains(spg.Point(6, 0))


def test_line_tangent_to_arc_with_no_touch_point_in_the_sweep_raises():
    with pytest.raises(IntersectionError, match="sweep"):
        _compile(
            *_quarter_arc_base(),
            PointFixed(id="X", x=-6, y=0),  # touch points at 120 and 240 degrees
            ArcCenterStartEnd(id="a", center="O", start="A", end="B"),
            LineTangent(id="t", point="X", circle="a"),
        )


@pytest.mark.parametrize("kind", [EllipticalArcCenterStartEnd, EllipticalSectorCenterStartEnd])
def test_line_tangent_to_elliptical_arc(kind):
    # Tangents from (8, 0) to x^2/16 + y^2/4 = 1 touch at (2, +-sqrt(3)); only the
    # upper one is on the first-quadrant arc.
    sym = _compile(
        PointFixed(id="O", x=0, y=0),
        PointFixed(id="A", x=4, y=0),
        PointFixed(id="B", x=0, y=2),
        PointFixed(id="X", x=8, y=0),
        kind(id="a", center="O", hradius=4, vradius=2, start="A", end="B"),
        LineTangent(id="t", point="X", circle="a"),
    )
    assert sym["t"].contains(spg.Point(8, 0))
    tp = _touch(sym, "t", spg.Ellipse(spg.Point(0, 0), 4, 2))
    assert approx(tp.x, 2.0, 1e-9) and approx(tp.y, math.sqrt(3), 1e-9)


def test_line_tangent_pick_closest_to_works_on_a_float_radius_ellipse():
    # With float radii SymPy's tangent_line.intersection(ellipse) returns no
    # point, which used to make every touch-point pick fail on such an ellipse.
    from geometry_diagrams.ir.ir import PickClosestTo
    sym = _compile(
        PointFixed(id="O", x=0, y=0),
        EllipseCenterAxes(id="e", center="O", hradius=4.0, vradius=2.0),
        PointFixed(id="X", x=8, y=0),
        PointFixed(id="Q", x=0, y=9),  # nearer the upper touch point (2, sqrt 3)
        LineTangent(id="t", point="X", circle="e", pick=PickClosestTo(p="Q")),
    )
    line = sym["t"]
    assert line.contains(spg.Point(8, 0)) or float(line.distance(spg.Point(8, 0))) < 1e-9
    # slope of the tangent through (8,0) and (2, +sqrt3) is negative
    a, b, _ = (float(v) for v in line.coefficients)
    assert a * b > 0  # a*x + b*y + c = 0 with slope -a/b < 0


# ---------------------------------------------------------------------------
# A PointId-typed field that names a non-point is a clean IRCompileError
# ---------------------------------------------------------------------------

def _non_point_base():
    return [
        PointFixed(id="O", x=0, y=0),
        PointFixed(id="A", x=3, y=0),
        PointFixed(id="B", x=0, y=3),
        LineThrough(id="L", p="O", q="A"),
        CircleCenterRadius(id="c", center="O", radius=2),
        ArcCenterStartEnd(id="arc", center="O", start="A", end="B"),
    ]


@pytest.mark.parametrize("stmt,field", [
    (PointRotate(id="Z", center="O", source="arc", angle=1), "source"),
    (PointRotate(id="Z", center="O", source="L", angle=1), "source"),  # used to return a rotated Line
    (PointRotate(id="Z", center="arc", source="A", angle=1), "center"),
    (PointDilate(id="Z", center="O", source="arc", ratio=2), "source"),
    (PointDilate(id="Z", center="O", source="c", ratio=2), "source"),
    (PointReflect(id="Z", source="arc", across="L"), "source"),
    (PointReflect(id="Z", source="L", across="O"), "source"),
    (PointMidpoint(id="Z", p="arc", q="A"), "p"),
    (PointMidpoint(id="Z", p="A", q="L"), "q"),
    (PointBetween(id="Z", a="arc", b="A"), "a"),
    (PointFoot(id="Z", source="c", onto="L"), "source"),
    (LineThrough(id="Z", p="arc", q="A"), "p"),
    (Segment(id="Z", a="arc", b="A"), "a"),
    (CircleCenterPoint(id="Z", center="arc", through="A"), "center"),
    (CircleCenterRadius(id="Z", center="arc", radius=1), "center"),
    (ArcCenterStartEnd(id="Z", center="arc", start="A", end="B"), "center"),
    (ArcCenterStartEnd(id="Z", center="O", start="L", end="B"), "start"),
])
def test_point_field_naming_a_non_point_is_a_clean_compile_error(stmt, field):
    with pytest.raises(IRCompileError, match=rf"{stmt.kind}: '{field}' must be a point, got"):
        _compile(*_non_point_base(), stmt)


def test_non_point_error_names_the_offending_id_and_type():
    with pytest.raises(IRCompileError, match=r"'arc'.*Arc|Arc.*'arc'"):
        _compile(*_non_point_base(), PointDilate(id="Z", center="O", source="arc", ratio=2))


def test_point_field_check_leaves_undefined_refs_to_the_usual_error():
    with pytest.raises(UndefinedRefError):
        _compile(PointFixed(id="O", x=0, y=0), PointDilate(id="Z", center="O", source="nope", ratio=2))


def test_optional_point_field_may_be_absent_or_a_point():
    # ArcCenterStartEnd.bulge_toward is Optional[PointId]
    base = _non_point_base() + [PointFixed(id="P", x=2, y=2)]
    _compile(*base, ArcCenterStartEnd(id="Z", center="O", start="A", end="B", bulge_toward="P"))
    with pytest.raises(IRCompileError, match="bulge_toward"):
        _compile(*base, ArcCenterStartEnd(id="Z", center="O", start="A", end="B", bulge_toward="L"))


@pytest.mark.parametrize("hr,vr", [(4, 2), (4.0, 2.0), (4.13, 2.07)])
def test_auto_checks_pass_for_an_elliptical_arc_intersection(hr, vr):
    """The Contains checks auto-generated for a PointIntersection must hold when
    an operand is an elliptical arc, with integer or float radii."""
    diag = DiagramIR(define=[
        PointFixed(id="O", x=0, y=0),
        PointFixed(id="S", x=hr, y=0),
        PointFixed(id="E", x=0, y=vr),
        EllipticalArcCenterStartEnd(id="ea", center="O", hradius=hr, vradius=vr, start="S", end="E"),
        PointFixed(id="P", x=-1, y=-1),
        PointFixed(id="Q", x=1, y=1),
        LineThrough(id="L", p="P", q="Q"),
        PointIntersection(id="X", obj1="ea", obj2="L"),
    ])
    results = run_auto_checks(diag, compile_defs(diag))
    assert results and all(r.passed for r in results), [r.message for r in results if not r.passed]
