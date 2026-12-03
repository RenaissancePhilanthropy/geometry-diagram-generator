# tests/test_recipe_dsl.py
from itertools import permutations
import pytest
from pydantic import ValidationError
from geometry_diagrams.recipe.dsl import (
    RecipeDSL, DSLAnnotations,
    MarkAngle, MarkRightAngle, MarkEqualLengths, MarkParallel, LabelSegment,
    # Foundation ops
    TriangleOp, CircleOp, PolygonOp, PointOp, PointExternalOp, CanvasOp,
    RegularPolygonOp,
    # Derived ops
    MidpointOp, IntersectionOp, PerpendicularOp, ParallelOp,
    LineThroughOp, SegmentOp, RayOp, ReflectionOp, RotationOp,
    PointOnSegmentOp, TangentLineOp, PointAlongOp, ExtendSegmentOp,
    PointFootOp, CircleThrough3Op,
    # Composite ops
    AltitudeOp, CircumcircleOp, IncircleOp, PerpendicularBisectorOp,
    AngleBisectorOp, CentroidOp, PolygonExteriorOp, MedianOp,
)


# ---- Foundation ops ----

def test_triangle_op_angles():
    op = TriangleOp(id="T", vertices=["A","B","C"], spec={"angle_A": 60, "angle_B": 70, "side_AB": 3})
    assert op.op == "triangle"
    assert op.spec["angle_A"] == 60

def test_triangle_op_sides():
    op = TriangleOp(id="T", vertices=["A","B","C"], spec={"side_AB": 3, "side_BC": 4, "side_CA": 5})
    assert op.spec["side_AB"] == 3

def test_triangle_op_right_angle():
    op = TriangleOp(id="T", vertices=["A","B","C"], spec={"right_angle_at": "B", "side_AB": 3, "side_BC": 4})
    assert op.spec["right_angle_at"] == "B"


# --- TriangleOp.spec validation (real-vertex-letter keys, checked against
# this op's own `vertices` — see 6ed70ab and the design that replaced the
# old positional A/B/C-slot scheme entirely: a single static Pydantic/tool
# schema can't enumerate field names that vary per-instance with `vertices`,
# and pretending they're always A/B/C positionally was the source of both a
# data-corruption bug (a74ea43) and an unresolvable ambiguity (6ed70ab) ---

def test_triangle_spec_sss():
    op = TriangleOp(id="T", vertices=["A","B","C"],
                    spec={"side_AB": 3, "side_BC": 4, "side_CA": 5})
    assert isinstance(op.spec, dict)
    assert op.spec["side_AB"] == 3.0

def test_triangle_spec_sas():
    op = TriangleOp(id="T", vertices=["A","B","C"],
                    spec={"side_AB": 4, "angle_B": 60, "side_BC": 3})
    assert op.spec["angle_B"] == 60.0

def test_triangle_spec_right_at():
    op = TriangleOp(id="T", vertices=["A","B","C"],
                    spec={"right_angle_at": "B", "side_AB": 3, "side_BC": 4})
    assert op.spec["right_angle_at"] == "B"

def test_triangle_spec_underdetermined_raises():
    """2 constraints (no right_angle_at) should fail."""
    with pytest.raises(ValidationError):
        TriangleOp(id="T", vertices=["A","B","C"],
                   spec={"side_AB": 3, "side_BC": 4})

def test_triangle_spec_aaa_defaults_a_side():
    """Three angles, no side — AAA has no scale to honor, so side_AB defaults to 4."""
    op = TriangleOp(id="T", vertices=["A","B","C"],
                     spec={"angle_A": 60, "angle_B": 60, "angle_C": 60})
    assert op.spec["side_AB"] == 4.0

def test_triangle_spec_two_angles_no_side_defaults_a_side():
    """Two angles, no side — same shortcut as three angles."""
    op = TriangleOp(id="T", vertices=["A","B","C"],
                     spec={"angle_A": 70, "angle_B": 60})
    assert op.spec["side_AB"] == 4.0

def test_triangle_spec_right_at_alone_defaults_a_3_4_5_triangle():
    """right_angle_at alone (nothing else) defaults to a classic 3-4-5 right triangle."""
    op = TriangleOp(id="T", vertices=["A","B","C"],
                     spec={"right_angle_at": "B"})
    assert op.spec["side_AB"] == 3.0
    assert op.spec["side_BC"] == 4.0

def test_triangle_spec_right_at_with_one_constraint_still_needs_another():
    """right_angle_at + exactly one other constraint is still underdetermined."""
    with pytest.raises(ValidationError):
        TriangleOp(id="T", vertices=["A","B","C"],
                   spec={"right_angle_at": "B", "side_AB": 5})

def test_triangle_spec_unknown_key_raises():
    with pytest.raises(ValidationError):
        TriangleOp(id="T", vertices=["A","B","C"],
                   spec={"side_AB": 3, "side_BC": 4, "side_CA": 5, "oops": 1})

def test_triangle_spec_accepts_reversed_side_key():
    """A side has no direction — side_AC is accepted as naming the same
    segment as side_CA."""
    op = TriangleOp(id="T", vertices=["A", "B", "C"],
                     spec={"side_AB": 3, "side_BC": 4, "side_AC": 5})
    assert op.spec["side_CA"] == 5.0
    assert "side_AC" not in op.spec

def test_triangle_spec_both_orderings_of_same_edge_raises():
    """Giving both side_CA and side_AC for the same edge is a conflict
    (which value did the model mean?), not silently resolved by picking one."""
    with pytest.raises(ValidationError):
        TriangleOp(id="T", vertices=["A", "B", "C"],
                   spec={"side_AB": 3, "side_BC": 4, "side_CA": 5, "side_AC": 99})

def test_triangle_spec_right_angle_at_unknown_vertex_raises():
    with pytest.raises(ValidationError):
        TriangleOp(id="T", vertices=["A","B","C"],
                   spec={"right_angle_at": "D", "side_AB": 3, "side_BC": 4})

def test_triangle_spec_accepts_non_abc_vertex_letters():
    """A triangle whose vertices aren't literally A/B/C (e.g. D/E/F) is keyed
    directly by its own real vertex letters — side_DE/side_EF/side_FD, no
    translation to any fixed slot."""
    op = TriangleOp(id="T2", vertices=["D", "E", "F"],
                     spec={"side_DE": 3, "side_EF": 4, "side_FD": 5})
    assert op.spec["side_DE"] == 3.0
    assert op.spec["side_EF"] == 4.0
    assert op.spec["side_FD"] == 5.0

def test_triangle_spec_accepts_reversed_non_abc_vertex_letters():
    """Reversed pairs (side_ED instead of side_DE) are also accepted."""
    op = TriangleOp(id="T2", vertices=["D", "E", "F"],
                     spec={"side_ED": 3, "side_FE": 4, "side_DF": 5})
    assert op.spec["side_DE"] == 3.0
    assert op.spec["side_EF"] == 4.0
    assert op.spec["side_FD"] == 5.0

def test_triangle_spec_accepts_non_abc_vertex_letter_angles():
    op = TriangleOp(id="T2", vertices=["D", "E", "F"],
                     spec={"angle_D": 60, "angle_E": 70, "side_DE": 3})
    assert op.spec["angle_D"] == 60.0
    assert op.spec["angle_E"] == 70.0

def test_triangle_spec_accepts_non_abc_vertex_letter_right_angle_at():
    op = TriangleOp(id="T2", vertices=["D", "E", "F"],
                     spec={"right_angle_at": "D", "side_DE": 3, "side_EF": 4})
    assert op.spec["right_angle_at"] == "D"

def test_triangle_spec_unknown_side_pair_raises():
    """side_DG isn't an edge of this triangle (G isn't one of its vertices)."""
    with pytest.raises(ValidationError):
        TriangleOp(id="T2", vertices=["D", "E", "F"],
                   spec={"side_DG": 3, "side_EF": 4, "angle_D": 50})


# ---- Full vertex-permutation matrix ----
#
# The old positional A/B/C-slot scheme made a real-vertex-letter alias
# indistinguishable from a positional key whenever a triangle's vertices
# happened to be a permutation of "A"/"B"/"C" — this caused both silent data
# corruption (a74ea43) and, after that was guarded against, a genuinely
# unresolvable ambiguity in 12 of 36 (vertex-permutation x side-spelling)
# combinations (6ed70ab). Real-vertex-letter keys checked against this op's
# own `vertices` (rather than fixed slots) remove the ambiguity entirely —
# every side is named by an actual vertex pair, so there's no second reading.
# These tests confirm 0/36 combinations are mismatched, superseding the old
# 12-case xfail block (which documented the ambiguity as unresolved; it's now
# resolved by construction).

ALL_ABC_VERTEX_PERMUTATIONS = list(permutations(["A", "B", "C"]))


@pytest.mark.parametrize("vertices", ALL_ABC_VERTEX_PERMUTATIONS)
def test_triangle_spec_side_keys_resolve_correctly_for_every_abc_permutation(vertices):
    """For every permutation of A/B/C as vertices, and for both the forward
    and reversed spelling of each real edge, the value lands on that exact
    edge — never on a different edge that happens to share a canonical-
    looking spelling."""
    v0, v1, v2 = vertices
    edge_pairs = [(v0, v1), (v1, v2), (v2, v0)]
    for a, b in edge_pairs:
        for spelling in (f"side_{a}{b}", f"side_{b}{a}"):
            other_pairs = [(x, y) for x, y in edge_pairs if frozenset((x, y)) != frozenset((a, b))]
            spec = {spelling: 99.0}
            for i, (x, y) in enumerate(other_pairs):
                spec[f"side_{x}{y}"] = float(i + 1)
            op = TriangleOp(id="T", vertices=list(vertices), spec=spec)
            got = op.spec.get(f"side_{a}{b}", op.spec.get(f"side_{b}{a}"))
            assert got == 99.0, f"vertices={vertices} spelling={spelling}: got {op.spec}"


@pytest.mark.parametrize("vertices", ALL_ABC_VERTEX_PERMUTATIONS)
def test_triangle_spec_angle_keys_resolve_correctly_for_every_abc_permutation(vertices):
    op = TriangleOp(id="T", vertices=list(vertices),
                     spec={"angle_A": 50, "angle_B": 60, "angle_C": 70})
    assert op.spec["angle_A"] == 50.0
    assert op.spec["angle_B"] == 60.0
    assert op.spec["angle_C"] == 70.0


@pytest.mark.parametrize(
    "vertices,real_vertex",
    [(v, rv) for v in ALL_ABC_VERTEX_PERMUTATIONS for rv in v],
)
def test_triangle_spec_right_angle_at_resolves_for_every_abc_permutation(vertices, real_vertex):
    """right_angle_at is stored verbatim as the real vertex name — no
    positional translation, so no round-trip to get wrong."""
    op = TriangleOp(id="T", vertices=list(vertices),
                     spec={"right_angle_at": real_vertex, "side_AB": 3, "side_BC": 4})
    assert op.spec["right_angle_at"] == real_vertex


def test_circle_op_radius():
    op = CircleOp(id="c", center="O", radius=5)
    assert op.op == "circle"
    assert op.radius == 5

def test_circle_op_through():
    op = CircleOp(id="c", center="O", through="A")
    assert op.through == "A"

def test_circle_op_requires_radius_or_through():
    with pytest.raises(ValidationError):
        CircleOp(id="c", center="O")  # neither radius nor through

def test_polygon_op():
    op = PolygonOp(id="P", vertices=["A","B","C","D"])
    assert op.op == "polygon"

def test_point_op():
    op = PointOp(id="X", coords=[1.5, 2.0])
    assert op.op == "point"
    assert op.coords[0] == 1.5

def test_point_external_op():
    op = PointExternalOp(id="E", relative_to="c", direction="right", distance_ratio=1.5)
    assert op.op == "point_external"

def test_point_external_direction_cardinal():
    op = PointExternalOp(id="E", relative_to="c", direction="right", distance_ratio=1.5)
    assert op.direction == "right"

def test_point_external_direction_float():
    op = PointExternalOp(id="E", relative_to="c", direction=45.0, distance_ratio=1.5)
    assert op.direction == 45.0

def test_point_external_direction_string_coerced_to_float():
    """Pydantic v2 coerces '45' → 45.0 for Union[Literal[...], float]."""
    op = PointExternalOp(id="E", relative_to="c", direction="45", distance_ratio=1.5)
    assert op.direction == 45.0

def test_point_external_direction_invalid_string_raises():
    with pytest.raises(ValidationError):
        PointExternalOp(id="E", relative_to="c", direction="diagonal", distance_ratio=1.5)

def test_canvas_op():
    op = CanvasOp(id="_canvas", x_range=[-2, 8], y_range=[-2, 8])
    assert op.op == "canvas"


# ---- Derived ops ----

def test_midpoint_op():
    op = MidpointOp(id="M", of=["A", "B"])
    assert op.op == "midpoint"

def test_intersection_op():
    op = IntersectionOp(id="P", of=["line1", "circ1"], selector={"kind": "upper_of_line", "a": "A", "b": "B"})
    assert op.op == "intersection"

def test_perpendicular_op_line_id():
    op = PerpendicularOp(id="perp", to_line="L", through="P")
    assert op.op == "perpendicular"
    assert op.to_line == "L"

def test_perpendicular_op_point_pair():
    op = PerpendicularOp(id="perp", to_line=["A", "B"], through="P")
    assert op.to_line == ["A", "B"]

def test_segment_op():
    op = SegmentOp(id="s", endpoints=["A", "B"])
    assert op.op == "segment"

def test_rotation_op_degrees():
    op = RotationOp(id="R", point="A", center="O", angle=90)
    assert op.op == "rotation"
    assert op.angle == 90


# ---- Composite ops ----

def test_altitude_op_to_side():
    op = AltitudeOp(id="alt_A", from_vertex="A", to_side=["B","C"], foot="H")
    assert op.op == "altitude"
    assert op.foot == "H"

def test_altitude_op_triangle():
    op = AltitudeOp(id="alt_A", from_vertex="A", triangle="T", foot="H")
    assert op.triangle == "T"
    assert op.to_side is None

def test_altitude_op_requires_one_of():
    with pytest.raises(ValidationError):
        AltitudeOp(id="alt_A", from_vertex="A", foot="H")  # neither triangle nor to_side

def test_altitude_op_rejects_both():
    with pytest.raises(ValidationError):
        AltitudeOp(id="alt_A", from_vertex="A", triangle="T", to_side=["B","C"], foot="H")

def test_circumcircle_op():
    op = CircumcircleOp(id="cc", of="T", center="O")
    assert op.op == "circumcircle"

def test_incircle_op():
    op = IncircleOp(id="ic", of="T", center="I")
    assert op.op == "incircle"


# --- CircumcircleOp / IncircleOp ---

def test_circumcircle_of_triangle():
    """Existing form still works."""
    op = CircumcircleOp(id="cc", of="T", center="O")
    assert op.of == "T"
    assert op.points is None

def test_circumcircle_of_points():
    op = CircumcircleOp(id="cc", points=["A", "B", "C"], center="O")
    assert op.points == ["A", "B", "C"]
    assert op.of is None

def test_circumcircle_neither_raises():
    with pytest.raises(ValidationError):
        CircumcircleOp(id="cc", center="O")  # neither of nor points

def test_circumcircle_both_raises():
    with pytest.raises(ValidationError):
        CircumcircleOp(id="cc", of="T", points=["A", "B", "C"], center="O")

def test_circumcircle_wrong_point_count_raises():
    with pytest.raises(ValidationError):
        CircumcircleOp(id="cc", points=["A", "B"], center="O")  # needs exactly 3

def test_incircle_of_triangle():
    op = IncircleOp(id="ic", of="T", center="I")
    assert op.of == "T"

def test_incircle_of_points():
    op = IncircleOp(id="ic", points=["A", "B", "C"], center="I")
    assert op.points == ["A", "B", "C"]

def test_incircle_neither_raises():
    with pytest.raises(ValidationError):
        IncircleOp(id="ic", center="I")

def test_perpendicular_bisector_op():
    op = PerpendicularBisectorOp(id="pb", of=["A","B"], mid="M")
    assert op.op == "perpendicular_bisector"

def test_angle_bisector_op():
    op = AngleBisectorOp(id="ab", vertex="B", ray1_toward="A", ray2_toward="C")
    assert op.op == "angle_bisector"

def test_centroid_op():
    op = CentroidOp(id="G", of="T")
    assert op.op == "centroid"

def test_polygon_exterior_op():
    op = PolygonExteriorOp(id="sq", base=["A","B"], ref_point="C", n=4,
                           vertices=["sq_v2","sq_v3"])
    assert op.op == "polygon_exterior"

def test_median_op_to_side():
    op = MedianOp(id="med", from_vertex="A", to_side=["B","C"], mid="M_BC")
    assert op.op == "median"

def test_median_op_triangle():
    op = MedianOp(id="med", from_vertex="A", triangle="T", mid="M_BC")
    assert op.triangle == "T"

def test_median_op_requires_one_of():
    with pytest.raises(ValidationError):
        MedianOp(id="med", from_vertex="A", mid="M_BC")  # neither triangle nor to_side

def test_median_op_rejects_both():
    with pytest.raises(ValidationError):
        MedianOp(id="med", from_vertex="A", triangle="T", to_side=["B","C"], mid="M_BC")

def test_regular_polygon_op():
    op = RegularPolygonOp(id="hex", center="O", radius=3, start_angle=0,
                          vertices=["H0","H1","H2","H3","H4","H5"])
    assert op.op == "regular_polygon"
    assert len(op.vertices) == 6

def test_regular_polygon_star_valid():
    op = RegularPolygonOp(id="star", center="O", radius=3, start_angle=90,
                          vertices=["A","B","C","D","E"], star=True)
    assert op.star is True

def test_regular_polygon_star_rejects_even_n():
    with pytest.raises(ValidationError):
        RegularPolygonOp(id="star", center="O", radius=3,
                         vertices=["A","B","C","D","E","F"], star=True)

def test_regular_polygon_star_rejects_small_n():
    with pytest.raises(ValidationError):
        RegularPolygonOp(id="star", center="O", radius=3,
                         vertices=["A","B","C"], star=True)

def test_point_along_op():
    op = PointAlongOp(**{"op": "point_along", "id": "D", "from": "A", "on": "line1",
                         "distance": 2, "toward": "B"})
    assert op.op == "point_along"
    assert op.from_ == "A"
    assert op.toward == "B"

def test_extend_segment_op():
    op = ExtendSegmentOp(id="E", segment=["A","B"], beyond="B", by=1.5)
    assert op.op == "extend_segment"
    assert op.beyond == "B"


# ---- Annotations ----

def test_annotations_defaults():
    ann = DSLAnnotations()
    assert ann.auto_draw_all is True
    assert ann.auto_label_points is True
    assert ann.auto_mark_right_angles is False

def test_annotations_explicit_marks():
    ann = DSLAnnotations(
        marks=[{"kind": "mark_right_angle", "a": "H", "vertex": "A", "b": "B"}]
    )
    assert len(ann.marks) == 1
    assert isinstance(ann.marks[0], MarkRightAngle)

def test_annotations_equal_lengths():
    ann = DSLAnnotations(
        marks=[{"kind": "mark_equal_lengths", "segments": [["A","B"],["C","D"]]}]
    )
    assert isinstance(ann.marks[0], MarkEqualLengths)

def test_annotations_invalid_mark_rejected():
    with pytest.raises(ValidationError):
        DSLAnnotations(marks=[{"kind": "not_a_real_mark", "x": 1}])

def test_tangent_line_op_from_point():
    op = TangentLineOp(id="t", circle="c", from_point="P")
    assert op.from_point == "P"
    assert op.at is None

def test_tangent_line_op_at():
    op = TangentLineOp(id="t", circle="c", at="Q")
    assert op.at == "Q"

def test_tangent_line_op_requires_exactly_one():
    with pytest.raises(ValidationError):
        TangentLineOp(id="t", circle="c")  # neither
    with pytest.raises(ValidationError):
        TangentLineOp(id="t", circle="c", at="Q", from_point="P")  # both

def test_point_foot_op():
    op = PointFootOp(id="F", source="P", onto="L")
    assert op.op == "point_foot"
    assert op.source == "P"
    assert op.onto == "L"

def test_circle_through_3_op():
    op = CircleThrough3Op(id="cc", through=["A","B","C"], center="O")
    assert op.op == "circle_through_3"
    assert len(op.through) == 3


# ---- RecipeDSL top-level ----

def test_recipe_dsl_minimal():
    dsl = RecipeDSL(
        mode="abstract",
        construction=[
            {"op": "triangle", "id": "T", "vertices": ["A","B","C"],
             "spec": {"angle_A": 60, "angle_B": 70, "side_AB": 3}},
        ]
    )
    assert dsl.mode == "abstract"
    assert len(dsl.construction) == 1

def test_recipe_dsl_reserved_id_rejected():
    """IDs starting with __ are reserved for lowering intermediates."""
    with pytest.raises(ValidationError):
        RecipeDSL(
            mode="abstract",
            construction=[{"op": "point", "id": "__bad", "coords": [0, 0]}]
        )

def test_dsl_op_visible_default():
    op = PointOp(id="X", coords=[1, 2])
    assert op.visible is True

def test_dsl_op_visible_false():
    op = LineThroughOp(id="aux", points=["A","B"], visible=False)
    assert op.visible is False

def test_recipe_dsl_mode_enum():
    with pytest.raises(ValidationError):
        RecipeDSL(mode="invalid", construction=[])

def test_dsl_op_base_rejects_reserved_id():
    """DSLOpBase field_validator rejects __ prefix even when constructing ops directly."""
    with pytest.raises(ValidationError):
        PointOp(id="__hidden", coords=[0, 0])

def test_ray_op():
    op = RayOp(**{"op": "ray", "id": "r", "from": "A", "through": "B"})
    assert op.op == "ray"
    assert op.from_ == "A"
    assert op.through == "B"

def test_parallel_op():
    op = ParallelOp(id="par", to_line="L", through="P")
    assert op.op == "parallel"

def test_reflection_op():
    op = ReflectionOp(id="R", point="A", over="L")
    assert op.op == "reflection"

def test_point_on_segment_op():
    op = PointOnSegmentOp(id="D", segment=["A","B"], ratio=0.5)
    assert op.op == "point_on_segment"
    assert op.ratio == 0.5


def test_arc_op_reflex_parses():
    from geometry_diagrams.recipe.dsl import ArcOp
    dsl = RecipeDSL(
        mode="grid",
        construction=[
            {"op": "arc", "id": "a", "center": "O", "start": "A", "end": "B", "reflex": True}
        ],
    )
    arc_op = dsl.construction[0]
    assert isinstance(arc_op, ArcOp)
    assert arc_op.reflex is True


def test_arc_op_reflex_default_false():
    from geometry_diagrams.recipe.dsl import ArcOp
    op = ArcOp(id="a", center="O", start="A", end="B")
    assert op.reflex is False


# ---- PolygonFromSidesOp ----

def test_polygon_from_sides_op_parses():
    from geometry_diagrams.recipe.dsl import PolygonFromSidesOp
    op = PolygonFromSidesOp(id="pent", vertices=["A","B","C","D","E"],
                            side_lengths=[5, 7, 8, 6, 4])
    assert op.op == "polygon_from_sides"
    assert op.vertices == ["A","B","C","D","E"]
    assert op.side_lengths == [5, 7, 8, 6, 4]
    assert op.center is None


def test_polygon_from_sides_op_mismatched_lengths():
    from geometry_diagrams.recipe.dsl import PolygonFromSidesOp
    with pytest.raises(ValidationError):
        PolygonFromSidesOp(id="quad", vertices=["A","B","C","D"],
                           side_lengths=[3, 4, 5])


def test_polygon_from_sides_op_too_few_vertices():
    from geometry_diagrams.recipe.dsl import PolygonFromSidesOp
    with pytest.raises(ValidationError):
        PolygonFromSidesOp(id="seg", vertices=["A","B"],
                           side_lengths=[3, 4])


# ---- Selector → PickRule ----

def test_intersection_selector_accepts_pick_rule_dict():
    """Dict coerced to PickRule at parse time."""
    op = IntersectionOp(
        id="P", of=["L1", "C1"],
        selector={"kind": "upper_of_line", "a": "A", "b": "B"},
    )
    from geometry_diagrams.ir.ir import PickUpperOfLine
    assert isinstance(op.selector, PickUpperOfLine)

def test_intersection_selector_accepts_none():
    op = IntersectionOp(id="P", of=["L1", "C1"])
    assert op.selector is None

def test_intersection_selector_rejects_invalid_kind():
    """Invalid kind raises ValidationError at parse time, not lowering time."""
    with pytest.raises(ValidationError):
        IntersectionOp(
            id="P", of=["L1", "C1"],
            selector={"kind": "not_a_real_kind"},
        )

def test_tangent_line_selector_accepts_pick_rule_dict():
    op = TangentLineOp(
        id="T", circle="C", from_point="P",
        selector={"kind": "closest_to", "p": "Q"},
    )
    from geometry_diagrams.ir.ir import PickClosestTo
    assert isinstance(op.selector, PickClosestTo)

def test_tangent_line_selector_rejects_invalid():
    with pytest.raises(ValidationError):
        TangentLineOp(
            id="T", circle="C", from_point="P",
            selector={"kind": "bogus"},
        )


# ---- Label pos field ----

def test_label_segment_has_pos_field_defaulting_to_auto():
    from geometry_diagrams.recipe.dsl import LabelSegment
    lbl = LabelSegment(kind="label_segment", endpoints=["A", "B"], text="4")
    assert lbl.pos == "auto"

def test_label_segment_pos_above():
    from geometry_diagrams.recipe.dsl import LabelSegment
    lbl = LabelSegment(kind="label_segment", endpoints=["A", "B"], text="4", pos="above")
    assert lbl.pos == "above"

def test_label_segment_pos_invalid_raises():
    from geometry_diagrams.recipe.dsl import LabelSegment
    with pytest.raises(ValidationError):
        LabelSegment(kind="label_segment", endpoints=["A", "B"], text="4", pos="diagonal")

def test_label_angle_has_pos_field_defaulting_to_auto():
    from geometry_diagrams.recipe.dsl import LabelAngle
    lbl = LabelAngle(kind="label_angle", a="A", vertex="B", b="C", text="60°")
    assert lbl.pos == "auto"


# --- RectangleSpec model ---

def test_rectangle_spec_two_adjacent_sides():
    from geometry_diagrams.recipe.dsl import RectangleOp
    op = RectangleOp(id="R", vertices=["A","B","C","D"],
                     spec={"side_AB": 4, "side_BC": 3})
    assert isinstance(op.spec, dict)
    assert op.spec["side_AB"] == 4.0
    assert op.spec["side_BC"] == 3.0

def test_rectangle_spec_with_rotation():
    """rotation is a top-level RectangleOp field, not a spec key."""
    from geometry_diagrams.recipe.dsl import RectangleOp
    op = RectangleOp(id="R", vertices=["A","B","C","D"],
                     spec={"side_AB": 4, "side_BC": 3}, rotation=30.0)
    assert op.rotation == 30.0

def test_rectangle_spec_opposite_sides_raises():
    """side_AB + side_CD are opposite, not adjacent — should fail."""
    from geometry_diagrams.recipe.dsl import RectangleOp
    with pytest.raises(ValidationError):
        RectangleOp(id="R", vertices=["A","B","C","D"],
                    spec={"side_AB": 4, "side_CD": 4})

def test_rectangle_spec_only_one_side_raises():
    from geometry_diagrams.recipe.dsl import RectangleOp
    with pytest.raises(ValidationError):
        RectangleOp(id="R", vertices=["A","B","C","D"],
                    spec={"side_AB": 4})

def test_rectangle_spec_extra_key_raises():
    from geometry_diagrams.recipe.dsl import RectangleOp
    with pytest.raises(ValidationError):
        RectangleOp(id="R", vertices=["A","B","C","D"],
                    spec={"side_AB": 4, "side_BC": 3, "oops": 1})

def test_rectangle_spec_accepts_non_abcd_vertex_letters():
    """Like TriangleOp, side_XY keys use this rectangle's own vertex letters
    directly — no fixed A/B/C/D slots."""
    from geometry_diagrams.recipe.dsl import RectangleOp
    op = RectangleOp(id="R", vertices=["P","Q","R","S"],
                     spec={"side_PQ": 4, "side_QR": 3})
    assert op.spec["side_PQ"] == 4.0
    assert op.spec["side_QR"] == 3.0

def test_rectangle_spec_accepts_reversed_side_key():
    from geometry_diagrams.recipe.dsl import RectangleOp
    op = RectangleOp(id="R", vertices=["P","Q","R","S"],
                     spec={"side_QP": 4, "side_QR": 3})
    assert op.spec["side_PQ"] == 4.0
    assert "side_QP" not in op.spec

def test_rectangle_spec_both_orderings_of_same_edge_raises():
    from geometry_diagrams.recipe.dsl import RectangleOp
    with pytest.raises(ValidationError):
        RectangleOp(id="R", vertices=["P","Q","R","S"],
                    spec={"side_PQ": 4, "side_QP": 5, "side_QR": 3})

def test_rectangle_spec_unknown_side_pair_raises():
    """side_PR names the diagonal (P and R are opposite corners, not an edge
    of the rectangle) — not a valid spec key, same as any unknown key."""
    from geometry_diagrams.recipe.dsl import RectangleOp
    with pytest.raises(ValidationError):
        RectangleOp(id="R", vertices=["P","Q","R","S"],
                    spec={"side_PR": 5, "side_QR": 3})


# --- DSLCheck union ---

def test_dsl_check_distance():
    from geometry_diagrams.recipe.dsl import CheckDistance
    c = CheckDistance(points=["A", "B"], expected=5.0)
    assert c.check == "distance"

def test_dsl_check_parallel():
    from geometry_diagrams.recipe.dsl import CheckParallel
    c = CheckParallel(seg1=["A", "B"], seg2=["C", "D"])
    assert c.check == "parallel"

def test_recipe_dsl_checks_field_accepts_typed_checks():
    from geometry_diagrams.recipe.dsl import CheckDistance, CheckPerpendicular
    r = RecipeDSL(
        construction=[PointOp(id="A", coords=[0, 0]), PointOp(id="B", coords=[3, 0])],
        checks=[
            {"check": "distance", "points": ["A", "B"], "expected": 3.0},
            {"check": "perpendicular", "seg1": ["A", "B"], "seg2": ["B", "C"]},
        ],
    )
    assert len(r.checks) == 2
    assert isinstance(r.checks[0], CheckDistance)

def test_recipe_dsl_checks_rejects_unknown_kind():
    with pytest.raises(ValidationError):
        RecipeDSL(
            construction=[PointOp(id="A", coords=[0, 0])],
            checks=[{"check": "nonexistent_kind", "foo": "bar"}],
        )


# ---- PolygonFromAnglesAndSidesOp ----

def test_polygon_from_angles_and_sides_op_parses():
    from geometry_diagrams.recipe.dsl import PolygonFromAnglesAndSidesOp
    op = PolygonFromAnglesAndSidesOp(
        id="para",
        vertices=["E", "F", "G", "H"],
        side_lengths=[5.0, 5.0, 5.0, 5.0],
        angles=[100.0, 80.0, 100.0, 80.0],
    )
    assert op.op == "polygon_from_angles_and_sides"
    assert op.vertices == ["E", "F", "G", "H"]
    assert op.side_lengths == [5.0, 5.0, 5.0, 5.0]
    assert op.angles == [100.0, 80.0, 100.0, 80.0]
    assert op.center is None


def test_polygon_from_angles_and_sides_op_n_minus_1_angles_valid():
    """N-1 angles accepted — last is inferred from sum constraint."""
    from geometry_diagrams.recipe.dsl import PolygonFromAnglesAndSidesOp
    op = PolygonFromAnglesAndSidesOp(
        id="para",
        vertices=["E", "F", "G", "H"],
        side_lengths=[5.0, 5.0, 5.0, 5.0],
        angles=[100.0, 80.0, 100.0],  # 3 angles for 4 vertices — valid
    )
    assert len(op.angles) == 3


def test_polygon_from_angles_and_sides_op_too_few_angles_raises():
    """N-2 angles (< N-1) should raise ValidationError."""
    from geometry_diagrams.recipe.dsl import PolygonFromAnglesAndSidesOp
    with pytest.raises(ValidationError):
        PolygonFromAnglesAndSidesOp(
            id="para",
            vertices=["E", "F", "G", "H"],
            side_lengths=[5.0, 5.0, 5.0, 5.0],
            angles=[90.0, 90.0],  # 2 angles for 4 vertices — too few
        )


def test_polygon_from_angles_and_sides_op_too_many_angles_raises():
    """N+1 angles should raise ValidationError."""
    from geometry_diagrams.recipe.dsl import PolygonFromAnglesAndSidesOp
    with pytest.raises(ValidationError):
        PolygonFromAnglesAndSidesOp(
            id="para",
            vertices=["E", "F", "G", "H"],
            side_lengths=[5.0, 5.0, 5.0, 5.0],
            angles=[90.0, 90.0, 90.0, 90.0, 90.0],  # 5 angles for 4 vertices
        )


def test_polygon_from_angles_and_sides_op_roundtrips_json():
    """DSLOp union parses polygon_from_angles_and_sides from raw dict."""
    from geometry_diagrams.recipe.dsl import RecipeDSL
    raw = {
        "construction": [{
            "op": "polygon_from_angles_and_sides",
            "id": "para",
            "vertices": ["E", "F", "G", "H"],
            "side_lengths": [5.0, 5.0, 5.0, 5.0],
            "angles": [100.0, 80.0, 100.0, 80.0],
        }]
    }
    dsl = RecipeDSL.model_validate(raw)
    op = dsl.construction[0]
    from geometry_diagrams.recipe.dsl import PolygonFromAnglesAndSidesOp
    assert isinstance(op, PolygonFromAnglesAndSidesOp)


def test_pfas_base_and_ref_point_valid():
    """base + ref_point accepted; side_lengths can be N-1 (omit base edge)."""
    from geometry_diagrams.recipe.dsl import PolygonFromAnglesAndSidesOp
    op = PolygonFromAnglesAndSidesOp(
        id="pent",
        vertices=["B","C","G","H","I"],
        side_lengths=[5.0, 4.0, 4.0, 4.0],  # N-1 = 4, no base edge
        angles=[108.0, 108.0, 108.0, 108.0],  # N-1, last inferred
        base=["B","C"],
        ref_point="X",
    )
    assert op.base == ["B","C"]
    assert op.ref_point == "X"
    assert len(op.side_lengths) == 4

def test_pfas_base_n_side_lengths_accepted():
    """base + N side_lengths: side_lengths[0] is the claimed base edge length."""
    from geometry_diagrams.recipe.dsl import PolygonFromAnglesAndSidesOp
    op = PolygonFromAnglesAndSidesOp(
        id="pent",
        vertices=["B","C","G","H","I"],
        side_lengths=[5.0, 5.0, 4.0, 4.0, 4.0],  # N = 5, includes base edge
        angles=[108.0, 108.0, 108.0, 108.0],
        base=["B","C"],
        ref_point="X",
    )
    assert len(op.side_lengths) == 5

def test_pfas_base_without_ref_point_raises():
    from geometry_diagrams.recipe.dsl import PolygonFromAnglesAndSidesOp
    with pytest.raises(ValidationError):
        PolygonFromAnglesAndSidesOp(
            id="pent", vertices=["B","C","G","H","I"],
            side_lengths=[5.0, 4.0, 4.0, 4.0],
            angles=[108.0, 108.0, 108.0, 108.0],
            base=["B","C"],
        )

def test_pfas_base_with_center_raises():
    from geometry_diagrams.recipe.dsl import PolygonFromAnglesAndSidesOp
    with pytest.raises(ValidationError):
        PolygonFromAnglesAndSidesOp(
            id="pent", vertices=["B","C","G","H","I"],
            side_lengths=[5.0, 4.0, 4.0, 4.0],
            angles=[108.0, 108.0, 108.0, 108.0],
            base=["B","C"], ref_point="X",
            center=[2.0, 2.0],
        )

def test_pfas_base_with_rotation_raises():
    from geometry_diagrams.recipe.dsl import PolygonFromAnglesAndSidesOp
    with pytest.raises(ValidationError):
        PolygonFromAnglesAndSidesOp(
            id="pent", vertices=["B","C","G","H","I"],
            side_lengths=[5.0, 4.0, 4.0, 4.0],
            angles=[108.0, 108.0, 108.0, 108.0],
            base=["B","C"], ref_point="X",
            rotation=15.0,
        )

def test_pfas_base_vertices_must_start_with_base():
    """vertices[0:2] must equal base[0:2]."""
    from geometry_diagrams.recipe.dsl import PolygonFromAnglesAndSidesOp
    with pytest.raises(ValidationError):
        PolygonFromAnglesAndSidesOp(
            id="pent", vertices=["X","Y","G","H","I"],
            side_lengths=[5.0, 4.0, 4.0, 4.0],
            angles=[108.0, 108.0, 108.0, 108.0],
            base=["B","C"], ref_point="R",
        )

def test_pfas_base_too_few_side_lengths_raises():
    """N-2 side_lengths with base is too few (need N-1 or N)."""
    from geometry_diagrams.recipe.dsl import PolygonFromAnglesAndSidesOp
    with pytest.raises(ValidationError):
        PolygonFromAnglesAndSidesOp(
            id="pent", vertices=["B","C","G","H","I"],
            side_lengths=[5.0, 4.0, 4.0],  # N-2 = 3, too few
            angles=[108.0, 108.0, 108.0, 108.0],
            base=["B","C"], ref_point="R",
        )


# ---- Annotation marks ----

def test_mark_angle_pair_parses():
    from geometry_diagrams.recipe.dsl import MarkAnglePair
    mark = MarkAnglePair.model_validate({
        "kind": "mark_angle_pair",
        "relation": "alternate_interior",
        "vertices": ["G", "H"],
        "rays_along": ["A", "D"],
        "group": 2,
    })
    assert mark.vertices == ["G", "H"]
    assert mark.rays_along == ["A", "D"]
    assert mark.relation == "alternate_interior"

def test_mark_angle_pair_requires_two_vertices():
    from geometry_diagrams.recipe.dsl import MarkAnglePair
    with pytest.raises(ValidationError):
        MarkAnglePair.model_validate({
            "kind": "mark_angle_pair",
            "relation": "corresponding",
            "vertices": ["G"],
            "rays_along": ["A", "D"],
        })

def test_mark_angle_pair_requires_two_rays_along():
    from geometry_diagrams.recipe.dsl import MarkAnglePair
    with pytest.raises(ValidationError):
        MarkAnglePair.model_validate({
            "kind": "mark_angle_pair",
            "relation": "corresponding",
            "vertices": ["G", "H"],
            "rays_along": ["A"],
        })

def test_mark_angle_pair_rejects_unknown_relation():
    from geometry_diagrams.recipe.dsl import MarkAnglePair
    with pytest.raises(ValidationError):
        MarkAnglePair.model_validate({
            "kind": "mark_angle_pair",
            "relation": "co_interior",
            "vertices": ["G", "H"],
            "rays_along": ["A", "D"],
        })

def test_annotations_accept_mark_angle_pair():
    """mark_angle_pair must be usable inside annotations.marks, same as mark_angle."""
    from geometry_diagrams.recipe.dsl import RecipeDSL
    dsl = RecipeDSL.model_validate({
        "mode": "grid",
        "construction": [
            {"op": "point", "id": "A", "coords": [0, 0]},
            {"op": "point", "id": "B", "coords": [1, 0]},
        ],
        "annotations": {
            "marks": [
                {"kind": "mark_angle_pair", "relation": "corresponding",
                 "vertices": ["A", "B"], "rays_along": ["A", "B"], "group": 1},
            ],
        },
    })
    assert dsl.annotations.marks[0].kind == "mark_angle_pair"


def test_triangle_empty_spec_validates():
    """An empty spec is legal at validation (a triangle over placed points)."""
    assert TriangleOp(id="T", vertices=["A", "B", "C"]).spec == {}
