# tests/test_recipe_lower.py
"""Tests for the RecipeDSL → DiagramIR lowering pass.

Tests verify DiagramIR structure: definition kinds, count, field values.
No SymPy or rendering required.
"""
import math
import pytest
from geometry_diagrams.recipe.dsl import (
    RecipeDSL, DSLAnnotations,
    TriangleOp, AltitudeOp, CircumcircleOp, IncircleOp,
    PerpendicularBisectorOp, AngleBisectorOp, CentroidOp, MedianOp,
    PolygonExteriorOp, MidpointOp, PerpendicularOp, ParallelOp,
    LineThroughOp, SegmentOp, IntersectionOp, CircleOp, CanvasOp,
    PolygonOp, PointOp, ReflectionOp, RotationOp, PointOnSegmentOp,
    RegularPolygonOp, PointAlongOp, ExtendSegmentOp, PointExternalOp,
    PointFootOp, CircleThrough3Op, TangentLineOp, RectangleOp,
)
from geometry_diagrams.ir.ir import Contains
from geometry_diagrams.recipe.lower import lower_to_ir, LoweringError
from geometry_diagrams.ir.ir import (
    DiagramIR, PointFixed, PointMidpoint, PointFoot, PointTriangleCenter,
    LineThrough, LinePerpendicularThrough, LineParallelThrough,
    LineAngleBisector, CircleCenterPoint, CircleCenterRadius,
    Triangle, Polygon, PolygonExterior, Segment, Ray,
    PointRotate, PointReflect, PointBetween, PointIntersection,
    Draw, DrawPoints, LabelPoint, MarkRightAngles,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _dsl(construction, annotations=None, mode="abstract", checks=None):
    ops = []
    for item in construction:
        if hasattr(item, "op"):
            ops.append(item)
        else:
            ops.append(item)
    ann = annotations or DSLAnnotations(auto_draw_all=False, auto_label_points=False)
    return RecipeDSL(mode=mode, construction=construction, annotations=ann, checks=checks or [])


def _kinds(ir: DiagramIR) -> list[str]:
    return [d.kind for d in ir.define]


def _ids(ir: DiagramIR) -> list[str]:
    return [d.id for d in ir.define]


# ---------------------------------------------------------------------------
# Foundation: triangle
# ---------------------------------------------------------------------------

def test_triangle_lowering_emits_three_point_fixed_and_triangle():
    dsl = _dsl([TriangleOp(id="T", vertices=["A","B","C"],
                            spec={"angle_A": 60, "angle_B": 60, "side_AB": 3})])
    ir = lower_to_ir(dsl)
    kinds = _kinds(ir)
    assert kinds.count("point_fixed") == 3
    assert kinds.count("triangle") == 1
    ids_ = _ids(ir)
    assert "A" in ids_
    assert "B" in ids_
    assert "C" in ids_
    assert "T" in ids_

def test_triangle_point_fixed_coords_are_floats():
    dsl = _dsl([TriangleOp(id="T", vertices=["A","B","C"],
                            spec={"side_AB": 3, "side_BC": 4, "side_CA": 5})])
    ir = lower_to_ir(dsl)
    fixed = [d for d in ir.define if d.kind == "point_fixed"]
    for f in fixed:
        assert isinstance(float(f.x), float)
        assert isinstance(float(f.y), float)


def test_triangle_lowering_with_non_abc_vertices():
    """Non-ABC vertices keyed by their own real letters should lower correctly."""
    dsl = _dsl([TriangleOp(id="T", vertices=["P", "Q", "R"],
                            spec={"side_PQ": 3, "side_QR": 4, "side_RP": 5})])
    ir = lower_to_ir(dsl)
    kinds = [d.kind for d in ir.define]
    assert kinds.count("point_fixed") == 3
    assert kinds.count("triangle") == 1

def test_triangle_right_angle_at_b_generates_check():
    """right_angle_at names a real vertex directly, no positional slot."""
    dsl = _dsl([TriangleOp(id="T", vertices=["P", "Q", "R"],
                            spec={"right_angle_at": "Q", "side_PQ": 3, "side_QR": 4})])
    ir = lower_to_ir(dsl)
    from geometry_diagrams.ir.ir import RightAngle
    ra_checks = [c for c in ir.checks if isinstance(c, RightAngle)]
    assert len(ra_checks) == 1
    assert ra_checks[0].angle.o == "Q"

def test_remap_triangle_spec_no_longer_exists():
    """_remap_triangle_spec should be deleted."""
    import geometry_diagrams.recipe.lower as lower_mod
    assert not hasattr(lower_mod, "_remap_triangle_spec")


# ---------------------------------------------------------------------------
# Composite: altitude
# ---------------------------------------------------------------------------

def test_altitude_expansion():
    """altitude expands to: line_through(__alt_base) + line_perp_through(id) + point_foot(foot)"""
    dsl = _dsl([
        TriangleOp(id="T", vertices=["A","B","C"],
                   spec={"angle_A": 60, "angle_B": 70, "side_AB": 4}),
        AltitudeOp(id="alt_A", from_vertex="A", to_side=["B","C"], foot="H"),
    ])
    ir = lower_to_ir(dsl)
    ids_ = _ids(ir)
    assert "__alt_A_base" in ids_
    assert "alt_A" in ids_
    assert "H" in ids_

    base = next(d for d in ir.define if d.id == "__alt_A_base")
    alt  = next(d for d in ir.define if d.id == "alt_A")
    foot = next(d for d in ir.define if d.id == "H")

    assert base.kind == "line_through"
    assert base.p == "B" and base.q == "C"
    assert alt.kind == "line_perp_through"
    assert alt.through == "A"
    assert alt.to_line == "__alt_A_base"
    assert foot.kind == "point_foot"
    assert foot.source == "A"
    assert foot.onto == "__alt_A_base"

def test_altitude_auto_generates_perpendicular_check():
    from geometry_diagrams.ir.ir import Perpendicular
    dsl = _dsl([
        TriangleOp(id="T", vertices=["A","B","C"],
                   spec={"angle_A": 60, "angle_B": 70, "side_AB": 4}),
        AltitudeOp(id="alt_A", from_vertex="A", to_side=["B","C"], foot="H"),
    ])
    ir = lower_to_ir(dsl)
    perp_checks = [c for c in ir.checks if c.kind == "perpendicular"]
    assert len(perp_checks) == 1
    c = perp_checks[0]
    assert c.l1 == "alt_A"
    assert c.l2 == "__alt_A_base"


# ---------------------------------------------------------------------------
# Composite: circumcircle
# ---------------------------------------------------------------------------

def test_circumcircle_expansion():
    """circumcircle expands to: point_triangle_center(circumcenter) + circle_center_point"""
    dsl = _dsl([
        TriangleOp(id="T", vertices=["A","B","C"],
                   spec={"angle_A": 60, "angle_B": 60, "side_AB": 3}),
        CircumcircleOp(id="cc", of="T", center="O"),
    ])
    ir = lower_to_ir(dsl)
    center_def = next(d for d in ir.define if d.id == "O")
    circle_def = next(d for d in ir.define if d.id == "cc")

    assert center_def.kind == "point_triangle_center"
    assert center_def.which == "circumcenter"
    assert center_def.tri == "T"
    assert circle_def.kind == "circle_center_point"
    assert circle_def.center == "O"
    assert circle_def.through == "A"  # first vertex of triangle T


# ---------------------------------------------------------------------------
# Composite: incircle
# ---------------------------------------------------------------------------

def test_incircle_expansion():
    dsl = RecipeDSL(construction=[
        {"op": "triangle", "id": "T", "vertices": ["A","B","C"],
         "spec": {"angle_A": 60, "angle_B": 70, "side_AB": 4}},
        {"op": "incircle", "id": "ic", "of": "T", "center": "I"},
    ])
    ir = lower_to_ir(dsl)
    ids = [d.id for d in ir.define]
    assert "I" in ids and "ic" in ids
    circle_def = next(d for d in ir.define if d.id == "ic")
    # Inradius is computed numerically when triangle coordinates are known
    assert isinstance(circle_def.radius, (int, float))
    assert circle_def.radius > 0


# ---------------------------------------------------------------------------
# Composite: perpendicular_bisector
# ---------------------------------------------------------------------------

def test_perpendicular_bisector_expansion():
    """perp_bisector: line_through(__pb_base) + point_midpoint(mid) + line_perp_through(id)"""
    dsl = _dsl([
        TriangleOp(id="T", vertices=["A","B","C"],
                   spec={"angle_A": 60, "angle_B": 60, "side_AB": 3}),
        PerpendicularBisectorOp(id="pb", of=["A","B"], mid="M"),
    ])
    ir = lower_to_ir(dsl)
    base = next(d for d in ir.define if d.id == "__pb_base")
    mid  = next(d for d in ir.define if d.id == "M")
    pb   = next(d for d in ir.define if d.id == "pb")

    assert base.kind == "line_through"
    assert set([base.p, base.q]) == {"A", "B"}
    assert mid.kind == "point_midpoint"
    assert set([mid.p, mid.q]) == {"A", "B"}
    assert pb.kind == "line_perp_through"
    assert pb.through == "M"
    assert pb.to_line == "__pb_base"


def test_perpendicular_bisector_emits_base_segment_when_no_explicit_segment():
    """Without an explicit segment op, perp_bisector should auto-emit a drawable segment."""
    dsl = _dsl([
        PointOp(id="A", coords=[0.0, 0.0]),
        PointOp(id="B", coords=[4.0, 0.0]),
        PerpendicularBisectorOp(id="pb_AB", of=["A", "B"], mid="M"),
    ], annotations={"auto_draw_all": True, "auto_label_points": False})
    ir = lower_to_ir(dsl)
    # A Segment between A and B should exist in the IR defines
    segs = [d for d in ir.define if d.kind == "segment" and {d.a, d.b} == {"A", "B"}]
    assert segs, "Expected a segment A-B to be auto-emitted by perp bisector lowering"
    seg_id = segs[0].id
    # That segment should be drawn
    drawn = [r.obj for r in ir.render if r.kind == "draw"]
    assert seg_id in drawn, f"Segment {seg_id!r} not found in draw ops"


def test_perpendicular_bisector_no_duplicate_segment_when_explicit():
    """When the user already defined a segment A-B, perp_bisector should not add another."""
    dsl = _dsl([
        PointOp(id="A", coords=[0.0, 0.0]),
        PointOp(id="B", coords=[4.0, 0.0]),
        SegmentOp(id="seg_AB", endpoints=["A", "B"]),
        PerpendicularBisectorOp(id="pb_AB", of=["A", "B"], mid="M"),
    ], annotations={"auto_draw_all": True, "auto_label_points": False})
    ir = lower_to_ir(dsl)
    segs = [d for d in ir.define if d.kind == "segment" and {d.a, d.b} == {"A", "B"}]
    assert len(segs) == 1, "Should have exactly one segment A-B, not a duplicate"




# ---------------------------------------------------------------------------
# Composite: angle_bisector
# ---------------------------------------------------------------------------

def test_angle_bisector_expansion():
    dsl = _dsl([
        TriangleOp(id="T", vertices=["A","B","C"],
                   spec={"angle_A": 60, "angle_B": 60, "side_AB": 3}),
        AngleBisectorOp(id="ab_B", vertex="B", ray1_toward="A", ray2_toward="C"),
    ])
    ir = lower_to_ir(dsl)
    ab = next(d for d in ir.define if d.id == "ab_B")
    assert ab.kind == "line_angle_bisector"
    assert ab.vertex == "B"
    assert ab.a == "A"
    assert ab.b == "C"


# ---------------------------------------------------------------------------
# Composite: centroid
# ---------------------------------------------------------------------------

def test_centroid_expansion():
    dsl = _dsl([
        TriangleOp(id="T", vertices=["A","B","C"],
                   spec={"angle_A": 60, "angle_B": 60, "side_AB": 3}),
        CentroidOp(id="G", of="T"),
    ])
    ir = lower_to_ir(dsl)
    g = next(d for d in ir.define if d.id == "G")
    assert g.kind == "point_triangle_center"
    assert g.which == "centroid"
    assert g.tri == "T"


# ---------------------------------------------------------------------------
# Composite: median
# ---------------------------------------------------------------------------

def test_median_expansion():
    """median: point_midpoint(mid) + segment(id)"""
    dsl = _dsl([
        TriangleOp(id="T", vertices=["A","B","C"],
                   spec={"angle_A": 60, "angle_B": 60, "side_AB": 3}),
        MedianOp(id="med_A", from_vertex="A", to_side=["B","C"], mid="M_BC"),
    ])
    ir = lower_to_ir(dsl)
    mid = next(d for d in ir.define if d.id == "M_BC")
    med = next(d for d in ir.define if d.id == "med_A")

    assert mid.kind == "point_midpoint"
    assert set([mid.p, mid.q]) == {"B", "C"}
    assert med.kind == "segment"
    assert med.a == "A"
    assert med.b == "M_BC"


# ---------------------------------------------------------------------------
# Derived: passthroughs
# ---------------------------------------------------------------------------

def test_midpoint_passthrough():
    dsl = _dsl([
        TriangleOp(id="T", vertices=["A","B","C"],
                   spec={"angle_A": 60, "angle_B": 60, "side_AB": 3}),
        MidpointOp(id="M", of=["A","B"]),
    ])
    ir = lower_to_ir(dsl)
    m = next(d for d in ir.define if d.id == "M")
    assert m.kind == "point_midpoint"
    assert m.p == "A" and m.q == "B"

def test_perpendicular_passthrough():
    dsl = _dsl([
        TriangleOp(id="T", vertices=["A","B","C"],
                   spec={"angle_A": 60, "angle_B": 60, "side_AB": 3}),
        LineThroughOp(id="L", points=["A","B"]),
        PerpendicularOp(id="perp", to_line="L", through="C"),
    ])
    ir = lower_to_ir(dsl)
    perp = next(d for d in ir.define if d.id == "perp")
    assert perp.kind == "line_perp_through"
    assert perp.to_line == "L"
    assert perp.through == "C"

def test_segment_passthrough():
    dsl = _dsl([
        TriangleOp(id="T", vertices=["A","B","C"],
                   spec={"angle_A": 60, "angle_B": 60, "side_AB": 3}),
        SegmentOp(id="s", endpoints=["A","B"]),
    ])
    ir = lower_to_ir(dsl)
    s = next(d for d in ir.define if d.id == "s")
    assert s.kind == "segment"
    assert s.a == "A" and s.b == "B"

def test_rotation_degrees_to_radians():
    """RotationOp angle (degrees) must be converted to radians in IR."""
    dsl = _dsl([
        TriangleOp(id="T", vertices=["A","B","C"],
                   spec={"angle_A": 60, "angle_B": 60, "side_AB": 3}),
        RotationOp(id="R", point="A", center="B", angle=90),
    ])
    ir = lower_to_ir(dsl)
    r = next(d for d in ir.define if d.id == "R")
    assert r.kind == "point_rotate"
    # angle should be π/2 radians (approximately 1.5707...)
    angle_val = float(r.angle) if isinstance(r.angle, (int, float)) else float(r.angle)
    assert abs(angle_val - math.pi/2) < 1e-9

def test_intersection_with_selector():
    """IntersectionOp selector dict is lowered to a PickRule."""
    dsl = _dsl([
        TriangleOp(id="T", vertices=["A","B","C"],
                   spec={"angle_A": 60, "angle_B": 60, "side_AB": 3}),
        CircleOp(id="c", center="A", radius=2),
        LineThroughOp(id="L", points=["B","C"]),
        IntersectionOp(id="P", of=["L","c"],
                       selector={"kind": "upper_of_line", "a": "B", "b": "C"}),
    ])
    ir = lower_to_ir(dsl)
    p = next(d for d in ir.define if d.id == "P")
    assert p.kind == "point_intersection"
    assert p.pick is not None
    assert p.pick.kind == "upper_of_line"


# ---------------------------------------------------------------------------
# point_on_segment ratio semantics (Group F)
# ---------------------------------------------------------------------------

def test_point_on_segment_ratio_float_lowers_to_point_between():
    """PointOnSegmentOp with float ratio lowers to PointBetween with same ratio."""
    dsl = _dsl([
        TriangleOp(id="T", vertices=["A","B","C"],
                   spec={"angle_A": 60, "angle_B": 60, "side_AB": 3}),
        PointOnSegmentOp(id="M", segment=["B","C"], ratio=1/3),
    ])
    ir = lower_to_ir(dsl)
    m = next(d for d in ir.define if d.id == "M")
    assert m.kind == "point_between"
    assert m.a == "B"
    assert m.b == "C"
    assert abs(float(m.ratio) - 1/3) < 1e-9


def test_point_on_segment_ratio_string_colon_lowers_correctly():
    """ratio='1:2' means 1/(1+2) = 1/3 from segment[0].

    For 'M on BC with MC=2·MB': MB:MC=1:2 → ratio='1:2' with segment=[B,C].
    """
    dsl = _dsl([
        TriangleOp(id="T", vertices=["A","B","C"],
                   spec={"angle_A": 60, "angle_B": 60, "side_AB": 3}),
        PointOnSegmentOp(id="M", segment=["B","C"], ratio="1:2"),
    ])
    ir = lower_to_ir(dsl)
    m = next(d for d in ir.define if d.id == "M")
    assert m.kind == "point_between"
    assert m.a == "B"
    assert m.b == "C"
    # ratio string is passed through to IR as-is; SymPy layer parses "1:2" → 1/3
    assert m.ratio == "1:2"


def test_point_on_segment_ratio_2_colon_1_lowers_correctly():
    """ratio='2:1' means 2/(2+1) = 2/3 from segment[0].

    If a problem says 'MC=2·MB', the LLM must use ratio='1:2' (not '2:1').
    '2:1' gives 2/3 from B, meaning MB=2·MC — the inverse.
    """
    dsl = _dsl([
        TriangleOp(id="T", vertices=["A","B","C"],
                   spec={"angle_A": 60, "angle_B": 60, "side_AB": 3}),
        PointOnSegmentOp(id="M", segment=["B","C"], ratio="2:1"),
    ])
    ir = lower_to_ir(dsl)
    m = next(d for d in ir.define if d.id == "M")
    assert m.kind == "point_between"
    assert m.ratio == "2:1"


def test_point_on_segment_ratio_af_fd_1_2():
    """'AF:FD=1:2' → F is 1/3 from A → segment=[A,D], ratio='1:2'."""
    dsl = _dsl([
        TriangleOp(id="T", vertices=["A","D","X"],
                   spec={"angle_A": 60, "angle_D": 60, "side_AD": 3}),
        PointOnSegmentOp(id="F", segment=["A","D"], ratio="1:2"),
    ])
    ir = lower_to_ir(dsl)
    f = next(d for d in ir.define if d.id == "F")
    assert f.kind == "point_between"
    assert f.a == "A"
    assert f.b == "D"
    assert f.ratio == "1:2"


def test_point_on_segment_degenerate_same_endpoints_raises():
    """segment=[A,A] must raise LoweringError with helpful message."""
    dsl = _dsl([
        TriangleOp(id="T", vertices=["A","B","C"],
                   spec={"angle_A": 60, "angle_B": 60, "side_AB": 3}),
        PointOnSegmentOp(id="G", segment=["A","A"], ratio=0.5),
    ])
    with pytest.raises(LoweringError, match="both endpoints are the same point"):
        lower_to_ir(dsl)


# ---------------------------------------------------------------------------
# Auto-annotation
# ---------------------------------------------------------------------------

def test_auto_draw_all_emits_draw_ops():
    """auto_draw_all=True emits Draw for each non-point non-implicit object."""
    dsl = RecipeDSL(
        mode="abstract",
        construction=[
            TriangleOp(id="T", vertices=["A","B","C"],
                       spec={"angle_A": 60, "angle_B": 60, "side_AB": 3}),
            SegmentOp(id="seg", endpoints=["A","B"]),
        ],
        annotations=DSLAnnotations(auto_draw_all=True, auto_label_points=False),
    )
    ir = lower_to_ir(dsl)
    draw_ops = [r for r in ir.render if r.kind == "draw"]
    drawn_ids = {r.obj for r in draw_ops}
    assert "T" in drawn_ids
    assert "seg" in drawn_ids
    # Implicit __ IDs should NOT appear
    assert not any(oid.startswith("__") for oid in drawn_ids)

def test_auto_label_points_emits_label_ops():
    dsl = RecipeDSL(
        mode="abstract",
        construction=[
            TriangleOp(id="T", vertices=["A","B","C"],
                       spec={"angle_A": 60, "angle_B": 60, "side_AB": 3}),
        ],
        annotations=DSLAnnotations(auto_draw_all=False, auto_label_points=True),
    )
    ir = lower_to_ir(dsl)
    label_ops = [r for r in ir.render if r.kind == "label_point"]
    labeled = {r.p for r in label_ops}
    assert {"A","B","C"}.issubset(labeled)

def test_auto_mark_right_angles_emits_mark_op():
    dsl = RecipeDSL(
        mode="abstract",
        construction=[
            TriangleOp(id="T", vertices=["A","B","C"],
                       spec={"right_angle_at": "B", "side_AB": 3, "side_BC": 4}),
        ],
        annotations=DSLAnnotations(auto_draw_all=False, auto_label_points=False,
                                    auto_mark_right_angles=True),
    )
    ir = lower_to_ir(dsl)
    mark_ops = [r for r in ir.render if r.kind == "mark_right_angles"]
    assert len(mark_ops) == 1

def test_implicit_ids_excluded_from_auto_draw():
    """__-prefixed IDs from composite ops must not appear in auto-draw."""
    dsl = RecipeDSL(
        mode="abstract",
        construction=[
            TriangleOp(id="T", vertices=["A","B","C"],
                       spec={"angle_A": 60, "angle_B": 70, "side_AB": 4}),
            AltitudeOp(id="alt_A", from_vertex="A", to_side=["B","C"], foot="H"),
        ],
        annotations=DSLAnnotations(auto_draw_all=True, auto_label_points=False),
    )
    ir = lower_to_ir(dsl)
    draw_ops = [r for r in ir.render if r.kind == "draw"]
    drawn_ids = {r.obj for r in draw_ops}
    assert "__alt_A_base" not in drawn_ids


# ---------------------------------------------------------------------------
# Canvas
# ---------------------------------------------------------------------------

def test_canvas_op_sets_ir_canvas():
    dsl = RecipeDSL(
        mode="grid",
        construction=[
            CanvasOp(id="_canvas", x_range=[-1, 9], y_range=[-1, 9]),
            PointOp(id="A", coords=[0.0, 0.0]),
        ],
        annotations=DSLAnnotations(auto_draw_all=False, auto_label_points=False),
    )
    ir = lower_to_ir(dsl)
    assert ir.canvas is not None
    assert ir.canvas.xmin == -1
    assert ir.canvas.xmax == 9

def test_auto_canvas_computed_from_triangle():
    """Without explicit canvas op, lowering auto-computes canvas from solved coords."""
    dsl = _dsl([
        TriangleOp(id="T", vertices=["A","B","C"],
                   spec={"angle_A": 60, "angle_B": 60, "side_AB": 3}),
    ])
    ir = lower_to_ir(dsl)
    assert ir.canvas is not None
    assert ir.canvas.xmin < ir.canvas.xmax
    assert ir.canvas.ymin < ir.canvas.ymax


# ---------------------------------------------------------------------------
# Error cases
# ---------------------------------------------------------------------------

def test_unknown_triangle_in_circumcircle_raises():
    with pytest.raises(LoweringError):
        lower_to_ir(_dsl([
            CircumcircleOp(id="cc", of="T_missing", center="O"),
        ]))


def test_polygon_exterior_lowering():
    dsl = RecipeDSL(construction=[
        {"op": "triangle", "id": "T", "vertices": ["A","B","C"],
         "spec": {"angle_A": 60, "angle_B": 70, "side_AB": 4}},
        {"op": "polygon_exterior", "id": "sq", "base": ["A","B"],
         "ref_point": "C", "n": 4, "vertices": ["sq_v2","sq_v3"]},
    ])
    ir = lower_to_ir(dsl)
    ids = [d.id for d in ir.define]
    assert "sq" in ids
    sq_def = next(d for d in ir.define if d.id == "sq")
    # base [A,B] should be in the polygon exterior def
    assert sq_def.a == "A" and sq_def.b == "B"
    assert sq_def.ref == "C"
    assert sq_def.sides == 4


def test_regular_polygon_star_lowering_reorders_vertices():
    """star=True produces a Polygon with every-2nd-vertex winding."""
    dsl = _dsl([
        PointOp(id="O", coords=[0, 0]),
        RegularPolygonOp(id="star", center="O", radius=3, start_angle=90,
                         vertices=["A","B","C","D","E"], star=True),
    ], mode="grid")
    ir = lower_to_ir(dsl)
    poly = next(d for d in ir.define if d.id == "star")
    assert poly.kind == "polygon"
    assert poly.points == ["A", "C", "E", "B", "D"]


def test_regular_polygon_no_star_lowering_sequential():
    """star=False (default) produces a Polygon with sequential vertex order."""
    dsl = _dsl([
        PointOp(id="O", coords=[0, 0]),
        RegularPolygonOp(id="pent", center="O", radius=3, start_angle=90,
                         vertices=["A","B","C","D","E"]),
    ], mode="grid")
    ir = lower_to_ir(dsl)
    poly = next(d for d in ir.define if d.id == "pent")
    assert poly.kind == "polygon"
    assert poly.points == ["A", "B", "C", "D", "E"]


def test_regular_polygon_star_point_coords_unchanged():
    """star=True does not alter the computed coordinates of the vertices."""
    import math
    dsl_star = _dsl([
        PointOp(id="O", coords=[0, 0]),
        RegularPolygonOp(id="star", center="O", radius=3, start_angle=0,
                         vertices=["A","B","C","D","E"], star=True),
    ], mode="grid")
    dsl_conv = _dsl([
        PointOp(id="O", coords=[0, 0]),
        RegularPolygonOp(id="pent", center="O", radius=3, start_angle=0,
                         vertices=["A","B","C","D","E"]),
    ], mode="grid")
    ir_star = lower_to_ir(dsl_star)
    ir_conv = lower_to_ir(dsl_conv)
    # Point coords should be identical — only the Polygon winding differs
    pts_star = {d.id: (d.x, d.y) for d in ir_star.define if d.kind == "point_fixed" and d.id in list("ABCDE")}
    pts_conv = {d.id: (d.x, d.y) for d in ir_conv.define if d.kind == "point_fixed" and d.id in list("ABCDE")}
    assert pts_star == pts_conv


def test_multiple_triangles_circumcircle():
    """Circumcircle expansion correctly finds vertices of the referenced triangle."""
    dsl = RecipeDSL(construction=[
        {"op": "triangle", "id": "T1", "vertices": ["A","B","C"],
         "spec": {"angle_A": 60, "angle_B": 70, "side_AB": 4}},
        {"op": "triangle", "id": "T2", "vertices": ["P","Q","R"],
         "spec": {"angle_P": 50, "angle_Q": 60, "side_PQ": 4}},
        {"op": "circumcircle", "id": "cc2", "of": "T2", "center": "O2"},
    ])
    ir = lower_to_ir(dsl)
    cc2 = next(d for d in ir.define if d.id == "cc2")
    # The circumcircle of T2 should reference a T2 vertex, not a T1 vertex
    assert cc2.through in ["P", "Q", "R"]


def test_altitude_triangle_field():
    """Altitude can be specified with triangle= field; lowering infers opposite side."""
    dsl = RecipeDSL(construction=[
        {"op": "triangle", "id": "T", "vertices": ["A","B","C"],
         "spec": {"angle_A": 60, "angle_B": 70, "side_AB": 4}},
        {"op": "altitude", "id": "alt_A", "from_vertex": "A", "triangle": "T", "foot": "H"},
    ])
    ir = lower_to_ir(dsl)
    ids = [d.id for d in ir.define]
    assert "H" in ids and "alt_A" in ids
    # The implicit base line should reference B and C (the vertices opposite A)
    base_def = next(d for d in ir.define if d.id == "__alt_A_base")
    assert set([base_def.p, base_def.q]) == {"B", "C"}


def test_perpendicular_point_pair_to_line():
    """PerpendicularOp with to_line=[A,B] emits an implicit LineThroughOp."""
    dsl = RecipeDSL(construction=[
        {"op": "point", "id": "A", "coords": [0, 0]},
        {"op": "point", "id": "B", "coords": [4, 0]},
        {"op": "point", "id": "P", "coords": [2, 3]},
        {"op": "perpendicular", "id": "perp", "to_line": ["A","B"], "through": "P"},
    ])
    ir = lower_to_ir(dsl)
    ids = [d.id for d in ir.define]
    assert "perp" in ids
    # implicit reference line should be emitted
    assert "__perp_ref" in ids


def test_visible_false_excluded_from_auto_draw():
    """ops with visible=False are not included in auto_draw render ops."""
    dsl = RecipeDSL(construction=[
        {"op": "point", "id": "A", "coords": [0, 0]},
        {"op": "point", "id": "B", "coords": [4, 0]},
        {"op": "line_through", "id": "aux_line", "points": ["A","B"], "visible": False},
    ])
    ir = lower_to_ir(dsl)
    draw_ids = [r.obj for r in ir.render if isinstance(r, Draw)]
    assert "aux_line" not in draw_ids


# ---------------------------------------------------------------------------
# Marks and labels lowering
# ---------------------------------------------------------------------------

def test_mark_angle_lowered():
    """marks: [{kind: mark_angle, ...}] → MarkAngles render op."""
    from geometry_diagrams.ir.ir import MarkAngles
    dsl = RecipeDSL(construction=[
        {"op": "point", "id": "A", "coords": [0, 0]},
        {"op": "point", "id": "B", "coords": [3, 0]},
        {"op": "point", "id": "C", "coords": [0, 3]},
    ], annotations={"marks": [{"kind": "mark_angle", "a": "B", "vertex": "A", "b": "C"}]})
    ir = lower_to_ir(dsl)
    mark_ops = [r for r in ir.render if isinstance(r, MarkAngles)]
    assert len(mark_ops) == 1
    assert mark_ops[0].angles[0].a == "B"
    assert mark_ops[0].angles[0].o == "A"
    assert mark_ops[0].angles[0].b == "C"


def test_mark_right_angle_lowered():
    """marks: [{kind: mark_right_angle, ...}] → MarkRightAngles render op."""
    from geometry_diagrams.ir.ir import MarkRightAngles
    dsl = RecipeDSL(construction=[
        {"op": "point", "id": "A", "coords": [0, 0]},
        {"op": "point", "id": "B", "coords": [3, 0]},
        {"op": "point", "id": "C", "coords": [0, 3]},
    ], annotations={"marks": [{"kind": "mark_right_angle", "a": "B", "vertex": "A", "b": "C"}]})
    ir = lower_to_ir(dsl)
    mark_ops = [r for r in ir.render if isinstance(r, MarkRightAngles)]
    assert len(mark_ops) == 1
    assert mark_ops[0].angles[0].o == "A"


def test_mark_equal_lengths_lowered():
    """marks: [{kind: mark_equal_lengths, ...}] → MarkSegments + implicit segment defs."""
    from geometry_diagrams.ir.ir import MarkSegments, Segment
    dsl = RecipeDSL(construction=[
        {"op": "point", "id": "A", "coords": [0, 0]},
        {"op": "point", "id": "B", "coords": [3, 0]},
        {"op": "point", "id": "C", "coords": [0, 3]},
        {"op": "point", "id": "D", "coords": [3, 3]},
    ], annotations={"marks": [{"kind": "mark_equal_lengths", "segments": [["A", "B"], ["C", "D"]], "group": 1}]})
    ir = lower_to_ir(dsl)
    seg_marks = [r for r in ir.render if isinstance(r, MarkSegments)]
    assert len(seg_marks) == 1
    assert len(seg_marks[0].segs) == 2
    # Each seg_id should correspond to a Segment def
    def_ids = {d.id for d in ir.define}
    for seg_id in seg_marks[0].segs:
        assert seg_id in def_ids


def test_label_segment_lowered():
    """labels: [{kind: label_segment, ...}] → LabelSegment render op."""
    from geometry_diagrams.ir.ir import LabelSegment
    dsl = RecipeDSL(construction=[
        {"op": "point", "id": "A", "coords": [0, 0]},
        {"op": "point", "id": "B", "coords": [3, 0]},
        {"op": "segment", "id": "s1", "endpoints": ["A", "B"]},
    ], annotations={"labels": [{"kind": "label_segment", "endpoints": ["A", "B"], "text": "5cm"}]})
    ir = lower_to_ir(dsl)
    label_ops = [r for r in ir.render if isinstance(r, LabelSegment)]
    assert len(label_ops) == 1
    assert label_ops[0].text == "5cm"
    # Should reuse the existing segment, not create a duplicate
    seg_defs = [d for d in ir.define if hasattr(d, 'a') and hasattr(d, 'b') and {getattr(d,'a'), getattr(d,'b')} == {"A","B"}]
    assert len(seg_defs) == 1


def test_triangle_center_places_centroid():
    """Triangle with center:[x,y] has centroid at the requested location."""
    dsl = RecipeDSL(construction=[
        {"op": "triangle", "id": "t1", "vertices": ["A", "B", "C"],
         "spec": {"angle_A": 60, "angle_B": 60, "side_AB": 3}, "center": [0, 0]},
    ])
    ir = lower_to_ir(dsl)
    coords = {d.id: (d.x, d.y) for d in ir.define if hasattr(d, 'x') and hasattr(d, 'y')}
    xs = [coords["A"][0], coords["B"][0], coords["C"][0]]
    ys = [coords["A"][1], coords["B"][1], coords["C"][1]]
    assert abs(sum(xs)/3 - 0.0) < 1e-6
    assert abs(sum(ys)/3 - 0.0) < 1e-6


def test_two_triangles_with_centers_non_overlapping():
    """Two triangles with different centers are spatially separated."""
    dsl = RecipeDSL(construction=[
        {"op": "triangle", "id": "t1", "vertices": ["A", "B", "C"],
         "spec": {"angle_A": 50, "angle_B": 70, "side_AB": 3}, "center": [2, 2]},
        {"op": "triangle", "id": "t2", "vertices": ["D", "E", "F"],
         "spec": {"angle_D": 50, "angle_E": 70, "side_DE": 5}, "center": [8, 2]},
    ])
    ir = lower_to_ir(dsl)
    coords = {d.id: (d.x, d.y) for d in ir.define if hasattr(d, 'x') and hasattr(d, 'y')}
    t1_xs = [coords["A"][0], coords["B"][0], coords["C"][0]]
    t2_xs = [coords["D"][0], coords["E"][0], coords["F"][0]]
    # Centroids should be ~2 and ~8 apart — no overlap
    assert abs(sum(t1_xs)/3 - 2.0) < 1e-6
    assert abs(sum(t2_xs)/3 - 8.0) < 1e-6


# ---------------------------------------------------------------------------
# Explicit draws and per-element styling
# ---------------------------------------------------------------------------

def _tri_dsl(**ann_kwargs):
    """Helper: 3-4-5 right triangle DSL with custom annotation kwargs."""
    from geometry_diagrams.recipe.dsl import DrawObj
    ann = DSLAnnotations(**ann_kwargs)
    return RecipeDSL(
        construction=[
            {"op": "triangle", "id": "T", "vertices": ["A", "B", "C"],
             "spec": {"side_AB": 3, "side_BC": 4, "side_CA": 5}},
        ],
        annotations=ann,
    )


def test_explicit_draw_with_style_string():
    """draws list with a style string produces a styled Draw render op."""
    from geometry_diagrams.recipe.dsl import DrawObj
    dsl = _tri_dsl(
        auto_draw_all=False,
        auto_label_points=False,
        draws=[DrawObj(obj="T", style="red")],
    )
    ir = lower_to_ir(dsl)
    draw_ops = [r for r in ir.render if r.kind == "draw"]
    assert len(draw_ops) == 1
    assert draw_ops[0].obj == "T"
    assert draw_ops[0].style == "red"


def test_explicit_draw_with_inline_style_dict():
    """Inline style dict is registered in DiagramIR.styles and referenced by auto-key."""
    from geometry_diagrams.recipe.dsl import DrawObj
    dsl = _tri_dsl(
        auto_draw_all=False,
        auto_label_points=False,
        draws=[DrawObj(obj="T", style={"color": "red", "thick": True})],
    )
    ir = lower_to_ir(dsl)
    draw_ops = [r for r in ir.render if r.kind == "draw"]
    assert len(draw_ops) == 1
    style_key = draw_ops[0].style
    assert style_key is not None
    assert style_key in ir.styles
    assert ir.styles[style_key]["color"] == "red"
    assert ir.styles[style_key]["thick"] is True


def test_explicit_draw_vertex_pair_shorthand():
    """draws with endpoints auto-creates a segment def and draws it styled."""
    from geometry_diagrams.recipe.dsl import DrawObj
    dsl = _tri_dsl(
        auto_draw_all=False,
        auto_label_points=False,
        draws=[DrawObj(endpoints=["A", "C"], style="blue")],
    )
    ir = lower_to_ir(dsl)
    draw_ops = [r for r in ir.render if r.kind == "draw"]
    assert len(draw_ops) == 1
    seg_id = draw_ops[0].obj
    seg_def = next((d for d in ir.define if d.id == seg_id), None)
    assert seg_def is not None
    assert seg_def.kind == "segment"
    assert {seg_def.a, seg_def.b} == {"A", "C"}
    assert draw_ops[0].style == "blue"


def test_empty_draws_with_auto_draw_all_false_warns():
    """auto_draw_all=false with no explicit draws emits a UserWarning."""
    import warnings
    dsl = _tri_dsl(auto_draw_all=False, auto_label_points=False)
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        lower_to_ir(dsl)
    assert len(w) == 1
    assert issubclass(w[0].category, UserWarning)
    assert "nothing will be drawn" in str(w[0].message).lower()


def test_named_styles_forwarded_to_ir_styles():
    """annotations.styles are forwarded into DiagramIR.styles."""
    from geometry_diagrams.recipe.dsl import DrawObj
    dsl = RecipeDSL(
        construction=[
            {"op": "triangle", "id": "T", "vertices": ["A", "B", "C"],
             "spec": {"side_AB": 3, "side_BC": 4, "side_CA": 5}},
        ],
        annotations=DSLAnnotations(
            auto_draw_all=False,
            auto_label_points=False,
            styles={"highlight": {"color": "red", "thick": True}},
            draws=[DrawObj(obj="T", style="highlight")],
        ),
    )
    ir = lower_to_ir(dsl)
    assert "highlight" in ir.styles
    assert ir.styles["highlight"]["color"] == "red"
    draw_ops = [r for r in ir.render if r.kind == "draw"]
    assert len(draw_ops) == 1
    assert draw_ops[0].style == "highlight"


def test_vertex_pair_shorthand_reuses_existing_segment():
    """If a segment [A,B] already exists in construction, draws reuses it."""
    from geometry_diagrams.recipe.dsl import DrawObj
    dsl = RecipeDSL(
        construction=[
            {"op": "triangle", "id": "T", "vertices": ["A", "B", "C"],
             "spec": {"side_AB": 3, "side_BC": 4, "side_CA": 5}},
            {"op": "segment", "id": "s_AB", "endpoints": ["A", "B"]},
        ],
        annotations=DSLAnnotations(
            auto_draw_all=False,
            auto_label_points=False,
            draws=[DrawObj(endpoints=["A", "B"], style="green")],
        ),
    )
    ir = lower_to_ir(dsl)
    draw_ops = [r for r in ir.render if r.kind == "draw"]
    assert len(draw_ops) == 1
    assert draw_ops[0].obj == "s_AB"  # reuses existing, not __mark_seg_A_B


def test_auto_draw_all_with_explicit_draw_deduplicates():
    """When auto_draw_all=true, objects in explicit draws are not auto-drawn."""
    from geometry_diagrams.recipe.dsl import DrawObj
    dsl = RecipeDSL(
        construction=[
            {"op": "triangle", "id": "T", "vertices": ["A", "B", "C"],
             "spec": {"side_AB": 3, "side_BC": 4, "side_CA": 5}},
        ],
        annotations=DSLAnnotations(
            auto_draw_all=True,
            auto_label_points=False,
            draws=[DrawObj(obj="T", style="red")],
        ),
    )
    ir = lower_to_ir(dsl)
    draw_ops = [r for r in ir.render if r.kind == "draw"]
    # T should appear exactly once (from explicit draws, not auto-draw)
    t_draws = [r for r in draw_ops if r.obj == "T"]
    assert len(t_draws) == 1
    assert t_draws[0].style == "red"


# ---------------------------------------------------------------------------
# Annotation validation checks
# ---------------------------------------------------------------------------

def test_mark_right_angle_emits_check():
    """MarkRightAngle on explicit vertices emits a RightAngle check with source."""
    from geometry_diagrams.ir.ir import RightAngle
    dsl = RecipeDSL(construction=[
        {"op": "triangle", "id": "T", "vertices": ["A", "B", "C"],
         "spec": {"right_angle_at": "C", "side_AB": 5, "side_BC": 3}},
    ], annotations={"marks": [{"kind": "mark_right_angle", "a": "A", "vertex": "C", "b": "B"}]})
    ir = lower_to_ir(dsl)
    ra_checks = [c for c in ir.checks if c.kind == "right_angle"]
    # One from triangle spec, one from annotation
    annotation_checks = [c for c in ra_checks if c.source and c.source.startswith("annotation: ")]
    assert len(annotation_checks) == 1
    assert annotation_checks[0].angle.o == "C"
    assert annotation_checks[0].source.startswith("annotation: ")


def test_mark_angle_group_emits_angle_equal_checks():
    """Two MarkAngles with the same group emit one AngleEqual check with source."""
    from geometry_diagrams.ir.ir import AngleEqual
    dsl = RecipeDSL(construction=[
        {"op": "point", "id": "A", "coords": [0, 0]},
        {"op": "point", "id": "B", "coords": [3, 0]},
        {"op": "point", "id": "C", "coords": [0, 3]},
        {"op": "point", "id": "D", "coords": [1, 0]},
        {"op": "point", "id": "E", "coords": [4, 0]},
        {"op": "point", "id": "F", "coords": [1, 3]},
    ], annotations={"marks": [
        {"kind": "mark_angle", "a": "B", "vertex": "A", "b": "C", "group": 1},
        {"kind": "mark_angle", "a": "E", "vertex": "D", "b": "F", "group": 1},
    ]})
    ir = lower_to_ir(dsl)
    ae_checks = [c for c in ir.checks if c.kind == "angle_equal"]
    assert len(ae_checks) == 1
    assert ae_checks[0].source.startswith("annotation: ")


def test_mark_angle_group_three_emits_pairwise():
    """Three MarkAngles with group=1 emit three pairwise AngleEqual checks."""
    from geometry_diagrams.ir.ir import AngleEqual
    dsl = RecipeDSL(construction=[
        {"op": "point", "id": "A", "coords": [0, 0]},
        {"op": "point", "id": "B", "coords": [1, 0]},
        {"op": "point", "id": "C", "coords": [0, 1]},
        {"op": "point", "id": "D", "coords": [2, 0]},
        {"op": "point", "id": "E", "coords": [3, 0]},
        {"op": "point", "id": "F", "coords": [2, 1]},
        {"op": "point", "id": "G", "coords": [4, 0]},
        {"op": "point", "id": "H", "coords": [5, 0]},
        {"op": "point", "id": "I", "coords": [4, 1]},
    ], annotations={"marks": [
        {"kind": "mark_angle", "a": "B", "vertex": "A", "b": "C", "group": 1},
        {"kind": "mark_angle", "a": "E", "vertex": "D", "b": "F", "group": 1},
        {"kind": "mark_angle", "a": "H", "vertex": "G", "b": "I", "group": 1},
    ]})
    ir = lower_to_ir(dsl)
    ae_checks = [c for c in ir.checks if c.kind == "angle_equal"]
    assert len(ae_checks) == 3


def test_mark_equal_lengths_emits_check():
    """MarkEqualLengths on 2 segments emits an EqualLength check with source."""
    from geometry_diagrams.ir.ir import EqualLength
    dsl = RecipeDSL(construction=[
        {"op": "point", "id": "A", "coords": [0, 0]},
        {"op": "point", "id": "B", "coords": [3, 0]},
        {"op": "point", "id": "C", "coords": [0, 3]},
        {"op": "point", "id": "D", "coords": [3, 3]},
    ], annotations={"marks": [
        {"kind": "mark_equal_lengths", "segments": [["A", "B"], ["C", "D"]], "group": 1},
    ]})
    ir = lower_to_ir(dsl)
    el_checks = [c for c in ir.checks if c.kind == "equal_length"]
    assert len(el_checks) == 1
    assert el_checks[0].source.startswith("annotation: ")
    assert len(el_checks[0].segs) == 2


def test_mark_parallel_emits_check():
    """MarkParallel on 2 segments emits one Parallel check with source."""
    from geometry_diagrams.ir.ir import Parallel
    dsl = RecipeDSL(construction=[
        {"op": "point", "id": "A", "coords": [0, 0]},
        {"op": "point", "id": "B", "coords": [3, 0]},
        {"op": "point", "id": "C", "coords": [0, 2]},
        {"op": "point", "id": "D", "coords": [3, 2]},
    ], annotations={"marks": [
        {"kind": "mark_parallel", "segments": [["A", "B"], ["C", "D"]], "group": 1},
    ]})
    ir = lower_to_ir(dsl)
    par_checks = [c for c in ir.checks if c.kind == "parallel"]
    assert len(par_checks) == 1
    assert par_checks[0].source.startswith("annotation: ")


def test_mark_angle_at_of_shorthand():
    """mark_angle with at/of shorthand produces correct AnglePoints."""
    from geometry_diagrams.ir.ir import MarkAngles
    dsl = RecipeDSL(construction=[
        {"op": "triangle", "id": "T", "vertices": ["A", "B", "C"],
         "spec": {"angle_A": 60, "angle_B": 60, "side_AB": 3}},
    ], annotations={"marks": [
        {"kind": "mark_angle", "at": "A", "of": "T", "group": 1},
    ]})
    ir = lower_to_ir(dsl)
    mark_ops = [r for r in ir.render if r.kind == "mark_angles"]
    assert len(mark_ops) == 1
    angle = mark_ops[0].angles[0]
    assert angle.o == "A"
    assert set([angle.a, angle.b]) == {"B", "C"}


def test_mark_right_angle_at_of_shorthand():
    """mark_right_angle with at/of shorthand produces correct AnglePoints."""
    dsl = RecipeDSL(construction=[
        {"op": "triangle", "id": "T", "vertices": ["A", "B", "C"],
         "spec": {"right_angle_at": "C", "side_AB": 5, "side_BC": 3}},
    ], annotations={"marks": [
        {"kind": "mark_right_angle", "at": "C", "of": "T"},
    ]})
    ir = lower_to_ir(dsl)
    mark_ops = [r for r in ir.render if r.kind == "mark_right_angles"]
    # one from auto_mark_right_angles is off; just the explicit annotation
    annotation_marks = [r for r in mark_ops]
    assert any(r.angles[0].o == "C" for r in annotation_marks)
    # RightAngle check should reference C
    ra_checks = [c for c in ir.checks if c.kind == "right_angle" and
                 c.source and c.source.startswith("annotation: ")]
    assert len(ra_checks) == 1
    assert ra_checks[0].angle.o == "C"


def test_mark_angle_at_of_unknown_triangle():
    """mark_angle with of= pointing to nonexistent triangle raises LoweringError."""
    with pytest.raises(LoweringError, match="nonexistent"):
        lower_to_ir(RecipeDSL(construction=[
            {"op": "triangle", "id": "T", "vertices": ["A", "B", "C"],
             "spec": {"angle_A": 60, "angle_B": 60, "side_AB": 3}},
        ], annotations={"marks": [
            {"kind": "mark_angle", "at": "A", "of": "nonexistent"},
        ]}))


def test_mark_angle_at_of_vertex_not_in_triangle():
    """mark_angle with at= pointing to a vertex not in the triangle raises LoweringError."""
    with pytest.raises(LoweringError, match="Z"):
        lower_to_ir(RecipeDSL(construction=[
            {"op": "triangle", "id": "T", "vertices": ["A", "B", "C"],
             "spec": {"angle_A": 60, "angle_B": 60, "side_AB": 3}},
        ], annotations={"marks": [
            {"kind": "mark_angle", "at": "Z", "of": "T"},
        ]}))


def test_mark_angle_both_forms_rejected():
    """Providing both (a,vertex,b) and (at,of) should raise a pydantic ValidationError."""
    from pydantic import ValidationError
    with pytest.raises(ValidationError):
        RecipeDSL(construction=[
            {"op": "triangle", "id": "T", "vertices": ["A", "B", "C"],
             "spec": {"angle_A": 60, "angle_B": 60, "side_AB": 3}},
        ], annotations={"marks": [
            {"kind": "mark_angle", "a": "A", "vertex": "B", "b": "C", "at": "A", "of": "T"},
        ]})


def test_mark_angle_neither_form_rejected():
    """Providing neither (a,vertex,b) nor (at,of) should raise a pydantic ValidationError."""
    from pydantic import ValidationError
    with pytest.raises(ValidationError):
        RecipeDSL(construction=[], annotations={"marks": [
            {"kind": "mark_angle"},
        ]})


def test_mark_angle_expected_numeric_pass():
    """mark_angle with expected=60 on a 60-degree angle raises no error."""
    dsl = RecipeDSL(construction=[
        {"op": "triangle", "id": "T", "vertices": ["A", "B", "C"],
         "spec": {"angle_A": 60, "angle_B": 60, "side_AB": 3}},
    ], annotations={"marks": [
        {"kind": "mark_angle", "a": "B", "vertex": "A", "b": "C", "expected": 60},
    ]})
    ir = lower_to_ir(dsl)  # should not raise
    assert ir is not None


def test_mark_angle_expected_numeric_fail():
    """mark_angle with expected value far from actual angle raises LoweringError with both values."""
    with pytest.raises(LoweringError, match="120"):
        lower_to_ir(RecipeDSL(construction=[
            {"op": "triangle", "id": "T", "vertices": ["A", "B", "C"],
             "spec": {"angle_A": 60, "angle_B": 60, "side_AB": 3}},
        ], annotations={"marks": [
            {"kind": "mark_angle", "a": "B", "vertex": "A", "b": "C", "expected": 120},
        ]}))


def test_mark_angle_expected_category_pass():
    """mark_angle with expected='acute' on an acute angle raises no error."""
    dsl = RecipeDSL(construction=[
        {"op": "triangle", "id": "T", "vertices": ["A", "B", "C"],
         "spec": {"angle_A": 60, "angle_B": 60, "side_AB": 3}},
    ], annotations={"marks": [
        {"kind": "mark_angle", "a": "B", "vertex": "A", "b": "C", "expected": "acute"},
    ]})
    ir = lower_to_ir(dsl)  # should not raise
    assert ir is not None


def test_mark_angle_expected_category_fail():
    """mark_angle with expected='obtuse' on an acute angle raises LoweringError."""
    with pytest.raises(LoweringError, match="obtuse"):
        lower_to_ir(RecipeDSL(construction=[
            {"op": "triangle", "id": "T", "vertices": ["A", "B", "C"],
             "spec": {"angle_A": 60, "angle_B": 60, "side_AB": 3}},
        ], annotations={"marks": [
            {"kind": "mark_angle", "a": "B", "vertex": "A", "b": "C", "expected": "obtuse"},
        ]}))


def test_mark_angle_expected_skips_without_coords():
    """mark_angle expected check silently skips if a vertex has no known coords."""
    # IntersectionOp produces a point with no _coord_floats entry
    dsl = RecipeDSL(construction=[
        {"op": "triangle", "id": "T", "vertices": ["A", "B", "C"],
         "spec": {"angle_A": 60, "angle_B": 60, "side_AB": 3}},
        {"op": "line_through", "id": "l1", "points": ["A", "B"]},
        {"op": "line_through", "id": "l2", "points": ["A", "C"]},
        {"op": "intersection", "id": "X", "of": ["l1", "l2"]},
    ], annotations={"marks": [
        {"kind": "mark_angle", "a": "A", "vertex": "X", "b": "C", "expected": 45},
    ]})
    ir = lower_to_ir(dsl)  # should not raise
    assert ir is not None


def test_annotation_check_source_in_message():
    """Mismatched MarkRightAngle annotation → failure message contains [annotation: mark_right_angle."""
    from geometry_diagrams.ir.to_sympy import compile_defs
    from geometry_diagrams.ir.checks import run_checks

    # 3-4-5 right triangle, right angle at C; mark a non-right angle at A
    dsl = RecipeDSL(construction=[
        {"op": "triangle", "id": "T", "vertices": ["A", "B", "C"],
         "spec": {"side_AB": 3, "side_BC": 4, "side_CA": 5}},
    ], annotations={"marks": [
        {"kind": "mark_right_angle", "a": "B", "vertex": "A", "b": "C"},
    ]})
    ir = lower_to_ir(dsl)
    sym = compile_defs(ir)
    results = run_checks(ir.checks, sym)
    failed = [r for r in results if not r.passed]
    assert any("annotation: mark_right_angle" in r.message for r in failed)


# ---------------------------------------------------------------------------
# EllipseOp lowering
# ---------------------------------------------------------------------------

def test_ellipse_op_center_axes_lowers():
    from geometry_diagrams.recipe.dsl import EllipseOp
    from geometry_diagrams.ir.ir import EllipseCenterAxes, PointFixed

    ir = lower_to_ir(_dsl([
        PointOp(id="O", coords=[1.0, 3.0]),
        EllipseOp(id="E", center="O", hradius=1.5, vradius=2.0),
    ], mode="grid"))
    ellipses = [d for d in ir.define if hasattr(d, "kind") and d.kind == "ellipse_center_axes"]
    assert len(ellipses) == 1
    assert ellipses[0].hradius == 1.5
    assert ellipses[0].vradius == 2.0
    assert ellipses[0].center == "O"


def test_ellipse_op_bbox_lowers():
    from geometry_diagrams.recipe.dsl import EllipseOp
    from geometry_diagrams.ir.ir import EllipseBBox

    ir = lower_to_ir(_dsl([
        PointOp(id="C1", coords=[0.0, 1.0]),
        PointOp(id="C2", coords=[3.0, 5.0]),
        EllipseOp(id="E", bbox=["C1", "C2"]),
    ], mode="grid"))
    ellipses = [d for d in ir.define if hasattr(d, "kind") and d.kind == "ellipse_bbox"]
    assert len(ellipses) == 1
    assert ellipses[0].corner1 == "C1"
    assert ellipses[0].corner2 == "C2"


def test_ellipse_op_foci_lowers():
    from geometry_diagrams.recipe.dsl import EllipseOp
    from geometry_diagrams.ir.ir import EllipseFoci

    ir = lower_to_ir(_dsl([
        PointOp(id="F1", coords=[-3.0, 0.0]),
        PointOp(id="F2", coords=[3.0, 0.0]),
        EllipseOp(id="E", foci=["F1", "F2"], major_axis=10),
    ], mode="grid"))
    ellipses = [d for d in ir.define if hasattr(d, "kind") and d.kind == "ellipse_foci"]
    assert len(ellipses) == 1
    assert ellipses[0].focus1 == "F1"
    assert ellipses[0].focus2 == "F2"
    assert ellipses[0].major_axis == 10


# ---------------------------------------------------------------------------
# RectangleOp lowering
# ---------------------------------------------------------------------------

def test_rectangle_op_lowers_to_four_points_and_polygon():
    from geometry_diagrams.recipe.dsl import RectangleOp
    ir = lower_to_ir(_dsl([
        RectangleOp(id="rect", vertices=["A","B","C","D"], spec={"side_AB": 4, "side_BC": 3}),
    ]))
    kinds = _kinds(ir)
    assert kinds.count("point_fixed") == 4
    polygons = [d for d in ir.define if d.kind == "polygon"]
    assert len(polygons) == 1
    assert polygons[0].points == ["A", "B", "C", "D"]


def test_rectangle_op_correct_side_lengths():
    import math
    from geometry_diagrams.recipe.dsl import RectangleOp
    from geometry_diagrams.ir.to_sympy import compile_defs
    ir = lower_to_ir(_dsl([
        RectangleOp(id="rect", vertices=["A","B","C","D"], spec={"side_AB": 4, "side_BC": 3}),
    ]))
    sym = compile_defs(ir)
    a = sym["A"]
    b = sym["B"]
    c = sym["C"]
    ab = float(a.distance(b))
    bc = float(b.distance(c))
    assert abs(ab - 4.0) < 1e-6
    assert abs(bc - 3.0) < 1e-6


def test_rectangle_op_auto_right_angle_triple():
    from geometry_diagrams.recipe.dsl import RectangleOp
    from geometry_diagrams.recipe.lower import _Lowerer
    dsl = _dsl([
        RectangleOp(id="rect", vertices=["A","B","C","D"], spec={"side_AB": 4, "side_BC": 3}),
    ])
    lowerer = _Lowerer()
    lowerer.lower(dsl)
    # (B, A, D) triple should be registered
    triples = lowerer._right_angle_triples
    assert any(t[1] == "A" for t in triples)


def test_rectangle_op_bad_spec_raises():
    from geometry_diagrams.recipe.dsl import RectangleOp
    with pytest.raises(Exception):
        lower_to_ir(_dsl([
            RectangleOp(id="rect", vertices=["A","B","C","D"], spec={"side_AB": 4}),
        ]))


# ---------------------------------------------------------------------------
# FillOp lowering
# ---------------------------------------------------------------------------

def test_fill_op_lowers_to_fill_render_op():
    from geometry_diagrams.recipe.dsl import RectangleOp, FillOp
    from geometry_diagrams.ir.ir import Fill
    ir = lower_to_ir(_dsl([
        RectangleOp(id="rect", vertices=["A","B","C","D"], spec={"side_AB": 4, "side_BC": 3}),
        CircleOp(id="circ", center="A", radius=1),
        FillOp(id="shade", obj="circ", holes=["rect"], opacity=0.3),
    ]))
    fill_ops = [r for r in ir.render if isinstance(r, Fill)]
    assert len(fill_ops) == 1
    assert fill_ops[0].obj == "circ"
    assert fill_ops[0].holes == ["rect"]
    assert abs(fill_ops[0].opacity - 0.3) < 1e-9


def test_fill_op_without_holes():
    from geometry_diagrams.recipe.dsl import FillOp
    from geometry_diagrams.ir.ir import Fill
    ir = lower_to_ir(_dsl([
        CircleOp(id="circ", center="O", radius=2),
        PointOp(id="O", coords=[0.0, 0.0]),
        FillOp(id="shade", obj="circ", opacity=0.5),
    ], mode="grid"))
    fill_ops = [r for r in ir.render if isinstance(r, Fill)]
    assert len(fill_ops) == 1
    assert fill_ops[0].holes == []


# ---------------------------------------------------------------------------
# ArcOp
# ---------------------------------------------------------------------------

def test_arc_op_lowers_to_arc_def_and_is_drawable():
    from geometry_diagrams.recipe.dsl import ArcOp
    from geometry_diagrams.ir.ir import ArcCenterStartEnd
    ir = lower_to_ir(_dsl([
        PointOp(id="O", coords=[0.0, 0.0]),
        PointOp(id="A", coords=[1.0, 0.0]),
        PointOp(id="B", coords=[0.0, 1.0]),
        ArcOp(id="arc1", center="O", start="A", end="B"),
    ], mode="grid", annotations=DSLAnnotations(
        auto_draw_all=True, auto_label_points=False,
    )))
    arc_defs = [d for d in ir.define if isinstance(d, ArcCenterStartEnd)]
    assert len(arc_defs) == 1
    assert arc_defs[0].id == "arc1"
    assert arc_defs[0].center == "O"
    assert arc_defs[0].start == "A"
    assert arc_defs[0].end == "B"
    # auto_draw_all should emit a Draw op for the arc
    assert any(r.kind == "draw" and r.obj == "arc1" for r in ir.render)


def test_arc_op_reflex_flag_flows_through():
    from geometry_diagrams.recipe.dsl import ArcOp
    from geometry_diagrams.ir.ir import ArcCenterStartEnd
    ir = lower_to_ir(_dsl([
        PointOp(id="O", coords=[0.0, 0.0]),
        PointOp(id="A", coords=[1.0, 0.0]),
        PointOp(id="B", coords=[0.0, 1.0]),
        ArcOp(id="a", center="O", start="A", end="B", reflex=True),
    ], mode="grid", annotations=DSLAnnotations(
        auto_draw_all=True, auto_label_points=False,
    )))
    arc_defs = [d for d in ir.define if isinstance(d, ArcCenterStartEnd)]
    assert len(arc_defs) == 1
    assert arc_defs[0].reflex is True


# ---------------------------------------------------------------------------
# PolygonFromSidesOp lowering
# ---------------------------------------------------------------------------

def test_polygon_from_sides_lowers_to_n_point_fixed_and_polygon():
    """polygon_from_sides emits N PointFixed defs + 1 Polygon def."""
    from geometry_diagrams.recipe.dsl import PolygonFromSidesOp
    ir = lower_to_ir(_dsl([
        PolygonFromSidesOp(id="quad", vertices=["A","B","C","D"],
                           side_lengths=[7, 24, 20, 15]),
    ]))
    kinds = _kinds(ir)
    assert kinds.count("point_fixed") == 4
    polygons = [d for d in ir.define if d.kind == "polygon"]
    assert len(polygons) == 1
    assert polygons[0].id == "quad"
    assert polygons[0].points == ["A", "B", "C", "D"]
    ids = _ids(ir)
    for v in ["A", "B", "C", "D"]:
        assert v in ids


def test_polygon_from_angles_and_sides_lowers_to_n_point_fixed_and_polygon():
    """polygon_from_angles_and_sides emits N PointFixed defs + 1 Polygon def."""
    from geometry_diagrams.recipe.dsl import PolygonFromAnglesAndSidesOp
    ir = lower_to_ir(_dsl([
        PolygonFromAnglesAndSidesOp(
            id="para",
            vertices=["E", "F", "G", "H"],
            side_lengths=[5.0, 5.0, 5.0, 5.0],
            angles=[100.0, 80.0, 100.0, 80.0],
        ),
    ]))
    kinds = _kinds(ir)
    assert kinds.count("point_fixed") == 4
    polygons = [d for d in ir.define if d.kind == "polygon"]
    assert len(polygons) == 1
    assert polygons[0].id == "para"
    assert polygons[0].points == ["E", "F", "G", "H"]
    ids = _ids(ir)
    for v in ["E", "F", "G", "H"]:
        assert v in ids


# ---------------------------------------------------------------------------
# Label pos field lowering
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("direction", ["above", "below left", "right"])
def test_label_segment_direction_keeps_fraction_automatic(direction):
    """A compass direction selects the side of the segment."""
    from geometry_diagrams.recipe.dsl import LabelSegment as DSLLabelSegment
    from geometry_diagrams.ir.ir import LabelSegment as IRLabelSegment
    dsl = _dsl(
        [TriangleOp(id="T", vertices=["A", "B", "C"],
                    spec={"side_AB": 3, "side_BC": 4, "side_CA": 5})],
        annotations=DSLAnnotations(
            auto_draw_all=False,
            auto_label_points=False,
            labels=[DSLLabelSegment(kind="label_segment", endpoints=["A", "B"],
                                    text="3", pos=direction)],
        ),
    )
    ir = lower_to_ir(dsl)
    seg_labels = [r for r in ir.render if isinstance(r, IRLabelSegment)]
    assert len(seg_labels) == 1
    assert seg_labels[0].pos is None
    assert seg_labels[0].direction == direction


def test_label_segment_pos_auto_lowered_to_none():
    """label_segment with pos='auto' (default) lowers to IR pos=None."""
    from geometry_diagrams.recipe.dsl import LabelSegment as DSLLabelSegment
    from geometry_diagrams.ir.ir import LabelSegment as IRLabelSegment
    dsl = _dsl(
        [TriangleOp(id="T", vertices=["A", "B", "C"],
                    spec={"side_AB": 3, "side_BC": 4, "side_CA": 5})],
        annotations=DSLAnnotations(
            auto_draw_all=False,
            auto_label_points=False,
            labels=[DSLLabelSegment(kind="label_segment", endpoints=["A", "B"],
                                    text="3")],  # default pos="auto"
        ),
    )
    ir = lower_to_ir(dsl)
    seg_labels = [r for r in ir.render if isinstance(r, IRLabelSegment)]
    assert seg_labels[0].pos is None


def test_rectangle_lowering_with_non_abcd_vertices():
    """Non-ABCD vertices keyed by their own real letters should lower correctly."""
    from geometry_diagrams.recipe.dsl import RectangleOp
    dsl = _dsl([RectangleOp(id="rect", vertices=["P","Q","R","S"],
                             spec={"side_PQ": 4, "side_QR": 3})])
    ir = lower_to_ir(dsl)
    kinds = [d.kind for d in ir.define]
    assert kinds.count("point_fixed") == 4
    assert kinds.count("polygon") == 1
    # Check that the correct dimensions were used (P and Q are 4 apart)
    pts = {d.id: (d.x, d.y) for d in ir.define if d.kind == "point_fixed"}
    import math
    pq_dist = math.hypot(pts["Q"][0] - pts["P"][0], pts["Q"][1] - pts["P"][1])
    assert abs(pq_dist - 4.0) < 1e-6


def test_rectangle_lowering_qr_rs():
    """QR + RS adjacent pair should lower correctly."""
    import math
    from geometry_diagrams.recipe.dsl import RectangleOp
    dsl = _dsl([RectangleOp(id="rect", vertices=["P","Q","R","S"],
                             spec={"side_QR": 3, "side_RS": 4})])
    ir = lower_to_ir(dsl)
    kinds = [d.kind for d in ir.define]
    assert kinds.count("point_fixed") == 4
    assert kinds.count("polygon") == 1
    pts = {d.id: (d.x, d.y) for d in ir.define if d.kind == "point_fixed"}
    qr_dist = math.hypot(pts["R"][0] - pts["Q"][0], pts["R"][1] - pts["Q"][1])
    assert abs(qr_dist - 3.0) < 1e-6


def test_rectangle_lowering_rs_sp():
    """RS + SP adjacent pair should lower correctly."""
    import math
    from geometry_diagrams.recipe.dsl import RectangleOp
    dsl = _dsl([RectangleOp(id="rect", vertices=["P","Q","R","S"],
                             spec={"side_RS": 4, "side_SP": 3})])
    ir = lower_to_ir(dsl)
    kinds = [d.kind for d in ir.define]
    assert kinds.count("point_fixed") == 4
    pts = {d.id: (d.x, d.y) for d in ir.define if d.kind == "point_fixed"}
    rs_dist = math.hypot(pts["S"][0] - pts["R"][0], pts["S"][1] - pts["R"][1])
    assert abs(rs_dist - 4.0) < 1e-6


def test_rectangle_lowering_sp_pq():
    """SP + PQ adjacent pair should lower correctly."""
    import math
    from geometry_diagrams.recipe.dsl import RectangleOp
    dsl = _dsl([RectangleOp(id="rect", vertices=["P","Q","R","S"],
                             spec={"side_SP": 3, "side_PQ": 4})])
    ir = lower_to_ir(dsl)
    kinds = [d.kind for d in ir.define]
    assert kinds.count("point_fixed") == 4
    pts = {d.id: (d.x, d.y) for d in ir.define if d.kind == "point_fixed"}
    pq_dist = math.hypot(pts["Q"][0] - pts["P"][0], pts["Q"][1] - pts["P"][1])
    assert abs(pq_dist - 4.0) < 1e-6


# ---------------------------------------------------------------------------
# CircumcircleOp / IncircleOp points= path
# ---------------------------------------------------------------------------

def test_circumcircle_from_points_creates_implicit_triangle():
    """CircumcircleOp with points= should create an implicit triangle and circumcircle."""
    dsl = _dsl([
        PointOp(id="A", coords=[0.0, 0.0]),
        PointOp(id="B", coords=[4.0, 0.0]),
        PointOp(id="C", coords=[2.0, 3.0]),
        CircumcircleOp(id="cc", points=["A", "B", "C"], center="O"),
    ])
    ir = lower_to_ir(dsl)
    ids_ = [d.id for d in ir.define]
    assert "__cc_tri" in ids_          # implicit triangle
    assert "O" in ids_                 # circumcenter
    assert "cc" in ids_                # circumcircle
    contains = [c for c in ir.checks if isinstance(c, Contains)]
    assert len(contains) == 3          # all three points on the circle

def test_incircle_from_points_creates_implicit_triangle():
    """IncircleOp with points= should create an implicit triangle and incircle."""
    dsl = _dsl([
        PointOp(id="A", coords=[0.0, 0.0]),
        PointOp(id="B", coords=[4.0, 0.0]),
        PointOp(id="C", coords=[2.0, 3.0]),
        IncircleOp(id="ic", points=["A", "B", "C"], center="I"),
    ])
    ir = lower_to_ir(dsl)
    ids_ = [d.id for d in ir.define]
    assert "__ic_tri" in ids_
    assert "I" in ids_
    assert "ic" in ids_


# ---------------------------------------------------------------------------
# Fix 1: self-intersection error
# ---------------------------------------------------------------------------

def test_self_intersection_error():
    """intersection(obj, obj) should give a clear 'with itself' error, not a cryptic SymPy error."""
    from geometry_diagrams.ir.to_sympy import compile_defs
    from geometry_diagrams.ir.errors import IRCompileError
    dsl = _dsl([
        PointOp(id="O", coords=[0.0, 0.0]),
        CircleOp(id="c1", center="O", radius=3.0),
        IntersectionOp(id="X", of=["c1", "c1"]),
    ])
    ir = lower_to_ir(dsl)
    with pytest.raises(IRCompileError, match="itself"):
        compile_defs(ir)


# ---------------------------------------------------------------------------
# Fix 2: incircle of polygon
# ---------------------------------------------------------------------------

def test_incircle_of_square():
    """IncircleOp should work with a square polygon, producing center at centroid and radius = half side."""
    dsl = _dsl([
        RectangleOp(
            id="sq", vertices=["A", "B", "C", "D"],
            spec={"side_AB": 4.0, "side_BC": 4.0},
            center=None,
        ),
        IncircleOp(id="ic", of="sq", center="I"),
    ])
    ir = lower_to_ir(dsl)
    ids = [d.id for d in ir.define]
    assert "I" in ids
    assert "ic" in ids
    circle_def = next(d for d in ir.define if d.id == "ic")
    assert isinstance(circle_def.radius, (int, float))
    # Inscribed circle of a 4x4 square has radius 2
    assert abs(circle_def.radius - 2.0) < 1e-6


# ---------------------------------------------------------------------------
# Fix 3: tangent at point on circle
# ---------------------------------------------------------------------------

def test_tangent_at_point_on_circle():
    """tangent_line with at= should emit a line perpendicular to the radius at that point."""
    dsl = _dsl([
        PointOp(id="O", coords=[0.0, 0.0]),
        CircleOp(id="c1", center="O", radius=3.0),
        PointOp(id="P", coords=[3.0, 0.0]),
        TangentLineOp(id="tang", circle="c1", at="P"),
    ])
    ir = lower_to_ir(dsl)
    ids = [d.id for d in ir.define]
    assert "__tang_radius" in ids
    assert "tang" in ids
    radius_def = next(d for d in ir.define if d.id == "__tang_radius")
    tang_def = next(d for d in ir.define if d.id == "tang")
    assert radius_def.kind == "line_through"
    assert set([radius_def.p, radius_def.q]) == {"O", "P"}
    assert tang_def.kind == "line_perp_through"
    assert tang_def.through == "P"
    assert tang_def.to_line == "__tang_radius"


# ---------------------------------------------------------------------------
# Fix 1: self-intersection error — additional cases
# ---------------------------------------------------------------------------

def test_self_intersection_error_segment():
    """intersection(seg, seg) with the same segment should also raise 'itself'."""
    from geometry_diagrams.ir.to_sympy import compile_defs
    from geometry_diagrams.ir.errors import IRCompileError
    dsl = _dsl([
        PointOp(id="A", coords=[0.0, 0.0]),
        PointOp(id="B", coords=[4.0, 0.0]),
        SegmentOp(id="s1", endpoints=["A", "B"]),
        IntersectionOp(id="X", of=["s1", "s1"]),
    ])
    ir = lower_to_ir(dsl)
    with pytest.raises(IRCompileError, match="itself"):
        compile_defs(ir)


# ---------------------------------------------------------------------------
# Fix 2: incircle of polygon — additional cases
# ---------------------------------------------------------------------------

def test_incircle_of_rectangle_radius_is_min_half_side():
    """Inscribed circle of a 4x6 rectangle has radius 2 (= half the shorter side)."""
    dsl = _dsl([
        RectangleOp(
            id="rect", vertices=["A", "B", "C", "D"],
            spec={"side_AB": 6.0, "side_BC": 4.0},
            center=None,
        ),
        IncircleOp(id="ic", of="rect", center="I"),
    ])
    ir = lower_to_ir(dsl)
    circle_def = next(d for d in ir.define if d.id == "ic")
    assert abs(circle_def.radius - 2.0) < 1e-6


def test_incircle_of_polygon_op():
    """IncircleOp works with an explicit PolygonOp whose vertices are already placed."""
    # 6x6 square via raw PolygonOp with pre-placed points
    dsl = _dsl([
        PointOp(id="A", coords=[0.0, 0.0]),
        PointOp(id="B", coords=[6.0, 0.0]),
        PointOp(id="C", coords=[6.0, 6.0]),
        PointOp(id="D", coords=[0.0, 6.0]),
        PolygonOp(id="sq", vertices=["A", "B", "C", "D"]),
        IncircleOp(id="ic", of="sq", center="I"),
    ])
    ir = lower_to_ir(dsl)
    circle_def = next(d for d in ir.define if d.id == "ic")
    center_def = next(d for d in ir.define if d.id == "I")
    assert abs(circle_def.radius - 3.0) < 1e-6
    # Center should be at centroid (3, 3)
    assert abs(center_def.x - 3.0) < 1e-6
    assert abs(center_def.y - 3.0) < 1e-6


def test_polygon_op_injects_implicit_point_for_undefined_vertex():
    """PolygonOp referencing an undefined vertex (e.g. 'O') should get an
    implicit PointFixed(0, 0), matching CircleOp's center-injection behavior."""
    from geometry_diagrams.ir.to_sympy import compile_defs
    dsl = _dsl([
        PointOp(id="P", coords=[4.0, 0.0]),
        PointOp(id="Q", coords=[4.0, 4.0]),
        PointOp(id="R", coords=[0.0, 4.0]),
        PolygonOp(id="sq", vertices=["O", "P", "Q", "R"]),
    ])
    ir = lower_to_ir(dsl)
    origin_def = next(d for d in ir.define if d.id == "O")
    assert origin_def.x == 0.0
    assert origin_def.y == 0.0
    compiled = compile_defs(ir)
    assert tuple(compiled["O"].coordinates) == (0, 0)


def test_incircle_unknown_id_error_lists_available():
    """IncircleOp referencing an unknown id should name available triangles and polygons."""
    dsl = _dsl([
        TriangleOp(id="T", vertices=["A", "B", "C"],
                   spec={"angle_A": 60, "angle_B": 60, "side_AB": 3}),
        IncircleOp(id="ic", of="nosuchpoly", center="I"),
    ])
    with pytest.raises(LoweringError, match="nosuchpoly"):
        lower_to_ir(dsl)


# ---------------------------------------------------------------------------
# Fix 3: tangent at point — additional cases
# ---------------------------------------------------------------------------

def test_tangent_at_point_is_drawable():
    """The tangent line emitted by at= should appear in renders when auto_draw_all=True."""
    dsl = _dsl([
        PointOp(id="O", coords=[0.0, 0.0]),
        CircleOp(id="c1", center="O", radius=5.0),
        PointOp(id="P", coords=[0.0, 5.0]),
        TangentLineOp(id="tang", circle="c1", at="P"),
    ], annotations=DSLAnnotations(auto_draw_all=True, auto_label_points=False))
    ir = lower_to_ir(dsl)
    drawn_ids = {r.obj for r in ir.render if r.kind == "draw"}
    assert "tang" in drawn_ids
    # The helper radius line is implicit — should not be auto-drawn
    assert "__tang_radius" not in drawn_ids


def test_tangent_at_point_geometric_correctness():
    """The compiled tangent line should pass through P and be perpendicular to the radius."""
    import sympy.geometry as spg
    from geometry_diagrams.ir.to_sympy import compile_defs
    dsl = _dsl([
        PointOp(id="O", coords=[0.0, 0.0]),
        CircleOp(id="c1", center="O", radius=3.0),
        PointOp(id="P", coords=[3.0, 0.0]),
        TangentLineOp(id="tang", circle="c1", at="P"),
    ])
    ir = lower_to_ir(dsl)
    sym = compile_defs(ir)
    tang = sym["tang"]
    radius_line = sym["__tang_radius"]
    p = sym["P"]
    # Tangent passes through P
    assert tang.contains(p)
    # Tangent is perpendicular to the radius line
    assert tang.is_perpendicular(radius_line)


def test_tangent_at_unknown_circle_raises():
    """TangentLineOp with at= referencing an unknown circle raises LoweringError."""
    dsl = _dsl([
        PointOp(id="P", coords=[3.0, 0.0]),
        TangentLineOp(id="tang", circle="no_such_circle", at="P"),
    ])
    with pytest.raises(LoweringError, match="no_such_circle"):
        lower_to_ir(dsl)


def test_polygon_on_edge_lowers_to_polygon_on_edge_ir_def():
    """Edge-anchored mode emits PolygonOnEdge IR def; G is NOT PointFixed."""
    from geometry_diagrams.recipe.dsl import PolygonFromAnglesAndSidesOp, PointOp
    from geometry_diagrams.ir.ir import PolygonOnEdge, PointFixed
    ir_out = lower_to_ir(_dsl([
        PointOp(id="B", coords=[3.0, 0.0]),
        PointOp(id="C", coords=[8.0, 0.0]),
        PointOp(id="R", coords=[5.5, -1.0]),  # ref_point below BC
        PolygonFromAnglesAndSidesOp(
            id="tri",
            vertices=["B","C","G"],
            side_lengths=[5.0, 5.0],   # N-1 = 2 sides (CG and GB)
            angles=[60.0, 60.0, 60.0],
            base=["B","C"],
            ref_point="R",
        ),
    ]))
    pol = [d for d in ir_out.define if isinstance(d, PolygonOnEdge)]
    assert len(pol) == 1, f"Expected 1 PolygonOnEdge, got {len(pol)}"
    p = pol[0]
    assert p.a == "B" and p.b == "C" and p.ref == "R"
    assert p.vertex_names == ["B","C","G"]
    assert len(p.side_lengths) == 2  # N-1
    assert p.claimed_base_length is None  # not provided
    # G must NOT be a PointFixed
    fixed_ids = {d.id for d in ir_out.define if isinstance(d, PointFixed)}
    assert "G" not in fixed_ids

def test_polygon_on_edge_n_side_lengths_sets_claimed_base():
    """N side_lengths: claimed_base_length set to side_lengths[0]."""
    from geometry_diagrams.recipe.dsl import PolygonFromAnglesAndSidesOp, PointOp
    from geometry_diagrams.ir.ir import PolygonOnEdge
    ir_out = lower_to_ir(_dsl([
        PointOp(id="B", coords=[0.0, 0.0]),
        PointOp(id="C", coords=[5.0, 0.0]),
        PointOp(id="R", coords=[2.5, -1.0]),
        PolygonFromAnglesAndSidesOp(
            id="tri",
            vertices=["B","C","G"],
            side_lengths=[5.0, 5.0, 5.0],  # N=3; side_lengths[0]=5.0 is the claimed base
            angles=[60.0, 60.0, 60.0],
            base=["B","C"],
            ref_point="R",
        ),
    ]))
    pol = [d for d in ir_out.define if isinstance(d, PolygonOnEdge)]
    assert pol[0].claimed_base_length == 5.0
    assert len(pol[0].side_lengths) == 2  # non-base sides only in IR


def test_sector_op_lowers_to_sector_def():
    """SectorOp lowers to a SectorCenterStartEnd def and is drawable."""
    from geometry_diagrams.recipe.dsl import SectorOp
    from geometry_diagrams.ir.ir import SectorCenterStartEnd
    dsl = _dsl([
        TriangleOp(id="T", vertices=["A","B","C"],
                   spec={"angle_A": 60, "angle_B": 60, "side_AB": 3}),
        SectorOp(id="sec", center="A", start="B", end="C"),
    ])
    ir = lower_to_ir(dsl)
    defs = {d.id: d for d in ir.define}
    assert "sec" in defs
    sec = defs["sec"]
    assert isinstance(sec, SectorCenterStartEnd)
    assert sec.center == "A"
    assert sec.start == "B"
    assert sec.end == "C"
    assert sec.reflex is False


def test_sector_op_reflex():
    from geometry_diagrams.recipe.dsl import SectorOp
    from geometry_diagrams.ir.ir import SectorCenterStartEnd
    dsl = _dsl([
        TriangleOp(id="T", vertices=["A","B","C"],
                   spec={"angle_A": 60, "angle_B": 60, "side_AB": 3}),
        SectorOp(id="sec", center="A", start="B", end="C", reflex=True),
    ])
    ir = lower_to_ir(dsl)
    sec = next(d for d in ir.define if d.id == "sec")
    assert isinstance(sec, SectorCenterStartEnd)
    assert sec.reflex is True


# ---------------------------------------------------------------------------
# RegularSectorsOp
# ---------------------------------------------------------------------------

def test_regular_sectors_emits_n_sectors():
    """RegularSectorsOp with n=4 emits 4 SectorCenterStartEnd defs."""
    from geometry_diagrams.recipe.dsl import RegularSectorsOp
    from geometry_diagrams.ir.ir import SectorCenterStartEnd
    dsl = _dsl([
        PointOp(id="O", coords=[0.0, 0.0]),
        RegularSectorsOp(id="spokes", center="O", radius=3.0, n=4),
    ])
    ir = lower_to_ir(dsl)
    sectors = [d for d in ir.define if isinstance(d, SectorCenterStartEnd)]
    assert len(sectors) == 4


def test_regular_sectors_spoke_points_on_circle():
    """Spoke points are at the correct distance from center."""
    import math
    from geometry_diagrams.recipe.dsl import RegularSectorsOp
    from geometry_diagrams.ir.ir import PointFixed
    dsl = _dsl([
        PointOp(id="O", coords=[0.0, 0.0]),
        RegularSectorsOp(id="spokes", center="O", radius=2.0, n=4),
    ])
    ir = lower_to_ir(dsl)
    spokes = [d for d in ir.define if isinstance(d, PointFixed) and "__r" in d.id]
    assert len(spokes) == 4
    for sp in spokes:
        dist = math.hypot(float(sp.x), float(sp.y))
        assert dist == pytest.approx(2.0, abs=1e-9)


def test_regular_sectors_start_angle():
    """start_angle=90 rotates first spoke to point north."""
    import math
    from geometry_diagrams.recipe.dsl import RegularSectorsOp
    from geometry_diagrams.ir.ir import PointFixed
    dsl = _dsl([
        PointOp(id="O", coords=[0.0, 0.0]),
        RegularSectorsOp(id="spokes", center="O", radius=1.0, n=4, start_angle=90.0),
    ])
    ir = lower_to_ir(dsl)
    spoke0 = next(d for d in ir.define if d.id == "spokes__r0")
    assert float(spoke0.x) == pytest.approx(0.0, abs=1e-9)
    assert float(spoke0.y) == pytest.approx(1.0, abs=1e-9)


def test_regular_sectors_sectors_share_boundary_points():
    """Adjacent sectors share spoke endpoint IDs (sector k end == sector k+1 start)."""
    from geometry_diagrams.recipe.dsl import RegularSectorsOp
    from geometry_diagrams.ir.ir import SectorCenterStartEnd
    dsl = _dsl([
        PointOp(id="O", coords=[0.0, 0.0]),
        RegularSectorsOp(id="w", center="O", radius=3.0, n=3),
    ])
    ir = lower_to_ir(dsl)
    sectors = sorted(
        [d for d in ir.define if isinstance(d, SectorCenterStartEnd)],
        key=lambda s: s.id,
    )
    assert len(sectors) == 3
    # Each sector's end matches the next sector's start
    for i in range(3):
        assert sectors[i].end == sectors[(i + 1) % 3].start


# ---------------------------------------------------------------------------
# mark_angle.expected validation (label_only was removed — it was a no-op
# beyond omitting `expected`, see commit history; a stated-but-inconsistent
# angle now belongs on label_angle with given=True instead, see below)
# ---------------------------------------------------------------------------

def test_mark_angle_without_expected_never_raises():
    """Omitting `expected` entirely (the label_only replacement) always lowers
    without error, regardless of the actual constructed angle.

    Triangle with sides AB=12, BC=18 (right-angle at B). The actual angle at C
    is ~33.7°; no assertion is made about it here.
    """
    dsl = RecipeDSL(construction=[
        {"op": "triangle", "id": "T", "vertices": ["A", "B", "C"],
         "spec": {"right_angle_at": "B", "side_AB": 12, "side_BC": 18}},
    ], annotations={"marks": [
        {"kind": "mark_angle", "a": "B", "vertex": "C", "b": "A"},
    ]})
    ir = lower_to_ir(dsl)  # must not raise
    from geometry_diagrams.ir.ir import MarkAngles
    mark_ops = [op for op in ir.render if isinstance(op, MarkAngles)]
    assert len(mark_ops) >= 1


def test_mark_angle_with_expected_raises_on_inconsistent_value():
    """With `expected` given, a value far from actual raises LoweringError.

    The actual angle at C is ~33.7°. Using expected=60 (>5° away) triggers the check.
    """
    with pytest.raises(LoweringError):
        lower_to_ir(RecipeDSL(construction=[
            {"op": "triangle", "id": "T", "vertices": ["A", "B", "C"],
             "spec": {"right_angle_at": "B", "side_AB": 12, "side_BC": 18}},
        ], annotations={"marks": [
            {"kind": "mark_angle", "a": "B", "vertex": "C", "b": "A",
             "expected": 60},
        ]}))


# ---------------------------------------------------------------------------
# label_angle: text=None auto-derives from constructed geometry; a bare
# numeric-degree text is validated against it unless given=True; anything
# else (algebraic, numbering, ...) passes through unchecked.
# ---------------------------------------------------------------------------

def _label_angle_text(ir: DiagramIR) -> str:
    from geometry_diagrams.ir.ir import LabelAngle as IRLabelAngle
    labels = [r for r in ir.render if isinstance(r, IRLabelAngle)]
    assert len(labels) == 1
    return labels[0].text


def test_label_angle_auto_derives_text_when_omitted():
    dsl = RecipeDSL(construction=[
        {"op": "point", "id": "A", "coords": [0.0, 0.0]},
        {"op": "point", "id": "B", "coords": [4.0, 0.0]},
        {"op": "point", "id": "C", "coords": [0.0, 4.0]},
    ], annotations={"labels": [
        {"kind": "label_angle", "a": "B", "vertex": "A", "b": "C"},
    ]})
    ir = lower_to_ir(dsl)
    assert _label_angle_text(ir) == "90°"


def test_label_angle_matching_numeric_text_passes():
    dsl = RecipeDSL(construction=[
        {"op": "point", "id": "A", "coords": [0.0, 0.0]},
        {"op": "point", "id": "B", "coords": [4.0, 0.0]},
        {"op": "point", "id": "C", "coords": [0.0, 4.0]},
    ], annotations={"labels": [
        {"kind": "label_angle", "a": "B", "vertex": "A", "b": "C", "text": "90°"},
    ]})
    ir = lower_to_ir(dsl)
    assert _label_angle_text(ir) == "90°"


def test_label_angle_mismatched_numeric_text_raises_by_default():
    with pytest.raises(LoweringError):
        lower_to_ir(RecipeDSL(construction=[
            {"op": "point", "id": "A", "coords": [0.0, 0.0]},
            {"op": "point", "id": "B", "coords": [4.0, 0.0]},
            {"op": "point", "id": "C", "coords": [0.0, 4.0]},
        ], annotations={"labels": [
            {"kind": "label_angle", "a": "B", "vertex": "A", "b": "C", "text": "70°"},
        ]}))


def test_label_angle_mismatched_numeric_text_allowed_with_given():
    """given=True is the label_only replacement: a problem's stated (but not
    exactly reproduced) value is shown as-is, no assertion made."""
    dsl = RecipeDSL(construction=[
        {"op": "point", "id": "A", "coords": [0.0, 0.0]},
        {"op": "point", "id": "B", "coords": [4.0, 0.0]},
        {"op": "point", "id": "C", "coords": [0.0, 4.0]},
    ], annotations={"labels": [
        {"kind": "label_angle", "a": "B", "vertex": "A", "b": "C", "text": "70°", "given": True},
    ]})
    ir = lower_to_ir(dsl)
    assert _label_angle_text(ir) == "70°"


def test_label_angle_non_numeric_text_passes_through_unchecked():
    """Algebraic labels ("x°") and angle numbering ("1") have no single
    checkable geometric value — always passed through as written."""
    for text in ("x°", "2x", "1", "\\alpha"):
        dsl = RecipeDSL(construction=[
            {"op": "point", "id": "A", "coords": [0.0, 0.0]},
            {"op": "point", "id": "B", "coords": [4.0, 0.0]},
            {"op": "point", "id": "C", "coords": [0.0, 4.0]},
        ], annotations={"labels": [
            {"kind": "label_angle", "a": "B", "vertex": "A", "b": "C", "text": text},
        ]})
        ir = lower_to_ir(dsl)
        assert _label_angle_text(ir) == text


# ---------------------------------------------------------------------------
# polygon_from_angles_and_sides: N-1 side_lengths (infer closing side)
# ---------------------------------------------------------------------------

def test_polygon_from_angles_and_sides_n_minus_1_sides_l_shape():
    """L-shape hexagon: 6 angles, 5 explicit sides → infer 6th (A→F = 4)."""
    from geometry_diagrams.recipe.solve import solve_polygon_from_angles_and_sides
    vertices = ["F", "E", "D", "C", "B", "A"]
    angles   = [90, 90, 90, 270, 90, 90]
    sides_5  = [6.0, 2.0, 3.0, 2.0, 3.0]   # omit A→F = 4
    coords = solve_polygon_from_angles_and_sides(vertices, sides_5, angles)
    assert set(coords.keys()) == set(vertices)
    # A→F distance should be ~4
    ax, ay = coords["A"]
    fx, fy = coords["F"]
    assert abs(math.hypot(ax - fx, ay - fy) - 4.0) < 0.01


def test_polygon_from_angles_and_sides_n_minus_1_sides_rectangle():
    """Rectangle: 4 angles (all 90), 3 explicit sides → infer 4th."""
    from geometry_diagrams.recipe.solve import solve_polygon_from_angles_and_sides
    vertices = ["A", "B", "C", "D"]
    angles   = [90, 90, 90, 90]
    sides_3  = [5.0, 3.0, 5.0]   # omit D→A = 3
    coords = solve_polygon_from_angles_and_sides(vertices, sides_3, angles)
    ax, ay = coords["A"]
    dx, dy = coords["D"]
    assert abs(math.hypot(ax - dx, ay - dy) - 3.0) < 0.01


def test_polygon_from_angles_and_sides_n_minus_1_sides_inconsistent_raises():
    """Wildly wrong side length → SpecError on closing direction mismatch."""
    from geometry_diagrams.recipe.solve import solve_polygon_from_angles_and_sides, SpecError
    vertices = ["F", "E", "D", "C", "B", "A"]
    angles   = [90, 90, 90, 270, 90, 90]
    bad_5    = [6.0, 2.0, 3.0, 2.0, 999.0]   # last side wildly wrong
    with pytest.raises(SpecError, match="inconsistent"):
        solve_polygon_from_angles_and_sides(vertices, bad_5, angles)


def test_polygon_from_angles_and_sides_dsl_n_minus_1_sides_accepted():
    """DSL validator accepts N-1 side_lengths in standalone mode."""
    from geometry_diagrams.recipe.dsl import PolygonFromAnglesAndSidesOp
    op = PolygonFromAnglesAndSidesOp(
        id="lshape",
        vertices=["F","E","D","C","B","A"],
        side_lengths=[6.0, 2.0, 3.0, 2.0, 3.0],   # 5 of 6
        angles=[90, 90, 90, 270, 90, 90],
    )
    assert len(op.side_lengths) == 5


def test_mark_angle_pair_lowers_to_pending():
    from geometry_diagrams.recipe.dsl import RecipeDSL
    dsl = RecipeDSL.model_validate({
        "mode": "grid",
        "construction": [
            {"op": "point", "id": "G", "coords": [0, 2]},
            {"op": "point", "id": "H", "coords": [0, 0]},
            {"op": "point", "id": "A", "coords": [-1, 2]},
            {"op": "point", "id": "D", "coords": [1, 0]},
        ],
        "annotations": {
            "marks": [
                {"kind": "mark_angle_pair", "relation": "alternate_interior",
                 "vertices": ["G", "H"], "rays_along": ["A", "D"], "group": 2},
            ],
        },
    })
    diagram_ir = lower_to_ir(dsl)
    assert len(diagram_ir.pending_angle_pairs) == 1
    pending = diagram_ir.pending_angle_pairs[0]
    assert pending.v1 == "G"
    assert pending.v2 == "H"
    assert pending.relation == "alternate_interior"
    assert pending.ray_ref_v1 == "A"
    assert pending.ray_ref_v2 == "D"
    assert pending.group == "2"
    # No MarkAngles should be emitted yet — resolution happens post-compile.
    assert not any(r.kind == "mark_angles" for r in diagram_ir.render)


# ---------------------------------------------------------------------------
# mark_arcs / label_along_arc
# ---------------------------------------------------------------------------

def _arc_dsl(marks=None, labels=None):
    return RecipeDSL.model_validate({
        "mode": "grid",
        "construction": [
            {"op": "point", "id": "O", "coords": [0, 0]},
            {"op": "point", "id": "P", "coords": [1, 0]},
            {"op": "point", "id": "Q", "coords": [0, 1]},
            {"op": "arc", "id": "arc1", "center": "O", "start": "P", "end": "Q"},
        ],
        "annotations": {
            "marks": marks or [],
            "labels": labels or [],
        },
    })


def test_mark_arcs_lowered():
    """marks: [{kind: mark_arcs, ...}] → ir.MarkArcs render op referencing an
    already-defined arc id."""
    from geometry_diagrams.ir.ir import MarkArcs as IRMarkArcs
    dsl = _arc_dsl(marks=[{"kind": "mark_arcs", "arcs": ["arc1"], "group": 1}])
    ir = lower_to_ir(dsl)
    arc_marks = [r for r in ir.render if isinstance(r, IRMarkArcs)]
    assert len(arc_marks) == 1
    assert arc_marks[0].arcs == ["arc1"]
    assert arc_marks[0].group == "1"


def test_mark_arcs_group_omitted_is_none():
    from geometry_diagrams.ir.ir import MarkArcs as IRMarkArcs
    dsl = _arc_dsl(marks=[{"kind": "mark_arcs", "arcs": ["arc1"]}])
    ir = lower_to_ir(dsl)
    arc_marks = [r for r in ir.render if isinstance(r, IRMarkArcs)]
    assert len(arc_marks) == 1
    assert arc_marks[0].group is None


def test_label_along_arc_lowered():
    """labels: [{kind: label_along_arc, ...}] → ir.LabelAlongArc render op,
    a close-to-pure field passthrough."""
    from geometry_diagrams.ir.ir import LabelAlongArc as IRLabelAlongArc
    dsl = _arc_dsl(labels=[{
        "kind": "label_along_arc", "arc": "arc1", "text": "R",
        "side": "inside", "pos": 0.25, "flip": True,
    }])
    ir = lower_to_ir(dsl)
    label_ops = [r for r in ir.render if isinstance(r, IRLabelAlongArc)]
    assert len(label_ops) == 1
    op = label_ops[0]
    assert op.arc == "arc1"
    assert op.text == "R"
    assert op.side == "inside"
    assert op.pos == 0.25
    assert op.flip is True


def test_label_along_arc_defaults_match_render_op_defaults():
    """Omitted placement fields fall back to ir.LabelAlongArc's own defaults
    (side='outside', pos=0.5, flip=None), not some separate DSL default."""
    from geometry_diagrams.ir.ir import LabelAlongArc as IRLabelAlongArc
    dsl = _arc_dsl(labels=[{"kind": "label_along_arc", "arc": "arc1", "text": "R"}])
    ir = lower_to_ir(dsl)
    op = [r for r in ir.render if isinstance(r, IRLabelAlongArc)][0]
    assert op.side == "outside"
    assert op.pos == 0.5
    assert op.flip is None


def test_mark_equal_lengths_and_mark_arcs_share_group_resolve_same_tick_count():
    """A segment marked equal (mark_equal_lengths) and an arc marked equal
    (mark_arcs) sharing the same group name must resolve to the same tick
    count — ir.MarkArcs was specifically designed to share ir.MarkSegments'
    group namespace (plain stringification, NOT mark_parallel's "parallel_N"
    prefixed convention), so a chord and an arc marked congruent in the same
    recipe get the same visual tick count.
    """
    import re
    from geometry_diagrams.ir.ir import MarkSegments, MarkArcs as IRMarkArcs
    from geometry_diagrams.ir.render_util import resolve_mark_group_indices

    dsl = RecipeDSL.model_validate({
        "mode": "grid",
        "construction": [
            {"op": "point", "id": "A", "coords": [0, 0]},
            {"op": "point", "id": "B", "coords": [3, 0]},
            {"op": "point", "id": "O", "coords": [0, 0]},
            {"op": "point", "id": "P", "coords": [1, 0]},
            {"op": "point", "id": "Q", "coords": [0, 1]},
            {"op": "arc", "id": "arc1", "center": "O", "start": "P", "end": "Q"},
        ],
        "annotations": {
            "marks": [
                {"kind": "mark_equal_lengths", "segments": [["A", "B"]], "group": 7},
                {"kind": "mark_arcs", "arcs": ["arc1"], "group": 7},
            ],
        },
    })
    ir = lower_to_ir(dsl)
    seg_mark = [r for r in ir.render if isinstance(r, MarkSegments)][0]
    arc_mark = [r for r in ir.render if isinstance(r, IRMarkArcs)][0]

    # Plain stringification, shared namespace — not "parallel_7" or similar.
    assert seg_mark.group == "7"
    assert arc_mark.group == "7"
    assert seg_mark.group == arc_mark.group

    # And the shared group actually resolves to the same tick count under
    # the renderers' own group->count resolution logic.
    tick_re = re.compile(r"^tick(\d+)$")
    counts = resolve_mark_group_indices([seg_mark.group, arc_mark.group], tick_re)
    assert counts[seg_mark.group] == counts[arc_mark.group]


# ---------------------------------------------------------------------------
# circle_tangent_at construction op
# ---------------------------------------------------------------------------

def test_circle_tangent_at_lowers_to_circle_tangent_at_def():
    """circle_tangent_at should emit an ir.CircleTangentAt def with the given fields."""
    from geometry_diagrams.recipe.dsl import CircleTangentAtOp
    from geometry_diagrams.ir.ir import CircleTangentAt

    dsl = _dsl([
        PointOp(id="O", coords=[0.0, 0.0]),
        CircleOp(id="c1", center="O", radius=3.0),
        PointOp(id="P", coords=[3.0, 0.0]),
        CircleTangentAtOp(id="c2", circle="c1", point="P", radius=1.0, tangency="external"),
    ])
    ir = lower_to_ir(dsl)
    tangent_def = next(d for d in ir.define if d.id == "c2")
    assert isinstance(tangent_def, CircleTangentAt)
    assert tangent_def.circle == "c1"
    assert tangent_def.point == "P"
    assert tangent_def.radius == 1.0
    assert tangent_def.tangency == "external"


def test_circle_tangent_at_registers_derived_center_for_later_reference():
    """The new circle's center should be registered under tangent_circle_center_id(id)
    in the lowerer's circle-center tracking, so a later tangent-at construction
    referencing the new circle by id can find its center."""
    from geometry_diagrams.recipe.dsl import CircleTangentAtOp
    from geometry_diagrams.ir.ir import tangent_circle_center_id, LineThrough

    dsl = _dsl([
        PointOp(id="O", coords=[0.0, 0.0]),
        CircleOp(id="c1", center="O", radius=3.0),
        PointOp(id="P", coords=[3.0, 0.0]),
        CircleTangentAtOp(id="c2", circle="c1", point="P", radius=1.0),
        PointOp(id="Q", coords=[5.0, 0.0]),
        TangentLineOp(id="tang2", circle="c2", at="Q"),
    ])
    ir = lower_to_ir(dsl)
    radius_line = next(d for d in ir.define if d.id == "__tang2_radius")
    assert isinstance(radius_line, LineThrough)
    assert set([radius_line.p, radius_line.q]) == {tangent_circle_center_id("c2"), "Q"}


def test_circle_tangent_at_emits_circles_tangent_check():
    """Lowering circle_tangent_at should append an auto-generated CirclesTangent check."""
    from geometry_diagrams.recipe.dsl import CircleTangentAtOp
    from geometry_diagrams.ir.ir import CirclesTangent

    dsl = _dsl([
        PointOp(id="O", coords=[0.0, 0.0]),
        CircleOp(id="c1", center="O", radius=3.0),
        PointOp(id="P", coords=[3.0, 0.0]),
        CircleTangentAtOp(id="c2", circle="c1", point="P", radius=1.0, tangency="internal"),
    ])
    ir = lower_to_ir(dsl)
    tangent_checks = [c for c in ir.checks if isinstance(c, CirclesTangent)]
    assert len(tangent_checks) == 1
    assert tangent_checks[0].c1 == "c1"
    assert tangent_checks[0].c2 == "c2"


def test_circle_tangent_at_is_drawable():
    """The new circle should appear in renders when auto_draw_all=True."""
    from geometry_diagrams.recipe.dsl import CircleTangentAtOp

    dsl = _dsl([
        PointOp(id="O", coords=[0.0, 0.0]),
        CircleOp(id="c1", center="O", radius=3.0),
        PointOp(id="P", coords=[3.0, 0.0]),
        CircleTangentAtOp(id="c2", circle="c1", point="P", radius=1.0),
    ], annotations=DSLAnnotations(auto_draw_all=True, auto_label_points=False))
    ir = lower_to_ir(dsl)
    drawn_ids = {r.obj for r in ir.render if r.kind == "draw"}
    assert "c2" in drawn_ids


def test_circle_tangent_at_unknown_circle_raises():
    """circle_tangent_at referencing an unknown circle raises LoweringError."""
    from geometry_diagrams.recipe.dsl import CircleTangentAtOp

    dsl = _dsl([
        PointOp(id="P", coords=[3.0, 0.0]),
        CircleTangentAtOp(id="c2", circle="no_such_circle", point="P", radius=1.0),
    ])
    with pytest.raises(LoweringError, match="no_such_circle"):
        lower_to_ir(dsl)


# ---------------------------------------------------------------------------
# Explicit `checks:` field wiring
# ---------------------------------------------------------------------------

def test_check_distance_lowers_to_distance_equals_and_registers_a_segment():
    from geometry_diagrams.recipe.dsl import CheckDistance
    from geometry_diagrams.ir.ir import DistanceEquals

    dsl = _dsl(
        [PointOp(id="A", coords=[0.0, 0.0]), PointOp(id="B", coords=[3.0, 0.0])],
        checks=[CheckDistance(points=["A", "B"], expected=5.0)],
    )
    ir = lower_to_ir(dsl)
    distance_checks = [c for c in ir.checks if isinstance(c, DistanceEquals)]
    assert len(distance_checks) == 1
    assert distance_checks[0].expected == 5.0
    seg = next(d for d in ir.define if isinstance(d, Segment) and d.id == distance_checks[0].seg)
    assert {seg.a, seg.b} == {"A", "B"}


def test_check_parallel_lowers_to_parallel_and_reuses_existing_segments():
    """A segment already drawn for the pair must be reused, not duplicated --
    same dedup guarantee _ensure_segment already gives mark_equal_lengths."""
    from geometry_diagrams.recipe.dsl import CheckParallel
    from geometry_diagrams.ir.ir import Parallel

    dsl = _dsl(
        [
            PointOp(id="A", coords=[0.0, 0.0]), PointOp(id="B", coords=[3.0, 0.0]),
            PointOp(id="C", coords=[0.0, 2.0]), PointOp(id="D", coords=[3.0, 2.0]),
            SegmentOp(id="ab", endpoints=["A", "B"]),
        ],
        checks=[CheckParallel(seg1=["A", "B"], seg2=["C", "D"])],
    )
    ir = lower_to_ir(dsl)
    parallel_checks = [c for c in ir.checks if isinstance(c, Parallel)]
    assert len(parallel_checks) == 1
    assert parallel_checks[0].l1 == "ab"  # reused, not a fresh __mark_seg_A_B
    seg_defs = [d for d in ir.define if isinstance(d, Segment)]
    assert len(seg_defs) == 2  # "ab" plus one new segment for C-D, no duplicate


def test_check_perpendicular_lowers_to_perpendicular():
    from geometry_diagrams.recipe.dsl import CheckPerpendicular
    from geometry_diagrams.ir.ir import Perpendicular

    dsl = _dsl(
        [
            PointOp(id="A", coords=[0.0, 0.0]), PointOp(id="B", coords=[3.0, 0.0]),
            PointOp(id="C", coords=[0.0, 2.0]),
        ],
        checks=[CheckPerpendicular(seg1=["A", "B"], seg2=["A", "C"])],
    )
    ir = lower_to_ir(dsl)
    perp_checks = [c for c in ir.checks if isinstance(c, Perpendicular)]
    assert len(perp_checks) == 1


def test_check_angle_equals_lowers_to_angle_value():
    from geometry_diagrams.recipe.dsl import CheckAngleEquals
    from geometry_diagrams.ir.ir import AngleValue

    dsl = _dsl(
        [
            PointOp(id="A", coords=[0.0, 0.0]), PointOp(id="B", coords=[3.0, 0.0]),
            PointOp(id="C", coords=[0.0, 2.0]),
        ],
        checks=[CheckAngleEquals(points=["B", "A", "C"], expected=90.0)],
    )
    ir = lower_to_ir(dsl)
    angle_checks = [c for c in ir.checks if isinstance(c, AngleValue)]
    assert len(angle_checks) == 1
    assert (angle_checks[0].angle.a, angle_checks[0].angle.o, angle_checks[0].angle.b) == ("B", "A", "C")
    assert angle_checks[0].expected_deg == 90.0


def test_check_collinear_lowers_to_collinear():
    from geometry_diagrams.recipe.dsl import CheckCollinear
    from geometry_diagrams.ir.ir import Collinear

    dsl = _dsl(
        [PointOp(id="A", coords=[0.0, 0.0]), PointOp(id="B", coords=[1.0, 1.0]), PointOp(id="C", coords=[2.0, 2.0])],
        checks=[CheckCollinear(points=["A", "B", "C"])],
    )
    ir = lower_to_ir(dsl)
    collinear_checks = [c for c in ir.checks if isinstance(c, Collinear)]
    assert len(collinear_checks) == 1
    assert collinear_checks[0].points == ["A", "B", "C"]


def test_check_on_circle_lowers_to_contains():
    from geometry_diagrams.recipe.dsl import CheckPointOnCircle

    dsl = _dsl(
        [PointOp(id="O", coords=[0.0, 0.0]), CircleOp(id="c1", center="O", radius=3.0), PointOp(id="P", coords=[3.0, 0.0])],
        checks=[CheckPointOnCircle(point="P", circle="c1")],
    )
    ir = lower_to_ir(dsl)
    contains_checks = [c for c in ir.checks if isinstance(c, Contains)]
    assert len(contains_checks) == 1
    assert (contains_checks[0].p, contains_checks[0].obj) == ("P", "c1")


def test_check_tangent_between_a_line_and_a_circle_lowers_to_tangent():
    from geometry_diagrams.recipe.dsl import CheckTangent
    from geometry_diagrams.ir.ir import Tangent

    dsl = _dsl(
        [
            PointOp(id="O", coords=[0.0, 0.0]), CircleOp(id="c1", center="O", radius=3.0),
            PointOp(id="P", coords=[3.0, 0.0]), PointOp(id="Q", coords=[3.0, 5.0]),
            LineThroughOp(id="L1", points=["P", "Q"]),
        ],
        checks=[CheckTangent(obj1="c1", obj2="L1")],
    )
    ir = lower_to_ir(dsl)
    tangent_checks = [c for c in ir.checks if isinstance(c, Tangent)]
    assert len(tangent_checks) == 1
    assert (tangent_checks[0].line, tangent_checks[0].circle) == ("L1", "c1")


def test_check_tangent_argument_order_is_disambiguated_not_positional():
    """obj1/obj2 carry no type tag in the DSL -- the line-vs-circle role must
    come from which one is a known circle id, not from argument position."""
    from geometry_diagrams.recipe.dsl import CheckTangent
    from geometry_diagrams.ir.ir import Tangent

    dsl = _dsl(
        [
            PointOp(id="O", coords=[0.0, 0.0]), CircleOp(id="c1", center="O", radius=3.0),
            PointOp(id="P", coords=[3.0, 0.0]), PointOp(id="Q", coords=[3.0, 5.0]),
            LineThroughOp(id="L1", points=["P", "Q"]),
        ],
        checks=[CheckTangent(obj1="L1", obj2="c1")],  # line first this time
    )
    ir = lower_to_ir(dsl)
    tangent_checks = [c for c in ir.checks if isinstance(c, Tangent)]
    assert len(tangent_checks) == 1
    assert (tangent_checks[0].line, tangent_checks[0].circle) == ("L1", "c1")


def test_check_tangent_between_two_circles_lowers_to_circles_tangent():
    from geometry_diagrams.recipe.dsl import CheckTangent
    from geometry_diagrams.ir.ir import CirclesTangent

    dsl = _dsl(
        [
            PointOp(id="O1", coords=[0.0, 0.0]), CircleOp(id="c1", center="O1", radius=3.0),
            PointOp(id="O2", coords=[6.0, 0.0]), CircleOp(id="c2", center="O2", radius=3.0),
        ],
        checks=[CheckTangent(obj1="c1", obj2="c2")],
    )
    ir = lower_to_ir(dsl)
    tangent_checks = [c for c in ir.checks if isinstance(c, CirclesTangent)]
    assert len(tangent_checks) == 1
    assert (tangent_checks[0].c1, tangent_checks[0].c2) == ("c1", "c2")


def test_check_tangent_neither_id_a_circle_raises():
    from geometry_diagrams.recipe.dsl import CheckTangent

    dsl = _dsl(
        [
            PointOp(id="P", coords=[0.0, 0.0]), PointOp(id="Q", coords=[1.0, 0.0]),
            PointOp(id="R", coords=[0.0, 1.0]), PointOp(id="S", coords=[1.0, 1.0]),
            LineThroughOp(id="L1", points=["P", "Q"]),
            LineThroughOp(id="L2", points=["R", "S"]),
        ],
        checks=[CheckTangent(obj1="L1", obj2="L2")],
    )
    with pytest.raises(LoweringError, match="tangent"):
        lower_to_ir(dsl)


def test_explicit_checks_are_tagged_distinctly_from_auto_generated_ones():
    """Explicit checks must be attributable back to the checks: field, not
    confused with a construction op's own auto-generated safety-net check."""
    from geometry_diagrams.recipe.dsl import CircleTangentAtOp, CheckCollinear

    dsl = _dsl(
        [
            PointOp(id="O", coords=[0.0, 0.0]), CircleOp(id="c1", center="O", radius=3.0),
            PointOp(id="P", coords=[3.0, 0.0]),
            CircleTangentAtOp(id="c2", circle="c1", point="P", radius=1.0),
            PointOp(id="X", coords=[1.0, 1.0]), PointOp(id="Y", coords=[2.0, 2.0]),
        ],
        checks=[CheckCollinear(points=["P", "X", "Y"])],
    )
    ir = lower_to_ir(dsl)
    assert len(ir.checks) == 2
    sources = {c.source for c in ir.checks}
    assert any(s and s.startswith("explicit check:") for s in sources)
    assert any(s is None for s in sources)  # circle_tangent_at's own auto-generated check


# ---------------------------------------------------------------------------
# Synthetic invisible LineThrough for coordinate-only points that are
# collinear with named points by construction (extend_segment, point_along,
# point_external) — lets an angle-mark leg use these points without the
# model having to add a purely decorative segment. See checks.py's
# _build_linear_pairs geometric fallback, which these feed.
# ---------------------------------------------------------------------------

def _synthetic_line_through(ir: DiagramIR, p: str, q: str) -> LineThrough | None:
    for d in ir.define:
        if isinstance(d, LineThrough) and d.id.startswith("__") and {d.p, d.q} == {p, q}:
            return d
    return None


def test_extend_segment_registers_synthetic_invisible_linethrough():
    dsl = _dsl(
        [
            PointOp(id="B", coords=[0.0, 0.0]),
            PointOp(id="C", coords=[1.0, 0.0]),
            ExtendSegmentOp(id="D", segment=["B", "C"], beyond="C", by=1.0),
        ],
        annotations=DSLAnnotations(auto_draw_all=True, auto_label_points=False),
    )
    ir = lower_to_ir(dsl)
    # p=B (the segment's other, non-extended endpoint), not C: using the far
    # anchor rather than the immediately-adjacent point is what makes a
    # CHAIN of extensions work (extend BC beyond C to D, then CD beyond D to
    # E) — each new synthetic line still reaches back to the original B, so
    # B and E end up on the same registered line without needing to track
    # the whole chain explicitly.
    line = _synthetic_line_through(ir, "B", "D")
    assert line is not None, f"no synthetic LineThrough(B,D) found in {ir.define}"
    # Never auto-drawn, despite auto_draw_all=True.
    assert not any(getattr(r, "obj", None) == line.id for r in ir.render)


def test_point_along_registers_synthetic_invisible_linethrough():
    dsl = _dsl(
        [
            PointOp(id="A", coords=[0.0, 0.0]),
            PointOp(id="B", coords=[1.0, 0.0]),
            SegmentOp(id="s1", endpoints=["A", "B"]),
            PointAlongOp(id="P", on="s1", **{"from": "A"}, toward="B", distance=5.0),
        ],
        annotations=DSLAnnotations(auto_draw_all=True, auto_label_points=False),
    )
    ir = lower_to_ir(dsl)
    line = _synthetic_line_through(ir, "A", "B")
    assert line is not None, f"no synthetic LineThrough(A,B) found in {ir.define}"
    assert not any(getattr(r, "obj", None) == line.id for r in ir.render)


def test_point_external_registers_synthetic_invisible_linethrough():
    dsl = _dsl(
        [
            PointOp(id="O", coords=[0.0, 0.0]),
            CircleOp(id="c1", center="O", radius=3.0),
            PointExternalOp(id="Q", relative_to="c1", direction=0.0, distance_ratio=2.0),
        ],
        annotations=DSLAnnotations(auto_draw_all=True, auto_label_points=False),
    )
    ir = lower_to_ir(dsl)
    line = _synthetic_line_through(ir, "O", "Q")
    assert line is not None, f"no synthetic LineThrough(O,Q) found in {ir.define}"
    assert not any(getattr(r, "obj", None) == line.id for r in ir.render)


def test_chained_extend_segment_validates_angle_across_the_whole_chain():
    """extend BC beyond C to D, then CD beyond D to E: B, C, D, E all lie on
    one real line. Each extend_segment call registers its own synthetic
    LineThrough back to the ORIGINAL far anchor (not the immediately-prior
    point), so an angle mark spanning the two ends of the chain (B and E)
    validates without any explicit connecting segment — this is the actual
    motivating case for using an unbounded LineThrough rather than a bounded
    Segment (see lower.py's _lower_extend_segment)."""
    from geometry_diagrams.ir.checks import check_render_angles
    from geometry_diagrams.ir.to_sympy import compile_defs

    dsl = _dsl(
        [
            PointOp(id="B", coords=[0.0, 0.0]),
            PointOp(id="C", coords=[1.0, 0.0]),
            SegmentOp(id="s1", endpoints=["B", "C"]),
            ExtendSegmentOp(id="D", segment=["B", "C"], beyond="C", by=1.0),
            ExtendSegmentOp(id="E", segment=["C", "D"], beyond="D", by=1.0),
            PointOp(id="G", coords=[3.0, 3.0]),
            SegmentOp(id="s2", endpoints=["E", "G"]),
        ],
        annotations=DSLAnnotations(
            auto_draw_all=True, auto_label_points=False,
            marks=[{"kind": "mark_angle", "a": "B", "vertex": "E", "b": "G"}],
        ),
    )
    ir = lower_to_ir(dsl)
    sym = compile_defs(ir)
    assert check_render_angles(ir, sym) == []


def test_canvas_op_passes_styling_fields_to_ir_canvas():
    dsl = RecipeDSL(
        mode="grid",
        construction=[
            CanvasOp(
                id="canvas", x_range=[0, 40], y_range=[0, 450], axes=True,
                show_ticks=True, show_tick_labels=True, show_axis_labels=True,
                x_tick_step=5, y_tick_step=50, grid=True, grid_step=5, aspect=0.1,
            ),
            PointOp(id="A", coords=[10.0, 100.0]),
        ],
        annotations=DSLAnnotations(auto_draw_all=False, auto_label_points=False),
    )
    c = lower_to_ir(dsl).canvas
    assert (c.show_ticks, c.show_tick_labels, c.show_axis_labels) == (True, True, True)
    assert (c.x_tick_step, c.y_tick_step, c.grid_step, c.aspect) == (5, 50, 5, 0.1)


def test_canvas_op_defaults_match_ir_canvas_defaults():
    dsl = RecipeDSL(
        mode="grid",
        construction=[CanvasOp(id="canvas", x_range=[-1, 9], y_range=[-1, 9], axes=True)],
        annotations=DSLAnnotations(auto_draw_all=False, auto_label_points=False),
    )
    c = lower_to_ir(dsl).canvas
    assert c.tick_step == 1.0 and c.grid_step == 1.0
    assert c.x_tick_step is None and c.aspect is None
    assert not (c.show_ticks or c.show_tick_labels or c.show_axis_labels)


def test_canvas_op_bad_aspect_is_a_lowering_error():
    dsl = RecipeDSL(
        mode="grid",
        construction=[CanvasOp(id="canvas", x_range=[0, 1], y_range=[0, 100], aspect=1.0)],
        annotations=DSLAnnotations(auto_draw_all=False, auto_label_points=False),
    )
    with pytest.raises(LoweringError, match="canvas 'canvas'"):
        lower_to_ir(dsl)


# ---------------------------------------------------------------------------
# Expression-typed numeric fields are evaluated at lowering time
# ---------------------------------------------------------------------------

def _fixed(ir, pid):
    return next(d for d in ir.define if getattr(d, "id", None) == pid)


def test_point_along_distance_accepts_a_length_expression():
    dsl = _dsl([
        PointOp(id="A", coords=[0.0, 0.0]),
        PointOp(id="B", coords=[3.0, 4.0]),
        SegmentOp(id="s1", endpoints=["A", "B"]),
        PointAlongOp(id="P", on="s1", **{"from": "A"}, toward="B", distance="length(A, B) / 5"),
    ])
    p = _fixed(lower_to_ir(dsl), "P")
    assert (p.x, p.y) == pytest.approx((0.6, 0.8))


def test_extend_segment_by_accepts_a_length_expression():
    dsl = _dsl([
        PointOp(id="A", coords=[0.0, 0.0]),
        PointOp(id="B", coords=[2.0, 0.0]),
        ExtendSegmentOp(id="E", segment=["A", "B"], beyond="B", by="length(A, B) * 2"),
    ])
    p = _fixed(lower_to_ir(dsl), "E")
    assert (p.x, p.y) == pytest.approx((6.0, 0.0))


def test_rotation_angle_accepts_an_expression():
    dsl = _dsl([
        PointOp(id="O", coords=[0.0, 0.0]),
        PointOp(id="A", coords=[1.0, 0.0]),
        RotationOp(id="R", point="A", center="O", angle="90/2 + 45"),
    ])
    r = _fixed(lower_to_ir(dsl), "R")
    assert r.angle == pytest.approx(math.pi / 2)


def test_bad_distance_expression_is_a_lowering_error():
    dsl = _dsl([
        PointOp(id="A", coords=[0.0, 0.0]),
        PointOp(id="B", coords=[1.0, 0.0]),
        SegmentOp(id="s1", endpoints=["A", "B"]),
        PointAlongOp(id="P", on="s1", **{"from": "A"}, toward="B", distance="length(A, Z)"),
    ])
    with pytest.raises(LoweringError, match="distance"):
        lower_to_ir(dsl)


# ---------------------------------------------------------------------------
# point_external: radius resolution and the inside-the-circle warning
# ---------------------------------------------------------------------------

def _external(circle, ratio=2.0):
    return _dsl([
        PointOp(id="O", coords=[0.0, 0.0]),
        PointOp(id="B", coords=[3.0, 4.0]),
        circle,
        PointExternalOp(id="Q", relative_to="c1", direction=0.0, distance_ratio=ratio),
    ])


def test_point_external_with_an_expression_radius():
    ir = lower_to_ir(_external(CircleOp(id="c1", center="O", radius="length(O, B) / 5")))
    q = _fixed(ir, "Q")
    assert (q.x, q.y) == pytest.approx((2.0, 0.0))


def test_point_external_with_a_center_and_through_circle():
    ir = lower_to_ir(_external(CircleOp(id="c1", center="O", through="B")))
    q = _fixed(ir, "Q")
    assert (q.x, q.y) == pytest.approx((10.0, 0.0))


def test_point_external_with_an_unresolvable_radius_names_the_circle():
    dsl = _external(CircleOp(id="c1", center="O", radius="length(O, Z)"))
    with pytest.raises(LoweringError, match="c1"):
        lower_to_ir(dsl)


@pytest.mark.parametrize("ratio", [0.5, 0.99])
def test_point_external_inside_the_circle_warns(ratio):
    with pytest.warns(UserWarning, match="inside the circle"):
        lower_to_ir(_external(CircleOp(id="c1", center="O", radius=2.0), ratio))


@pytest.mark.parametrize("ratio", [1.0, 2.5])
def test_point_external_on_or_outside_the_circle_does_not_warn(ratio, recwarn):
    lower_to_ir(_external(CircleOp(id="c1", center="O", radius=2.0), ratio))
    assert not [w for w in recwarn if "inside the circle" in str(w.message)]


# ---------------------------------------------------------------------------
# triangle/rectangle/polygon ops over already-defined vertices
# ---------------------------------------------------------------------------

def _placed_abc():
    return [
        PointOp(id="A", coords=[0, 0]),
        PointOp(id="B", coords=[4, 0]),
        PointOp(id="C", coords=[0, 3]),
    ]


def _fixed(ir, pid):
    stmts = [d for d in ir.define if d.id == pid]
    assert len(stmts) == 1, f"{pid} defined {len(stmts)} times"
    return stmts[0]


def test_triangle_empty_spec_on_placed_points_keeps_coordinates():
    ir = lower_to_ir(_dsl(_placed_abc() + [
        TriangleOp(id="T", vertices=["A", "B", "C"]),
        AltitudeOp(id="alt_A", from_vertex="A", triangle="T", foot="H"),
    ]))
    assert (_fixed(ir, "A").x, _fixed(ir, "A").y) == (0, 0)
    assert (_fixed(ir, "B").x, _fixed(ir, "B").y) == (4, 0)
    assert (_fixed(ir, "C").x, _fixed(ir, "C").y) == (0, 3)
    assert _kinds(ir).count("point_fixed") == 3
    assert "T" in _ids(ir) and "alt_A" in _ids(ir)


def test_triangle_consistent_spec_on_placed_points_keeps_coordinates_and_check():
    ir = lower_to_ir(_dsl(_placed_abc() + [
        TriangleOp(id="T", vertices=["A", "B", "C"],
                   spec={"right_angle_at": "A", "side_AB": 4, "side_CA": 3}),
    ]))
    assert (_fixed(ir, "B").x, _fixed(ir, "B").y) == (4, 0)
    assert (_fixed(ir, "C").x, _fixed(ir, "C").y) == (0, 3)
    assert any(c.kind == "right_angle" for c in ir.checks)


def test_triangle_contradictory_spec_on_placed_points_raises():
    with pytest.raises(LoweringError, match="side_AB"):
        lower_to_ir(_dsl(_placed_abc() + [
            TriangleOp(id="T", vertices=["A", "B", "C"],
                       spec={"side_AB": 7, "side_BC": 5, "side_CA": 3}),
        ]))


def test_triangle_on_derived_midpoint_keeps_the_relation():
    ir = lower_to_ir(_dsl([
        PointOp(id="A", coords=[0, 0]),
        PointOp(id="B", coords=[6, 0]),
        PointOp(id="C", coords=[1, 5]),
        MidpointOp(id="M", of=["A", "B"]),
        TriangleOp(id="T", vertices=["A", "M", "C"]),
    ]))
    assert _fixed(ir, "M").kind == "point_midpoint"


@pytest.mark.parametrize("placed", [["A"], ["A", "B"]])
def test_triangle_partially_placed_vertices_raise(placed):
    pts = [PointOp(id=p, coords=[i, 0]) for i, p in enumerate(placed)]
    with pytest.raises(LoweringError, match="already defined"):
        lower_to_ir(_dsl(pts + [
            TriangleOp(id="T", vertices=["A", "B", "C"], spec={"side_AB": 3, "side_BC": 4, "side_CA": 5}),
        ]))


def test_triangle_no_points_and_empty_spec_raises():
    with pytest.raises(LoweringError, match="give a spec"):
        lower_to_ir(_dsl([TriangleOp(id="T", vertices=["A", "B", "C"])]))


def test_triangle_vertex_as_circle_center_is_defined_once():
    ir = lower_to_ir(_dsl([
        TriangleOp(id="T", vertices=["A", "B", "C"], spec={"side_AB": 3, "side_BC": 4, "side_CA": 5}),
        CircleOp(id="c", center="A", radius=1),
    ]))
    assert _ids(ir).count("A") == 1


def test_output_point_named_by_an_op_replaces_the_guessed_origin():
    """`mid: O` on a perpendicular bisector defines O; a circle centred on O must not also get a
    guessed-origin O (two definitions) and must not be rejected as a duplicate."""
    ir = lower_to_ir(_dsl([
        PointOp(id="A", coords=[3, 0]), PointOp(id="B", coords=[-3, 0]),
        PerpendicularBisectorOp(id="pb", of=["A", "B"], mid="O"),
        CircleOp(id="circ", center="O", through="A"),
    ]))
    assert _ids(ir).count("O") == 1
    for r in ir.render:   # and it is drawn and labelled once, not once per definition
        if getattr(r, "kind", "") == "draw_points":
            assert list(r.points).count("O") == 1
    assert [getattr(r, "p", None) for r in ir.render if getattr(r, "kind", "") == "label_point"].count("O") <= 1


def test_the_same_definition_twice_is_accepted_and_a_different_one_is_not():
    two = [PointOp(id="A", coords=[0, 0]), PointOp(id="B", coords=[4, 0])]
    lower_to_ir(_dsl([*two, MidpointOp(id="M", of=["A", "B"]),
                      PerpendicularBisectorOp(id="pb", of=["A", "B"], mid="M")]))
    with pytest.raises(LoweringError, match="defined twice"):
        lower_to_ir(_dsl([*two, PointOp(id="P", coords=[1, 1]), PointOp(id="P", coords=[2, 2])]))


def test_rectangle_empty_spec_on_placed_points_keeps_coordinates():
    ir = lower_to_ir(_dsl([
        PointOp(id="P", coords=[0, 0]), PointOp(id="Q", coords=[3, 0]),
        PointOp(id="R", coords=[3, 2]), PointOp(id="S", coords=[0, 2]),
        RectangleOp(id="rect", vertices=["P", "Q", "R", "S"]),
    ]))
    assert (_fixed(ir, "R").x, _fixed(ir, "R").y) == (3, 2)
    assert _kinds(ir).count("point_fixed") == 4


def test_rectangle_contradictory_spec_on_placed_points_raises():
    with pytest.raises(LoweringError, match="side_PQ"):
        lower_to_ir(_dsl([
            PointOp(id="P", coords=[0, 0]), PointOp(id="Q", coords=[3, 0]),
            PointOp(id="R", coords=[3, 2]), PointOp(id="S", coords=[0, 2]),
            RectangleOp(id="rect", vertices=["P", "Q", "R", "S"],
                        spec={"side_PQ": 5, "side_QR": 2}),
        ]))


# --- explicit mark counts (ticks / chevrons) ----------------------------------------------

def _marked(mark: dict):
    from geometry_diagrams.ir.ir import MarkSegments
    dsl = RecipeDSL.model_validate({
        "construction": [
            {"op": "point", "id": "A", "coords": [0, 0]}, {"op": "point", "id": "B", "coords": [4, 0]},
            {"op": "point", "id": "C", "coords": [0, 3]}, {"op": "point", "id": "D", "coords": [4, 3]},
        ],
        "annotations": {"auto_draw_all": False, "auto_label_points": False, "marks": [mark]},
    })
    return [op for op in lower_to_ir(dsl).render if isinstance(op, MarkSegments)]


def _svg_mark_strokes(mark: dict) -> int:
    import asyncio
    import re
    from geometry_diagrams.ir.renderer import SVGRenderer
    from geometry_diagrams.strategies.ir_pipeline import run_ir_pipeline
    dsl = RecipeDSL.model_validate({
        "construction": [
            {"op": "point", "id": "A", "coords": [0, 0]}, {"op": "point", "id": "B", "coords": [4, 0]},
            {"op": "point", "id": "C", "coords": [0, 3]}, {"op": "point", "id": "D", "coords": [4, 3]},
        ],
        "annotations": {"auto_draw_all": True, "auto_label_points": False, "marks": [mark]},
    })
    svg = asyncio.run(run_ir_pipeline(lower_to_ir(dsl), SVGRenderer(embed_fonts=False))).svg
    return len(re.findall(r'data-role="mark-segment"', svg))


def test_mark_parallel_chevrons_names_the_group_the_renderers_read_as_a_count():
    (op,) = _marked({"kind": "mark_parallel", "segments": [["A", "B"], ["C", "D"]], "chevrons": 2})
    assert op.group == "parallel2"


def test_mark_parallel_group_alone_is_still_only_an_identity():
    (op,) = _marked({"kind": "mark_parallel", "segments": [["A", "B"], ["C", "D"]], "group": 2})
    assert op.group == "parallel_2"


@pytest.mark.parametrize("mark, strokes", [
    ({"kind": "mark_parallel", "segments": [["A", "B"], ["C", "D"]], "group": 2}, 4),        # no count: one chevron
    ({"kind": "mark_parallel", "segments": [["A", "B"], ["C", "D"]], "chevrons": 2}, 8),     # 2 x 2 strokes x 2 segments
    ({"kind": "mark_parallel", "segments": [["A", "B"], ["C", "D"]], "chevrons": 5}, 20),    # no cap
    ({"kind": "mark_equal_lengths", "segments": [["A", "B"], ["C", "D"]], "ticks": 4}, 8),   # one stroke per tick
    ({"kind": "mark_proportional", "segments": [["A", "B"], ["C", "D"]], "ticks": 3}, 6),
])
def test_the_svg_draws_the_requested_recipe_mark_counts(mark, strokes):
    assert _svg_mark_strokes(mark) == strokes


def test_ticks_reach_the_mark_op_for_equal_and_proportional_marks():
    (eq,) = _marked({"kind": "mark_equal_lengths", "segments": [["A", "B"], ["C", "D"]], "ticks": 2})
    (pr,) = _marked({"kind": "mark_proportional", "segments": [["A", "B"], ["C", "D"]], "ticks": 3})
    assert (eq.ticks, pr.ticks) == (2, 3)
    (plain,) = _marked({"kind": "mark_equal_lengths", "segments": [["A", "B"], ["C", "D"]], "group": 1})
    assert plain.ticks is None


@pytest.mark.parametrize("mark", [
    {"kind": "mark_parallel", "segments": [["A", "B"], ["C", "D"]], "chevrons": 0},
    {"kind": "mark_parallel", "segments": [["A", "B"], ["C", "D"]], "chevrons": True},
    {"kind": "mark_equal_lengths", "segments": [["A", "B"], ["C", "D"]], "ticks": 0},
    {"kind": "mark_proportional", "segments": [["A", "B"], ["C", "D"]], "ticks": -1},
])
def test_recipe_mark_counts_must_be_positive_integers(mark):
    from pydantic import ValidationError
    with pytest.raises(ValidationError):
        _marked(mark)
