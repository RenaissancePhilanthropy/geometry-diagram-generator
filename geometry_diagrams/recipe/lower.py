# recipe/lower.py
"""RecipeDSL → DiagramIR lowering pass.

Public API: lower_to_ir(dsl: RecipeDSL) -> DiagramIR

No SymPy dependency. Pure structural transformation. Triangle coordinates
are computed using recipe.solve.solve_triangle (basic trig only).
"""
from __future__ import annotations

import math
import re
from typing import Any

from ..ir.derived import REGISTRY as DERIVED_REGISTRY, render_refs
from ..ir.refs import def_references
from ..ir.ir import (
    DiagramIR, Canvas, Params,
    PointFixed, PointOn, PointOnParam, PointMidpoint, PointFoot, PointBetween, PointTriangleCenter,
    PointReflect, PointRotate, PointIntersection, PointAlias,
    LineThrough, LineParallelThrough, LinePerpendicularThrough, LineAngleBisector,
    LineTangent, Segment, Ray,
    CircleCenterPoint, CircleCenterRadius, CircleThrough3, CircleTangentAt,
    ArcCenterStartEnd, SectorCenterStartEnd,
    EllipseCenterAxes, EllipseBBox, EllipseFoci, EllipseCenterEccentricity,
    Triangle, Polygon, PolygonExterior, PolygonOnEdge,
    Check, Perpendicular, Contains, RightAngle, AnglePoints,
    AngleEqual, EqualLength, Parallel, RatioEqual, PendingAnglePair,
    CirclesTangent, Collinear, DistanceEquals, Tangent, AngleValue,
    Draw, DrawPoints, Fill, LabelPoint as IRLabelPoint, MarkRightAngles,
    MarkAngles, MarkSegments, MarkArcs as IRMarkArcs, LabelSegment as IRLabelSegment,
    LabelAngle as IRLabelAngle, LabelFreeText as IRLabelFreeText,
    LabelAlongArc as IRLabelAlongArc,
    RenderOp, DefStmt, PickRule,
    RectangularPrism, VolumeEquals, TrueLengthEquals, BlockStack, CubeCountEquals,
)
from ..ir import prism as _prism
from .expressions import ExpressionError, eval_expr
from .dsl import (
    RecipeDSL, DSLAnnotations,
    CheckDistance, CheckParallel, CheckPerpendicular, CheckAngleEquals,
    CheckCollinear, CheckPointOnCircle, CheckTangent, CheckVolume, CheckTrueLength, CheckCubeCount,
    PrismOp, StackOp,
    TriangleOp, CircleOp, EllipseOp, PolygonOp, PointOp, PointExternalOp, CanvasOp,
    RegularPolygonOp, PointAlongOp, ExtendSegmentOp,
    MidpointOp, IntersectionOp, PerpendicularOp, ParallelOp,
    LineThroughOp, SegmentOp, RayOp, ReflectionOp, RotationOp,
    PointOnSegmentOp, TangentLineOp, CircleTangentAtOp, PointFootOp, CircleThrough3Op,
    AltitudeOp, CircumcircleOp, IncircleOp, PerpendicularBisectorOp,
    AngleBisectorOp, CentroidOp, MedianOp, PolygonExteriorOp,
    RectangleOp, PolygonFromSidesOp, PolygonFromAnglesAndSidesOp, FillOp, ArcOp, SectorOp, RegularSectorsOp,
    MarkAngle, MarkRightAngle, MarkEqualLengths, MarkParallel, MarkProportional, MarkAnglePair,
    MarkArcs as DSLMarkArcs,
    LabelSegment as DSLLabelSegment,
    LabelPoint as DSLLabelPoint,
    LabelAngle as DSLLabelAngle,
    LabelFreeText as DSLLabelFreeText,
    LabelAlongArc as DSLLabelAlongArc,
    DrawObj,
)
from .solve import SpecError, verify_spec_against_result, solve_triangle, solve_rectangle, solve_polygon_from_sides, solve_polygon_from_angles_and_sides


class LoweringError(ValueError):
    """Raised when a RecipeDSL cannot be lowered to DiagramIR."""


_DEG_TO_RAD = math.pi / 180.0

_POS_TO_ANGLE: dict[str, float | None] = {
    "auto": None,
    "right": 0.0,
    "above right": 45.0,
    "above": 90.0,
    "above left": 135.0,
    "left": 180.0,
    "below left": 225.0,
    "below": 270.0,
    "below right": 315.0,
}

# Matches a bare numeric degree label, e.g. "70°" or "70.5°" — deliberately
# does NOT match algebraic labels ("x°", "2x"), angle numbering ("1", "2"),
# or anything else with no degree sign, since none of those name a single
# checkable geometric value.
_NUMERIC_DEGREE_RE = re.compile(r"^\s*\d+(\.\d+)?\s*°\s*$")


def _string_values(value: Any) -> set[str]:
    """Every string nested anywhere in a model_dump() value."""
    if isinstance(value, str):
        return {value}
    if isinstance(value, dict):
        return set().union(*(_string_values(v) for v in value.values()))
    if isinstance(value, (list, tuple)):
        return set().union(*(_string_values(v) for v in value))
    return set()


_VERTEX_DEFINING_OPS = (
    TriangleOp, RectangleOp, PolygonFromSidesOp, PolygonFromAnglesAndSidesOp,
    RegularPolygonOp, PolygonExteriorOp,
)


class _Lowerer:
    """Stateful lowering context for a single RecipeDSL."""

    def __init__(self) -> None:
        self._defs: list[DefStmt] = []
        self._ghosts: dict[str, DefStmt] = {}  # guessed-origin points injected for undefined references, by id
        self._checks: list[Check] = []
        self._renders: list[RenderOp] = []
        self._canvas: Canvas | None = None
        # Maps triangle DSL id → [v0, v1, v2] vertex names (for circumcircle etc.)
        self._triangle_vertices: dict[str, list[str]] = {}
        # Maps polygon/rectangle DSL id → vertex names (for incircle support)
        self._polygon_vertices: dict[str, list[str]] = {}
        # Maps circle DSL id → center point id (for tangent-at-point support)
        self._circle_centers: dict[str, str] = {}
        # All non-implicit point IDs defined in construction order
        self._point_ids: list[str] = []
        # All non-implicit drawable object IDs (set for O(1) membership, order via _defs)
        self._drawable: set[str] = set()
        # Points that only anchor a prism/stack (its origin): the solid's own
        # corner is that point, so it gets no auto dot or label.
        self._solid_origins: set[str] = set()
        # Right-angle triples from triangle specs and altitude ops
        self._right_angle_triples: list[tuple[str, str, str]] = []  # (a, vertex, b)
        # Resolved coordinate floats for auto-canvas computation (keyed by point id)
        self._coord_floats: dict[str, tuple[float, float]] = {}
        # Named + inline styles to forward to DiagramIR.styles
        self._styles: dict[str, dict[str, Any]] = {}
        self._inline_style_counter: int = 0
        # Unresolved mark_angle_pair annotations — resolved post-compile
        self._pending_angle_pairs: list[PendingAnglePair] = []
        # Prism DSL id -> RectangularPrism def (for segment reuse of its edges)
        self._prisms: dict[str, RectangularPrism] = {}
        # Segment op id -> (prism edge id, prism id) for a `segment` op joining
        # two corners of one prism edge. The op's id is an alias of that edge:
        # never auto-drawn while its prism is drawn (the edge already is), an
        # explicit draw of it draws the edge (like the `endpoints` shorthand),
        # and its own Segment def is kept only when another definition, check
        # or render op still names the id (so such references resolve).
        self._edge_aliases: dict[str, tuple[str, str]] = {}
        # Points (x, y) the auto canvas must contain beyond the solved points:
        # each added definition's registry ``canvas_extent`` (a prism's or a
        # block stack's projected bounding-box corners), see ``_add``.
        self._extent_points: list[tuple[float, float]] = []

    # ------------------------------------------------------------------
    # Entry point
    # ------------------------------------------------------------------

    # Op types whose named fields reference *pre-existing* points (as opposed to
    # fields that name points the op itself defines, e.g. RectangleOp.vertices,
    # PolygonFromSidesOp.vertices, RegularPolygonOp.vertices/center). Each field
    # may hold a single point id (str) or a list of point ids.
    _POINT_REF_FIELDS: dict[type, list[str]] = {
        CircleOp: ["center", "through"],
        CircleThrough3Op: ["through"],
        PolygonOp: ["vertices"],
        PolygonExteriorOp: ["base", "ref_point"],
        PrismOp: ["origin"],
        StackOp: ["origin"],
    }

    def _inject_implicit_points(self, construction: list[Any]) -> None:
        """Auto-inject PointFixed(0,0) for any point IDs referenced but never defined.

        LLMs sometimes reference a point (e.g. circle center='O', or a polygon
        vertex) without emitting an explicit 'point' op for it. Rather than
        failing at IR compilation, we silently create the point at the origin.
        This is an intentional robustness measure — the LLM usually intends
        the point to be at (0,0) anyway.
        """
        defined_ids = {op.id for op in construction if hasattr(op, "id") and op.id}
        # Ops that define their own vertex points: a vertex they name is defined.
        for op in construction:
            if isinstance(op, _VERTEX_DEFINING_OPS):
                defined_ids.update(op.vertices)

        def _inject(pid: Any) -> None:
            if pid and isinstance(pid, str) and pid not in defined_ids:
                ghost = PointFixed(id=pid, x=0.0, y=0.0)
                self._defs.insert(0, ghost)
                self._ghosts[pid] = ghost
                self._point_ids.insert(0, pid)
                defined_ids.add(pid)

        for op in construction:
            fields = self._POINT_REF_FIELDS.get(type(op), [])
            for field in fields:
                value = getattr(op, field, None)
                if isinstance(value, list):
                    for pid in value:
                        _inject(pid)
                else:
                    _inject(value)

    def _anchor_only_origins(self, construction: list[Any]) -> set[str]:
        """Solid origins that no other construction op mentions: a point that is
        only where a prism/stack sits is not a point of the figure, so it gets no
        auto dot or label (an op that uses it keeps both)."""
        def mentions(value: Any, pid: str) -> bool:
            if isinstance(value, str):
                return value == pid
            if isinstance(value, dict):
                return any(mentions(v, pid) for v in value.values())
            if isinstance(value, (list, tuple)):
                return any(mentions(v, pid) for v in value)
            return False

        anchors = set()
        for pid in self._solid_origins:
            others = [
                op.model_dump() for op in construction
                if getattr(op, "id", None) != pid
                and not (isinstance(op, (PrismOp, StackOp)) and op.origin == pid)
            ]
            if not any(mentions(o, pid) for o in others):
                anchors.add(pid)
        return anchors

    def lower(self, dsl: RecipeDSL) -> DiagramIR:
        self._inject_implicit_points(dsl.construction)
        for op in dsl.construction:
            self._lower_op(op)
        self._point_ids = list(dict.fromkeys(self._point_ids))   # an identical re-definition lists a point twice
        self._solid_origins = self._anchor_only_origins(dsl.construction)
        self._apply_annotations(dsl.annotations, dsl.construction)
        self._lower_checks(dsl.checks)
        self._prune_unreferenced_edge_aliases()
        canvas = self._canvas or self._auto_canvas()
        return DiagramIR(
            define=self._defs,
            checks=self._checks,
            render=self._renders,
            pending_angle_pairs=self._pending_angle_pairs,
            canvas=canvas,
            styles=self._styles,
        )

    # ------------------------------------------------------------------
    # Op dispatch
    # ------------------------------------------------------------------

    def _lower_op(self, op: Any) -> None:
        match op:
            # --- Foundation ---
            case TriangleOp():
                self._lower_triangle(op)
            case CircleOp():
                self._lower_circle(op)
            case EllipseOp():
                self._lower_ellipse(op)
            case PolygonOp():
                self._add(Polygon(id=op.id, points=op.vertices))
                self._drawable.add(op.id)
                self._polygon_vertices[op.id] = list(op.vertices)
            case PointOp():
                self._add(PointFixed(id=op.id, x=op.coords[0], y=op.coords[1]))
                self._point_ids.append(op.id)
                self._coord_floats[op.id] = (op.coords[0], op.coords[1])
            case CanvasOp():
                optional = {
                    k: v for k in (
                        "grid_step", "tick_step", "x_tick_step", "y_tick_step",
                        "x_grid_step", "y_grid_step", "aspect",
                    ) if (v := getattr(op, k)) is not None
                }
                try:
                    self._canvas = Canvas(
                        xmin=op.x_range[0], xmax=op.x_range[1],
                        ymin=op.y_range[0], ymax=op.y_range[1],
                        grid=op.grid, axes=op.axes,
                        show_ticks=op.show_ticks,
                        show_tick_labels=op.show_tick_labels,
                        show_axis_labels=op.show_axis_labels,
                        **optional,
                    )
                except ValueError as e:
                    raise LoweringError(f"canvas '{op.id}': {e}") from e
            case RegularPolygonOp():
                self._lower_regular_polygon(op)
            case PointExternalOp():
                self._lower_point_external(op)
            # --- Derived (passthroughs) ---
            case MidpointOp():
                self._add(PointMidpoint(id=op.id, p=op.of[0], q=op.of[1]))
                self._point_ids.append(op.id)
            case IntersectionOp():
                pick = op.selector  # already a PickRule or None (validated at parse time)
                self._add(PointIntersection(id=op.id, obj1=op.of[0], obj2=op.of[1], pick=pick))
                self._point_ids.append(op.id)
            case PerpendicularOp():
                self._lower_perpendicular(op)
            case ParallelOp():
                self._lower_parallel(op)
            case LineThroughOp():
                self._add(LineThrough(id=op.id, p=op.points[0], q=op.points[1]))
                self._drawable.add(op.id)
            case SegmentOp():
                self._add(Segment(id=op.id, a=op.endpoints[0], b=op.endpoints[1]))
                owner = self._prism_edge_owner(op.endpoints[0], op.endpoints[1])
                if owner is None:
                    self._drawable.add(op.id)
                else:
                    # Along one prism edge: the op's id becomes an alias of the
                    # prism's own edge (see _edge_aliases) instead of a second
                    # stroke over the face outline.
                    self._edge_aliases[op.id] = owner
            case RayOp():
                self._add(Ray(id=op.id, a=op.from_, b=op.through))
                self._drawable.add(op.id)
            case ReflectionOp():
                if op.point == op.over:
                    raise LoweringError(
                        f"ReflectionOp '{op.id}': reflecting point '{op.point}' across itself "
                        "produces the same point — use a different axis"
                    )
                self._add(PointReflect(id=op.id, source=op.point, across=op.over))
                self._point_ids.append(op.id)
            case RotationOp():
                if op.point == op.center:
                    raise LoweringError(
                        f"RotationOp '{op.id}': rotating point '{op.point}' around itself "
                        f"produces the same point — use a different source point "
                        f"(e.g. a point on a circle) or place the point with coordinates"
                    )
                angle_rad = self._num(op.angle, f"RotationOp '{op.id}' angle") * _DEG_TO_RAD
                self._add(PointRotate(id=op.id, center=op.center, source=op.point, angle=angle_rad))
                self._point_ids.append(op.id)
                # Rotating a point with an already-known coordinate around an
                # already-known center by a fixed angle is plain closed-form
                # trig — no SymPy solving needed. Populating _coord_floats
                # here (best-effort; a symbolic center/source with no float
                # coords yet just leaves this point unresolved at lowering
                # time, same as before) lets label_angle auto-derive its text
                # immediately for the common case of rotating already-placed
                # points, instead of always needing full SymPy compilation.
                if op.center in self._coord_floats and op.point in self._coord_floats:
                    ox, oy = self._coord_floats[op.center]
                    px, py = self._coord_floats[op.point]
                    dx, dy = px - ox, py - oy
                    cos_a, sin_a = math.cos(angle_rad), math.sin(angle_rad)
                    self._coord_floats[op.id] = (
                        round(ox + dx * cos_a - dy * sin_a, 10),
                        round(oy + dx * sin_a + dy * cos_a, 10),
                    )
            case PointOnSegmentOp():
                if op.segment[0] == op.segment[1]:
                    raise LoweringError(
                        f"point_on_segment '{op.id}': both endpoints are the same point "
                        f"({op.segment[0]!r}). To place a point on a circle, use "
                        "'intersection' of a 'line_through' with the circle instead."
                    )
                self._add(PointBetween(id=op.id, a=op.segment[0], b=op.segment[1], ratio=op.ratio))
                self._point_ids.append(op.id)
            case TangentLineOp():
                self._lower_tangent_line(op)
            case CircleTangentAtOp():
                self._lower_circle_tangent_at(op)
            case PointAlongOp():
                self._lower_point_along(op)
            case ExtendSegmentOp():
                self._lower_extend_segment(op)
            case PointFootOp():
                self._lower_point_foot(op)
            case CircleThrough3Op():
                self._lower_circle_through_3(op)
            # --- Composite ---
            case AltitudeOp():
                self._lower_altitude(op)
            case CircumcircleOp():
                self._lower_circumcircle(op)
            case IncircleOp():
                self._lower_incircle(op)
            case PerpendicularBisectorOp():
                self._lower_perp_bisector(op)
            case AngleBisectorOp():
                self._add(LineAngleBisector(id=op.id, vertex=op.vertex, a=op.ray1_toward, b=op.ray2_toward))
                self._drawable.add(op.id)
            case CentroidOp():
                self._add(PointTriangleCenter(id=op.id, tri=op.of, which="centroid"))
                self._point_ids.append(op.id)
            case MedianOp():
                self._lower_median(op)
            case PolygonExteriorOp():
                # Build the full vertex name list for all n vertices.
                # The LLM may provide either:
                #   n names  → names for ALL vertices (including base positions)
                #   n-base_count names → names for the NEW vertices only
                #   fewer → auto-fill missing with {id}_v{k}
                base_count = len(op.base)
                n_new = op.n - base_count
                user_names = list(op.vertices or [])
                if len(user_names) == op.n:
                    # Full vertex list: user is naming all n vertices
                    all_vertex_names = user_names
                else:
                    # New-only (or partial): prefix with base point names, auto-fill gaps
                    all_vertex_names = list(op.base) + [
                        user_names[i] if i < len(user_names) else f"{op.id}_v{base_count + i}"
                        for i in range(n_new)
                    ]
                self._add(PolygonExterior(
                    id=op.id, a=op.base[0], b=op.base[1],
                    ref=op.ref_point, sides=op.n,
                    vertex_names=all_vertex_names,
                ))
                self._drawable.add(op.id)
                # Register new vertex names as point IDs (coordinates resolved later by SymPy)
                for vname in all_vertex_names[base_count:]:
                    self._point_ids.append(vname)
            case RectangleOp():
                self._lower_rectangle(op)
            case PolygonFromSidesOp():
                self._lower_polygon_from_sides(op)
            case PolygonFromAnglesAndSidesOp():
                self._lower_polygon_from_angles_and_sides(op)
            case ArcOp():
                self._add(ArcCenterStartEnd(
                    id=op.id, center=op.center, start=op.start, end=op.end,
                    reflex=op.reflex,
                ))
                self._drawable.add(op.id)
            case SectorOp():
                self._add(SectorCenterStartEnd(
                    id=op.id, center=op.center,
                    start=op.start, end=op.end, reflex=op.reflex,
                ))
                self._drawable.add(op.id)
            case RegularSectorsOp():
                self._lower_regular_sectors(op)
            case FillOp():
                self._lower_fill(op)
            case PrismOp():
                self._lower_prism(op)
            case StackOp():
                self._lower_stack(op)
            case _:
                raise LoweringError(f"Unhandled DSL op type: {type(op).__name__}")

    # ------------------------------------------------------------------
    # Foundation helpers
    # ------------------------------------------------------------------

    def _placed_vertices(self, vertices: list[str]) -> list[str]:
        defined = {d.id for d in self._defs}
        return [v for v in vertices if v in defined]

    def _check_partial_placement(self, label: str, op_id: str, vertices: list[str]) -> bool:
        """True when every vertex is already a point of the figure, False when
        none is; a partial predefinition is a LoweringError."""
        placed = self._placed_vertices(vertices)
        if not placed:
            return False
        if len(placed) == len(vertices):
            return True
        missing = [v for v in vertices if v not in placed]
        raise LoweringError(
            f"{label} '{op_id}': {placed} already defined but {missing} not; define all "
            f"of {vertices} with point ops (then the {label.lower()} takes their positions) "
            "or none of them (then the spec places them)"
        )

    def _lower_triangle(self, op: TriangleOp) -> None:
        # op.spec is already keyed by this triangle's own real vertex letters
        # (side_XY/angle_X/right_angle_at="X") — no positional translation
        # needed, it's the same shape solve_triangle expects natively.
        if self._check_partial_placement("Triangle", op.id, op.vertices):
            # The vertices are already points of the figure: the triangle takes
            # their positions; a spec may only restate them.
            if op.spec and all(v in self._coord_floats for v in op.vertices):
                try:
                    verify_spec_against_result(
                        op.vertices,
                        {k: v for k, v in op.spec.items() if k != "right_angle_at"},
                        {v: self._coord_floats[v] for v in op.vertices},
                    )
                except SpecError as e:
                    raise LoweringError(
                        f"Triangle '{op.id}': the spec contradicts the already placed points "
                        f"{op.vertices} ({e}); give no spec (the triangle takes their "
                        "positions) or drop the point ops (the spec places them)"
                    ) from e
        else:
            if not op.spec:
                raise LoweringError(
                    f"Triangle '{op.id}': give a spec, or place {op.vertices} with point ops first"
                )
            try:
                coords = solve_triangle(op.vertices, op.spec, center=op.center)
            except Exception as e:
                raise LoweringError(f"Triangle '{op.id}': {e}") from e

            for name in op.vertices:
                x, y = coords[name]
                self._add(PointFixed(id=name, x=round(x, 10), y=round(y, 10)))
                self._point_ids.append(name)
                self._coord_floats[name] = (round(x, 10), round(y, 10))

        self._add(Triangle(id=op.id, a=op.vertices[0], b=op.vertices[1], c=op.vertices[2]))
        self._drawable.add(op.id)
        self._triangle_vertices[op.id] = list(op.vertices)

        # Auto-generate right_angle check if spec has right_angle_at
        right_angle_at = op.spec.get("right_angle_at")
        if right_angle_at is not None:
            others = [v for v in op.vertices if v != right_angle_at]
            triple = (others[0], right_angle_at, others[1])
            self._checks.append(RightAngle(angle=AnglePoints(a=triple[0], o=triple[1], b=triple[2])))
            self._right_angle_triples.append(triple)

    def _lower_rectangle(self, op: RectangleOp) -> None:
        # op.spec is already keyed by this rectangle's own real vertex letters
        # (side_XY) — no positional translation needed.
        if self._check_partial_placement("Rectangle", op.id, op.vertices):
            if op.spec and all(v in self._coord_floats for v in op.vertices):
                self._verify_sides_against_placed("Rectangle", op.id, op.vertices, op.spec)
        else:
            if not op.spec:
                raise LoweringError(
                    f"Rectangle '{op.id}': give a spec, or place {op.vertices} with point ops first"
                )
            spec_dict: dict[str, Any] = {"rotation": op.rotation, **op.spec}

            try:
                center = tuple(op.center) if op.center is not None else (2.0, 2.0)
                coords = solve_rectangle(op.vertices, spec_dict, center=center)
            except Exception as e:
                raise LoweringError(f"Rectangle '{op.id}': {e}") from e

            for name in op.vertices:
                x, y = coords[name]
                self._add(PointFixed(id=name, x=round(x, 10), y=round(y, 10)))
                self._point_ids.append(name)
                self._coord_floats[name] = (round(x, 10), round(y, 10))

        self._add(Polygon(id=op.id, points=list(op.vertices)))
        self._drawable.add(op.id)
        self._polygon_vertices[op.id] = list(op.vertices)

        # Auto right-angle check at vertex[0] (corner A, between D–A–B)
        a, b, _c, d = op.vertices
        self._right_angle_triples.append((b, a, d))

    def _verify_sides_against_placed(
        self, label: str, op_id: str, vertices: list[str], spec: dict[str, float]
    ) -> None:
        """LoweringError when a side_XY length disagrees with the placed points."""
        for key, value in spec.items():
            if not key.startswith("side_"):
                continue
            for a in vertices:
                for b in vertices:
                    if a != b and key == f"side_{a}{b}":
                        actual = math.dist(self._coord_floats[a], self._coord_floats[b])
                        if abs(actual - float(value)) > 5e-3 * max(float(value), actual, 1e-12):
                            raise LoweringError(
                                f"{label} '{op_id}': {key}={value} contradicts the already "
                                f"placed points (they give {actual:.4g}); drop the spec "
                                "(the figure takes the placed positions) or the point ops"
                            )

    def _verify_cyclic_sides_against_placed(
        self, label: str, op_id: str, vertices: list[str], side_lengths: list[float]
    ) -> None:
        n = len(vertices)
        for i, expected in enumerate(side_lengths):
            a, b = vertices[i], vertices[(i + 1) % n]
            if a in self._coord_floats and b in self._coord_floats:
                actual = math.dist(self._coord_floats[a], self._coord_floats[b])
                if abs(actual - expected) > 5e-3 * max(expected, actual, 1e-12):
                    raise LoweringError(
                        f"{label} '{op_id}': side {a}{b} is {expected} in the op but the "
                        f"already placed points give {actual:.4g}; drop the point ops "
                        "(the op places its vertices)"
                    )

    def _lower_polygon_from_sides(self, op: PolygonFromSidesOp) -> None:
        if self._check_partial_placement("polygon_from_sides", op.id, op.vertices):
            self._verify_cyclic_sides_against_placed(
                "polygon_from_sides", op.id, op.vertices, op.side_lengths
            )
        else:
            try:
                coords = solve_polygon_from_sides(op.vertices, op.side_lengths, center=op.center)
            except Exception as e:
                raise LoweringError(f"polygon_from_sides '{op.id}': {e}") from e
            for name in op.vertices:
                x, y = coords[name]
                self._add(PointFixed(id=name, x=x, y=y))
                self._point_ids.append(name)
                self._coord_floats[name] = (x, y)
        self._add(Polygon(id=op.id, points=list(op.vertices)))
        self._drawable.add(op.id)
        self._polygon_vertices[op.id] = list(op.vertices)

    def _lower_polygon_from_angles_and_sides(self, op: PolygonFromAnglesAndSidesOp) -> None:
        n = len(op.vertices)
        # Expand angles: N-1 → N by inferring the last
        expected_sum = (n - 2) * 180.0
        angs = list(op.angles)
        if len(angs) == n - 1:
            angs.append(expected_sum - sum(angs))

        if op.base is None:
            # --- Standalone mode: same as before, pass rotation ---
            if self._check_partial_placement(
                "polygon_from_angles_and_sides", op.id, op.vertices
            ):
                if len(op.side_lengths) == n:
                    self._verify_cyclic_sides_against_placed(
                        "polygon_from_angles_and_sides", op.id, op.vertices, op.side_lengths
                    )
            else:
                try:
                    coords = solve_polygon_from_angles_and_sides(
                        op.vertices, op.side_lengths, angs, center=op.center, rotation=op.rotation
                    )
                except Exception as e:
                    raise LoweringError(f"polygon_from_angles_and_sides '{op.id}': {e}") from e
                for name in op.vertices:
                    x, y = coords[name]
                    self._add(PointFixed(id=name, x=x, y=y))
                    self._point_ids.append(name)
                    self._coord_floats[name] = (x, y)
            self._add(Polygon(id=op.id, points=list(op.vertices)))
            self._drawable.add(op.id)
            self._polygon_vertices[op.id] = list(op.vertices)
        else:
            # --- Edge-anchored mode: emit PolygonOnEdge IR def ---
            sides = list(op.side_lengths)
            if len(sides) == n:
                # LLM included the base edge as sides[0]
                claimed_base = sides[0]
                non_base_sides = sides[1:]
            else:
                # N-1 sides: no base edge provided
                claimed_base = None
                non_base_sides = sides  # already N-1

            self._add(PolygonOnEdge(
                id=op.id,
                a=op.base[0],
                b=op.base[1],
                ref=op.ref_point,
                vertex_names=list(op.vertices),
                side_lengths=non_base_sides,
                angles=angs,
                claimed_base_length=claimed_base,
            ))
            self._drawable.add(op.id)
            # vertices[0] and [1] already defined; register [2..N-1] as point IDs only
            for vname in op.vertices[2:]:
                self._point_ids.append(vname)

    def _lower_fill(self, op: FillOp) -> None:
        style_key = self._resolve_style(op.style)
        self._renders.append(Fill(
            obj=op.obj,
            holes=list(op.holes),
            opacity=op.opacity,
            style=style_key,
        ))

    def _lower_prism(self, op: PrismOp) -> None:
        stmt = RectangularPrism(
            id=op.id, origin=op.origin, length=op.length, width=op.width, height=op.height,
            unit_cubes=op.unit_cubes, vertex_names=op.vertex_names, view=op.view,
            depth_angle=op.depth_angle, depth_scale=op.depth_scale, side=op.side,
            length_label=op.length_label, width_label=op.width_label,
            height_label=op.height_label, base_area_label=op.base_area_label,
        )
        try:
            _prism.projection_for(op.view, op.side, op.depth_angle, op.depth_scale)
        except ValueError as exc:
            raise LoweringError(f"prism {op.id!r}: {exc}") from exc
        self._add(stmt)  # canvas fit: the prism's registry canvas_extent hook
        self._solid_origins.add(op.origin)
        self._drawable.add(op.id)
        self._prisms[op.id] = stmt
        names = _prism.corner_names(stmt)
        if op.vertex_names is not None and len(names) == 8:
            # Named corners join the labelled points; default ids stay unlabeled.
            self._point_ids.extend(names[bits] for bits in _prism.CORNER_BITS)

    def _lower_stack(self, op: StackOp) -> None:
        stmt = BlockStack(
            id=op.id, origin=op.origin, heights=op.heights, cubes=op.cubes, view=op.view,
            depth_angle=op.depth_angle, depth_scale=op.depth_scale, side=op.side,
            front_color=op.front_color, side_color=op.side_color, top_color=op.top_color,
            count_label=op.count_label,
        )
        try:
            _prism.projection_for(op.view, op.side, op.depth_angle, op.depth_scale)
        except ValueError as exc:
            raise LoweringError(f"stack {op.id!r}: {exc}") from exc
        self._add(stmt)  # canvas fit: the stack's registry canvas_extent hook
        self._solid_origins.add(op.origin)
        self._drawable.add(op.id)

    def _origin_xy(self, pid: str) -> tuple[float, float] | None:
        if pid in self._coord_floats:
            return self._coord_floats[pid]
        for d in self._defs:
            if isinstance(d, PointFixed) and d.id == pid:
                return (float(d.x), float(d.y))
        return None

    def _lower_regular_sectors(self, op: RegularSectorsOp) -> None:
        import math as _math
        if op.center not in self._coord_floats:
            raise LoweringError(
                f"regular_sectors '{op.id}': center point '{op.center}' not in coord table. "
                "Define the center point before this op."
            )
        cx, cy = self._coord_floats[op.center]
        r = self._num(op.radius, f"regular_sectors '{op.id}' radius")
        n = op.n
        if n < 2:
            raise LoweringError(f"regular_sectors '{op.id}': n must be ≥ 2, got {n}")
        # Emit N spoke-endpoint PointFixed defs
        spoke_ids: list[str] = []
        for k in range(n):
            angle_deg = op.start_angle + k * 360.0 / n
            angle_rad = _math.radians(angle_deg)
            px = round(cx + r * _math.cos(angle_rad), 10)
            py = round(cy + r * _math.sin(angle_rad), 10)
            spoke_id = f"{op.id}__r{k}"
            self._defs.append(PointFixed(id=spoke_id, x=px, y=py))
            self._coord_floats[spoke_id] = (px, py)
            spoke_ids.append(spoke_id)
        # Emit N SectorCenterStartEnd defs (sector k: spoke k → spoke (k+1)%n)
        for k in range(n):
            sec_id = f"{op.id}__{k}"
            self._add(SectorCenterStartEnd(
                id=sec_id,
                center=op.center,
                start=spoke_ids[k],
                end=spoke_ids[(k + 1) % n],
            ))
            self._drawable.add(sec_id)

    def _lower_circle(self, op: CircleOp) -> None:
        if op.radius is not None:
            self._add(CircleCenterRadius(id=op.id, center=op.center, radius=op.radius))
        else:
            self._add(CircleCenterPoint(id=op.id, center=op.center, through=op.through))
        self._drawable.add(op.id)
        self._circle_centers[op.id] = op.center

    def _lower_ellipse(self, op: EllipseOp) -> None:
        if op.bbox is not None:
            self._add(EllipseBBox(id=op.id, corner1=op.bbox[0], corner2=op.bbox[1]))
        elif op.foci is not None:
            self._add(EllipseFoci(
                id=op.id,
                focus1=op.foci[0],
                focus2=op.foci[1],
                major_axis=op.major_axis,
                through=op.through,
            ))
        elif op.semi_major is not None:
            self._add(EllipseCenterEccentricity(
                id=op.id,
                center=op.center,
                semi_major=op.semi_major,
                eccentricity=op.eccentricity,
                orientation=op.orientation or "horizontal",
            ))
        else:
            self._add(EllipseCenterAxes(
                id=op.id,
                center=op.center,
                hradius=op.hradius,
                vradius=op.vradius,
            ))
        self._drawable.add(op.id)

    def _lower_regular_polygon(self, op: RegularPolygonOp) -> None:
        n = len(op.vertices)
        radius = self._num(op.radius, f"regular_polygon '{op.id}' radius")
        start_rad = math.radians(self._num(op.start_angle, f"regular_polygon '{op.id}' start_angle"))
        if op.center in self._coord_floats:
            cx, cy = self._coord_floats[op.center]
        else:
            cx, cy = 0.0, 0.0  # fallback; center should always be defined first
        for i, vid in enumerate(op.vertices):
            angle = start_rad + i * 2 * math.pi / n
            x = round(cx + radius * math.cos(angle), 10)
            y = round(cy + radius * math.sin(angle), 10)
            self._defs.append(PointFixed(id=vid, x=x, y=y))
            self._point_ids.append(vid)
            self._coord_floats[vid] = (x, y)
        if op.star:
            reordered = [op.vertices[(i * 2) % n] for i in range(n)]
        else:
            reordered = list(op.vertices)
        self._defs.append(Polygon(id=op.id, points=reordered))
        self._drawable.add(op.id)
        self._polygon_vertices[op.id] = list(op.vertices)

    def _lower_point_external(self, op: PointExternalOp) -> None:
        # Find circle center and radius from previously defined circles
        circle_def = next((d for d in self._defs if d.id == op.relative_to), None)
        if circle_def is None:
            raise LoweringError(f"point_external: circle {op.relative_to!r} not defined yet")
        center_id = getattr(circle_def, "center", None)
        if center_id not in self._coord_floats:
            raise LoweringError(
                f"point_external: center of {op.relative_to!r} not in coord table"
            )
        cx, cy = self._coord_floats[center_id]
        # Radius: an authored radius (number or expression), or the distance to
        # the `through` point for a center-and-point circle.
        what = f"point_external '{op.id}': radius of {op.relative_to!r}"
        raw_r = getattr(circle_def, "radius", None)
        through = getattr(circle_def, "through", None)
        if raw_r is not None:
            r = self._num(raw_r, what)
        elif through in self._coord_floats:
            tx, ty = self._coord_floats[through]
            r = math.hypot(tx - cx, ty - cy)
        else:
            raise LoweringError(
                f"point_external: cannot resolve radius of {op.relative_to!r} numerically"
            )
        if op.distance_ratio < 1:
            import warnings
            warnings.warn(
                f"point_external '{op.id}': distance_ratio {op.distance_ratio} puts the "
                f"point inside the circle {op.relative_to!r}; use a ratio of at least 1 "
                "for a point on or outside it",
                UserWarning,
                stacklevel=2,
            )
        # Parse direction: numeric degrees or named cardinal
        _DIRECTIONS = {"right": 0.0, "left": 180.0, "above": 90.0, "below": 270.0}
        if isinstance(op.direction, str):
            angle_deg = _DIRECTIONS[op.direction]  # Literal["left","right","above","below"] guaranteed
        else:
            angle_deg = float(op.direction)        # already a float
        angle_rad = math.radians(angle_deg)
        dist = float(op.distance_ratio) * r
        px = round(cx + dist * math.cos(angle_rad), 10)
        py = round(cy + dist * math.sin(angle_rad), 10)
        self._defs.append(PointFixed(id=op.id, x=px, y=py))
        self._point_ids.append(op.id)
        self._coord_floats[op.id] = (px, py)
        # This point is on the line through the circle's center in the given
        # direction by construction — register that invisibly (never added
        # to _drawable) so an angle mark using it as a leg (at the center)
        # validates without a decorative segment. See checks.py's
        # _build_linear_pairs geometric fallback, which this feeds.
        self._add(LineThrough(id=f"__{op.id}_line", p=center_id, q=op.id))

    def _lower_tangent_line(self, op: TangentLineOp) -> None:
        pick = op.selector  # already a PickRule or None
        if op.from_point:
            self._add(LineTangent(id=op.id, point=op.from_point, circle=op.circle, pick=pick))
        elif op.at:
            circle_id = op.circle
            if circle_id not in self._circle_centers:
                raise LoweringError(
                    f"TangentLineOp '{op.id}': circle '{circle_id}' not found. "
                    "Define the circle before the tangent."
                )
            center_id = self._circle_centers[circle_id]
            # Tangent at point P on circle = line perpendicular to radius (center→P) at P
            radius_line_id = f"__{op.id}_radius"
            self._add(LineThrough(id=radius_line_id, p=center_id, q=op.at))
            self._add(LinePerpendicularThrough(id=op.id, through=op.at, to_line=radius_line_id))
        else:
            raise LoweringError(f"TangentLineOp '{op.id}': must specify 'from_point' or 'at'")
        self._drawable.add(op.id)

    def _lower_circle_tangent_at(self, op: CircleTangentAtOp) -> None:
        if op.circle not in self._circle_centers:
            raise LoweringError(
                f"CircleTangentAtOp '{op.id}': circle '{op.circle}' not found. "
                "Define the circle before the tangent circle."
            )
        stmt = CircleTangentAt(
            id=op.id,
            circle=op.circle,
            point=op.point,
            radius=op.radius,
            tangency=op.tangency,
        )
        self._add(stmt)
        self._drawable.add(op.id)
        # Register the new circle's derived center so a later tangent
        # construction referencing this circle by id can find its center,
        # same as any other circle-producing op.
        self._circle_centers[op.id] = DERIVED_REGISTRY.center_id(stmt)
        # Auto-generate the tangency check as a safety net, consistent with
        # other constructions' own auto-generated verification checks.
        self._checks.append(CirclesTangent(c1=op.circle, c2=op.id))

    # ------------------------------------------------------------------
    # Derived helpers
    # ------------------------------------------------------------------

    def _lower_perpendicular(self, op: PerpendicularOp) -> None:
        to_line_id = self._resolve_to_line(op.id, op.to_line)
        self._defs.append(LinePerpendicularThrough(id=op.id, through=op.through, to_line=to_line_id))
        self._drawable.add(op.id)

    def _lower_parallel(self, op: ParallelOp) -> None:
        to_line_id = self._resolve_to_line(op.id, op.to_line)
        self._defs.append(LineParallelThrough(id=op.id, through=op.through, to_line=to_line_id))
        self._drawable.add(op.id)

    def _resolve_to_line(self, op_id: str, to_line: str | list) -> str:
        """Return a line ID, emitting an implicit LineThroughOp if to_line is a point pair."""
        if isinstance(to_line, str):
            return to_line
        # [A, B] form — emit an implicit line_through
        ref_id = f"__{op_id}_ref"
        self._defs.append(LineThrough(id=ref_id, p=to_line[0], q=to_line[1]))
        return ref_id

    # ------------------------------------------------------------------
    # Composite helpers
    # ------------------------------------------------------------------

    def _lower_altitude(self, op: AltitudeOp) -> None:
        # Resolve the two base points
        if op.triangle is not None:
            if op.triangle not in self._triangle_vertices:
                raise LoweringError(
                    f"altitude: triangle {op.triangle!r} not found"
                )
            all_verts = self._triangle_vertices[op.triangle]
            base_pts = [v for v in all_verts if v != op.from_vertex]
            if len(base_pts) != 2:
                raise LoweringError(
                    f"altitude: from_vertex {op.from_vertex!r} not in triangle {op.triangle!r}"
                )
        else:
            base_pts = list(op.to_side)
        p, q = base_pts[0], base_pts[1]
        base_id = f"__{op.id}_base"
        self._defs.append(LineThrough(id=base_id, p=p, q=q))
        self._defs.append(LinePerpendicularThrough(id=op.id, through=op.from_vertex, to_line=base_id))
        self._defs.append(PointFoot(id=op.foot, source=op.from_vertex, onto=base_id))
        # Segment from vertex to foot — creates the {from_vertex, foot} linear pair so
        # mark_right_angles validation can confirm the foot lies on the altitude.
        self._defs.append(Segment(id=f"__{op.id}_seg", a=op.from_vertex, b=op.foot))
        self._point_ids.append(op.foot)
        self._drawable.add(op.id)
        # Right-angle triple: corner is foot, arms are from_vertex and one base point
        self._right_angle_triples.append((op.from_vertex, op.foot, p))
        # Auto-check perpendicularity
        self._checks.append(Perpendicular(l1=op.id, l2=base_id))

    def _lower_circumcircle(self, op: CircumcircleOp) -> None:
        # Resolve triangle: either from explicit `of` or implicit from `points`
        if op.points is not None:
            a, b, c = op.points
            tri_id = f"__{op.id}_tri"
            self._add(Triangle(id=tri_id, a=a, b=b, c=c))
            self._triangle_vertices[tri_id] = list(op.points)
            tri_ref = tri_id
        else:
            tri_ref = op.of

        verts = self._triangle_vertices.get(tri_ref)
        if verts is None:
            raise LoweringError(
                f"CircumcircleOp '{op.id}': triangle '{tri_ref}' not found. "
                "Define the triangle before the circumcircle."
            )
        self._add(PointTriangleCenter(id=op.center, tri=tri_ref, which="circumcenter"))
        self._add(CircleCenterPoint(id=op.id, center=op.center, through=verts[0]))
        self._point_ids.append(op.center)
        self._drawable.add(op.id)
        self._circle_centers[op.id] = op.center
        # Auto-generate contains checks for all three vertices
        for v in verts:
            self._checks.append(Contains(p=v, obj=op.id))

    def _lower_incircle(self, op: IncircleOp) -> None:
        # Resolve triangle: either from explicit `of` or implicit from `points`
        if op.points is not None:
            a, b, c = op.points
            tri_id = f"__{op.id}_tri"
            self._add(Triangle(id=tri_id, a=a, b=b, c=c))
            self._triangle_vertices[tri_id] = list(op.points)
            tri_ref = tri_id
        else:
            tri_ref = op.of

        if tri_ref in self._triangle_vertices:
            verts = self._triangle_vertices[tri_ref]
            a_id, b_id, c_id = verts[0], verts[1], verts[2]
            # Emit incenter
            self._defs.append(PointTriangleCenter(id=op.center, tri=tri_ref, which="incenter"))
            self._point_ids.append(op.center)
            # Compute inradius numerically from solved coordinates
            if all(v in self._coord_floats for v in [a_id, b_id, c_id]):
                ax, ay = self._coord_floats[a_id]
                bx, by = self._coord_floats[b_id]
                cx, cy = self._coord_floats[c_id]
                side_a = math.hypot(bx - cx, by - cy)  # BC (opposite A)
                side_b = math.hypot(ax - cx, ay - cy)  # AC (opposite B)
                side_c = math.hypot(ax - bx, ay - by)  # AB (opposite C)
                s = (side_a + side_b + side_c) / 2
                area = abs((bx - ax) * (cy - ay) - (cx - ax) * (by - ay)) / 2
                inradius: float | str = round(area / s, 10)
            else:
                # Fallback: Heron's formula as string expression (derived triangle)
                a, b, c = a_id, b_id, c_id
                inradius = (
                    f"sqrt((length({b},{c})+length({a},{c})+length({a},{b}))/2 - length({b},{c})) "
                    f"* sqrt((length({b},{c})+length({a},{c})+length({a},{b}))/2 - length({a},{c})) "
                    f"* sqrt((length({b},{c})+length({a},{c})+length({a},{b}))/2 - length({a},{b})) "
                    f"/ sqrt((length({b},{c})+length({a},{c})+length({a},{b}))/2)"
                )
            self._defs.append(CircleCenterRadius(id=op.id, center=op.center, radius=inradius))
            self._drawable.add(op.id)
            return

        if tri_ref in self._polygon_vertices:
            verts = self._polygon_vertices[tri_ref]
            if not all(v in self._coord_floats for v in verts):
                raise LoweringError(
                    f"IncircleOp '{op.id}': polygon '{tri_ref}' vertices don't have "
                    "resolved coordinates — define the polygon before the incircle."
                )
            coords = [self._coord_floats[v] for v in verts]
            n = len(coords)
            # Center = centroid
            cx = sum(p[0] for p in coords) / n
            cy = sum(p[1] for p in coords) / n
            # Radius = min distance from centroid to each edge
            min_dist = float("inf")
            for i in range(n):
                x1, y1 = coords[i]
                x2, y2 = coords[(i + 1) % n]
                # Distance from (cx, cy) to line through (x1,y1)-(x2,y2)
                dx, dy = x2 - x1, y2 - y1
                seg_len = math.hypot(dx, dy)
                if seg_len < 1e-12:
                    continue
                dist = abs(dx * (y1 - cy) - dy * (x1 - cx)) / seg_len
                min_dist = min(min_dist, dist)
            center_id = op.center
            self._add(PointFixed(id=center_id, x=round(cx, 10), y=round(cy, 10)))
            self._point_ids.append(center_id)
            self._coord_floats[center_id] = (round(cx, 10), round(cy, 10))
            self._defs.append(CircleCenterRadius(id=op.id, center=center_id, radius=round(min_dist, 10)))
            self._drawable.add(op.id)
            return

        available_tris = list(self._triangle_vertices)
        available_polys = list(self._polygon_vertices)
        raise LoweringError(
            f"IncircleOp '{op.id}': '{tri_ref}' is not a known triangle or polygon. "
            f"Available triangles: {available_tris}. Available polygons: {available_polys}. "
            "Define the triangle or polygon before the incircle."
        )

    def _lower_point_along(self, op: PointAlongOp) -> None:
        from_id = op.from_
        toward_id = op.toward
        if from_id == toward_id:
            raise LoweringError(
                f"point_along '{op.id}': 'from' and 'toward' are the same point ({from_id!r}) — "
                "direction is undefined. Use a different point to indicate direction."
            )
        if from_id not in self._coord_floats:
            raise LoweringError(f"point_along: from point {from_id!r} not in coord table")
        if toward_id not in self._coord_floats:
            raise LoweringError(f"point_along: toward point {toward_id!r} not in coord table")
        fx, fy = self._coord_floats[from_id]
        tx, ty = self._coord_floats[toward_id]
        dx, dy = tx - fx, ty - fy
        mag = math.hypot(dx, dy)
        if mag < 1e-12:
            raise LoweringError(f"point_along: from and toward points are coincident")
        ux, uy = dx / mag, dy / mag
        dist = self._num(op.distance, f"point_along '{op.id}' distance")
        px = round(fx + dist * ux, 10)
        py = round(fy + dist * uy, 10)
        self._defs.append(PointFixed(id=op.id, x=px, y=py))
        self._point_ids.append(op.id)
        self._coord_floats[op.id] = (px, py)
        # This point is on the infinite line through from_id/toward_id by
        # construction — register that invisibly (never added to _drawable)
        # so an angle mark using it as a leg validates without the model
        # having to separately draw a decorative segment. See checks.py's
        # _build_linear_pairs geometric fallback, which this feeds.
        self._add(LineThrough(id=f"__{op.id}_line", p=from_id, q=toward_id))

    def _num(self, raw: Any, what: str) -> float:
        """A numeric DSL field as a float. A string is an expression and is
        evaluated against the points placed so far (so ``length(A, B)`` works);
        a failure is a LoweringError naming the field."""
        if isinstance(raw, (int, float)):
            return float(raw)
        import sympy.geometry as spg
        sym = {pid: spg.Point(x, y) for pid, (x, y) in self._coord_floats.items()}
        try:
            return eval_expr(raw, {}, sym=sym)
        except ExpressionError as e:
            raise LoweringError(f"{what}: {e}") from e

    def _lower_extend_segment(self, op: ExtendSegmentOp) -> None:
        a_id, b_id = op.segment[0], op.segment[1]
        if a_id == b_id:
            raise LoweringError(
                f"extend_segment '{op.id}': both segment endpoints are the same point ({a_id!r}) — "
                "segment has zero length and no direction to extend."
            )
        beyond_id = op.beyond
        other_id = b_id if beyond_id == a_id else a_id
        if beyond_id not in self._coord_floats:
            raise LoweringError(f"extend_segment: beyond point {beyond_id!r} not in coord table")
        if other_id not in self._coord_floats:
            raise LoweringError(f"extend_segment: other endpoint {other_id!r} not in coord table")
        bx, by = self._coord_floats[beyond_id]
        ox, oy = self._coord_floats[other_id]
        dx, dy = bx - ox, by - oy
        mag = math.hypot(dx, dy)
        if mag < 1e-12:
            raise LoweringError(f"extend_segment: endpoints are coincident")
        ux, uy = dx / mag, dy / mag
        dist = self._num(op.by, f"extend_segment '{op.id}' by")
        px = round(bx + dist * ux, 10)
        py = round(by + dist * uy, 10)
        self._defs.append(PointFixed(id=op.id, x=px, y=py))
        self._point_ids.append(op.id)
        self._coord_floats[op.id] = (px, py)
        # This point is on the infinite line through the original segment's
        # endpoints by construction — register that invisibly (never added
        # to _drawable), so a chain of extensions (extend BC beyond C to D,
        # then CD beyond D to E) still validates an angle mark spanning the
        # far ends (e.g. B and E): LineThrough is unbounded, unlike a
        # Segment, so it merges every point on the line regardless of how
        # far out a later extension goes. See checks.py's _build_linear_pairs
        # geometric fallback, which this feeds.
        self._add(LineThrough(id=f"__{op.id}_line", p=other_id, q=op.id))

    def _lower_point_foot(self, op: PointFootOp) -> None:
        self._defs.append(PointFoot(id=op.id, source=op.source, onto=op.onto))
        self._point_ids.append(op.id)

    def _lower_circle_through_3(self, op: CircleThrough3Op) -> None:
        if len(op.through) != 3:
            raise LoweringError(f"circle_through_3: expected exactly 3 points, got {len(op.through)}")
        a, b, c = op.through
        if len({a, b, c}) < 3:
            raise LoweringError(
                f"circle_through_3 '{op.id}': duplicate points in through list {op.through} — "
                "all three points must be distinct."
            )
        # Triangle must precede its circumcenter in the definition DAG
        self._defs.append(Triangle(id=f"__{op.id}_tri", a=a, b=b, c=c))
        self._defs.append(PointTriangleCenter(id=op.center,
                                              tri=f"__{op.id}_tri", which="circumcenter"))
        self._defs.append(CircleCenterPoint(id=op.id, center=op.center, through=a))
        self._point_ids.append(op.center)
        self._drawable.add(op.id)
        self._circle_centers[op.id] = op.center

    def _lower_perp_bisector(self, op: PerpendicularBisectorOp) -> None:
        base_id = f"__{op.id}_base"
        self._add(LineThrough(id=base_id, p=op.of[0], q=op.of[1]))
        self._add(PointMidpoint(id=op.mid, p=op.of[0], q=op.of[1]))
        self._add(LinePerpendicularThrough(id=op.id, through=op.mid, to_line=base_id))
        self._point_ids.append(op.mid)
        if op.point_on_line:
            self._add(PointOn(id=op.point_on_line, on=op.id, how=PointOnParam(t=0.5)))
            self._point_ids.append(op.point_on_line)
        self._drawable.add(op.id)
        # Always draw the base segment unless the user already defined one
        # between those two points (to avoid a duplicate Draw op).
        p0, p1 = op.of[0], op.of[1]
        already_has_seg = any(
            isinstance(d, Segment) and {d.a, d.b} == {p0, p1}
            for d in self._defs
        )
        if not already_has_seg:
            seg_id = f"__{op.id}_seg"
            self._add(Segment(id=seg_id, a=p0, b=p1))
            # Add Draw directly — auto_draw_all skips __-prefixed IDs.
            self._renders.append(Draw(obj=seg_id))

    def _lower_median(self, op: MedianOp) -> None:
        # Resolve the two base points
        if op.triangle is not None:
            if op.triangle not in self._triangle_vertices:
                raise LoweringError(f"median: triangle {op.triangle!r} not found")
            all_verts = self._triangle_vertices[op.triangle]
            base_pts = [v for v in all_verts if v != op.from_vertex]
            if len(base_pts) != 2:
                raise LoweringError(
                    f"median: from_vertex {op.from_vertex!r} not in triangle {op.triangle!r}"
                )
        else:
            base_pts = list(op.to_side)
        p, q = base_pts[0], base_pts[1]
        mid_id = op.mid
        self._defs.append(PointMidpoint(id=mid_id, p=p, q=q))
        self._defs.append(Segment(id=op.id, a=op.from_vertex, b=mid_id))
        self._point_ids.append(mid_id)
        self._drawable.add(op.id)

    # ------------------------------------------------------------------
    # Annotation expansion
    # ------------------------------------------------------------------

    def _resolve_style(self, style: str | dict | None) -> str | None:
        """Resolve a DrawObj.style to a StyleId string suitable for RenderBase.style.

        - None → None
        - str → returned as-is (named style ref or bare TikZ color name)
        - dict → registered in self._styles under an auto-generated key, key returned
        """
        if style is None:
            return None
        if isinstance(style, str):
            return style
        self._inline_style_counter += 1
        key = f"__style_{self._inline_style_counter}"
        self._styles[key] = style
        return key

    def _resolve_angle_mark(self, mark: Any) -> tuple[str, str, str]:
        """Return (a, vertex, b) resolving at/of shorthand if used."""
        if mark.a is not None:
            return (mark.a, mark.vertex, mark.b)
        tri_id = mark.of
        if tri_id not in self._triangle_vertices:
            raise LoweringError(
                f"{mark.kind}: triangle {tri_id!r} not found — available: {list(self._triangle_vertices)}"
            )
        verts = self._triangle_vertices[tri_id]
        vertex = mark.at
        if vertex not in verts:
            raise LoweringError(
                f"{mark.kind}: vertex {vertex!r} not in triangle {tri_id!r} (vertices: {verts})"
            )
        others = [v for v in verts if v != vertex]
        return (others[0], vertex, others[1])

    def _angle_deg(self, a: str, vertex: str, b: str) -> float | None:
        """Compute unsigned angle a-vertex-b in degrees from coord_floats, or None."""
        if not all(p in self._coord_floats for p in (a, vertex, b)):
            return None
        ax, ay = self._coord_floats[a]
        vx, vy = self._coord_floats[vertex]
        bx, by = self._coord_floats[b]
        v1 = (ax - vx, ay - vy)
        v2 = (bx - vx, by - vy)
        dot = v1[0] * v2[0] + v1[1] * v2[1]
        cross = abs(v1[0] * v2[1] - v1[1] * v2[0])
        return math.degrees(math.atan2(cross, dot))

    def _candidate_angles_at(self, vertex: str, expected: float | str) -> str:
        """Return a string listing angles at vertex that match expected, for error hints."""
        target: float | None = None
        category: str | None = None
        if isinstance(expected, (int, float)):
            target = expected
        else:
            category = expected

        other_pts = [
            pid for pid in self._point_ids
            if pid != vertex and pid in self._coord_floats and not pid.startswith("__")
        ]
        matches: list[str] = []
        for i in range(len(other_pts)):
            for j in range(i + 1, len(other_pts)):
                deg = self._angle_deg(other_pts[i], vertex, other_pts[j])
                if deg is None:
                    continue
                if target is not None and abs(deg - target) <= 5.0:
                    matches.append(f"{other_pts[i]}-{vertex}-{other_pts[j]} = {deg:.1f}°")
                elif category is not None:
                    cat = "right" if abs(deg - 90) < 5 else ("acute" if deg < 90 else "obtuse")
                    if cat == category:
                        matches.append(f"{other_pts[i]}-{vertex}-{other_pts[j]} = {deg:.1f}° ({cat})")
        if not matches:
            return ""
        return " | candidates: " + ", ".join(matches)

    def _check_angle_expected(self, a: str, vertex: str, b: str, expected: Any) -> None:
        """Validate angle a-vertex-b against expected value. Raises LoweringError on mismatch."""
        angle_deg = self._angle_deg(a, vertex, b)
        if angle_deg is None:
            return  # coords not available at lowering time; defer to IR check

        if isinstance(expected, (int, float)):
            if abs(angle_deg - expected) > 5.0:
                hint = self._candidate_angles_at(vertex, expected)
                raise LoweringError(
                    f"Angle at {vertex}: expected {expected}° but "
                    f"{a}-{vertex}-{b} = {angle_deg:.1f}°{hint}"
                )
        else:
            cat = "right" if abs(angle_deg - 90) < 5 else ("acute" if angle_deg < 90 else "obtuse")
            if cat != expected:
                hint = self._candidate_angles_at(vertex, expected)
                raise LoweringError(
                    f"Angle at {vertex}: expected {expected} but "
                    f"{a}-{vertex}-{b} = {angle_deg:.1f}° ({cat}){hint}"
                )

    def _resolve_label_angle_text(self, a: str, vertex: str, b: str, label: "DSLLabelAngle") -> str:
        """Resolve a label_angle's displayed text.

        text=None: derive it from the constructed geometry (the common
        case — this is what most callers want, and it can never disagree
        with the diagram since it comes from the same computation).
        A bare numeric-degree string (e.g. "70°"), unless `given=True`, is
        validated against the constructed geometry with the same tolerance
        and hint as mark_angle's `expected` — this is what catches a
        mismatched label instead of silently rendering a wrong number (see
        the label_only bug thread: mark_angle's own `expected` was never
        rendered as text at all, so a label's text was never checked by
        anything, in any recipe, regardless of label_only).
        Anything else (algebraic labels, angle numbering, ...) passes
        through unchanged — there's no single geometric value to check it
        against.
        """
        if label.text is None:
            angle_deg = self._angle_deg(a, vertex, b)
            if angle_deg is None:
                raise LoweringError(
                    f"label_angle at {vertex}: cannot auto-derive text — "
                    f"coordinates for {a}, {vertex}, or {b} are not available"
                )
            rounded = round(angle_deg)
            if abs(angle_deg - rounded) < 0.05:
                return f"{rounded}°"
            return f"{angle_deg:.1f}°"

        if _NUMERIC_DEGREE_RE.match(label.text) and not label.given:
            expected = float(label.text.replace("°", "").strip())
            self._check_angle_expected(a, vertex, b, expected)

        return label.text

    def _apply_annotations(self, ann: DSLAnnotations, dsl_ops: list | None = None) -> None:
        import warnings

        # Copy named styles from annotations into the IR styles dict
        for name, props in ann.styles.items():
            self._styles[name] = props

        # Warn when auto_draw_all is off but no explicit draws were provided
        if not ann.auto_draw_all and not ann.draws:
            warnings.warn(
                "auto_draw_all is false but no explicit draws provided — "
                "nothing will be drawn. Did you forget to add draws?",
                UserWarning,
                stacklevel=2,
            )

        # Collect object IDs that have explicit draws so auto_draw_all can skip them
        explicit_draw_obj_ids: set[str] = {d.obj for d in ann.draws if d.obj is not None}

        # Build set of explicitly hidden op IDs (visible=False suppresses auto-draw and auto-label)
        hidden_ids: set[str] = {op.id for op in (dsl_ops or []) if not op.visible}

        if ann.auto_draw_all:
            for obj_id in self._drawable:
                if not obj_id.startswith("__"):
                    if obj_id in hidden_ids:
                        continue  # explicitly hidden — do not auto-draw
                    if obj_id in explicit_draw_obj_ids:
                        continue  # explicit draw takes precedence (preserves style)
                    self._renders.append(Draw(obj=obj_id))
            # An edge-alias segment op shows as its prism edge only when the
            # prism itself is not drawn (otherwise the edge already is).
            for alias, (edge, prism_id) in self._edge_aliases.items():
                prism_drawn = prism_id in explicit_draw_obj_ids or (
                    prism_id in self._drawable and prism_id not in hidden_ids
                )
                if alias in hidden_ids or alias in explicit_draw_obj_ids or prism_drawn:
                    continue
                self._renders.append(Draw(obj=edge))
            # Emit a single DrawPoints for all non-implicit, non-hidden points
            non_implicit = [
                pid for pid in self._point_ids
                if not pid.startswith("__") and pid not in hidden_ids
                and pid not in self._solid_origins
            ]
            if non_implicit:
                self._renders.append(DrawPoints(points=non_implicit))

        # Point ids that have an explicit label_point override — skip the
        # auto-generated label for these so the override wins cleanly.
        explicit_label_points: set[str] = {
            lbl.point for lbl in ann.labels if isinstance(lbl, DSLLabelPoint)
        }

        if ann.auto_label_points:
            for pid in self._point_ids:
                if not pid.startswith("__") and pid not in hidden_ids:
                    if pid in explicit_label_points:
                        continue
                    if pid in self._solid_origins:
                        continue
                    self._renders.append(IRLabelPoint(p=pid))

        if ann.auto_mark_right_angles:
            for triple in self._right_angle_triples:
                a, vertex, b = triple
                self._renders.append(MarkRightAngles(angles=[AnglePoints(a=a, o=vertex, b=b)]))

        angle_groups: dict[int, list[AnglePoints]] = {}
        proportional_pairs: list[list[str]] = []
        for mark in ann.marks:
            if isinstance(mark, MarkAngle):
                a, vertex, b = self._resolve_angle_mark(mark)
                if mark.expected is not None:
                    self._check_angle_expected(a, vertex, b, mark.expected)
                self._renders.append(MarkAngles(
                    angles=[AnglePoints(a=a, o=vertex, b=b)],
                    group=str(mark.group) if mark.group is not None else None,
                ))
                if mark.group is not None:
                    angle_groups.setdefault(mark.group, []).append(AnglePoints(a=a, o=vertex, b=b))
            elif isinstance(mark, MarkRightAngle):
                a, vertex, b = self._resolve_angle_mark(mark)
                self._renders.append(MarkRightAngles(
                    angles=[AnglePoints(a=a, o=vertex, b=b)],
                ))
                self._checks.append(RightAngle(
                    angle=AnglePoints(a=a, o=vertex, b=b),
                    source=f"annotation: mark_right_angle({a},{vertex},{b})",
                ))
            elif isinstance(mark, MarkEqualLengths):
                seg_ids = [self._ensure_segment(pair[0], pair[1]) for pair in mark.segments]
                group_str = str(mark.group) if mark.group is not None else None
                self._renders.append(MarkSegments(segs=seg_ids, group=group_str, ticks=mark.ticks))
                if len(seg_ids) >= 2:
                    self._checks.append(EqualLength(
                        segs=seg_ids,
                        source=f"annotation: mark_equal_lengths group={mark.group}",
                    ))
            elif isinstance(mark, MarkParallel):
                seg_ids = [self._ensure_segment(pair[0], pair[1]) for pair in mark.segments]
                # chevrons=N names the group "parallelN", which both renderers read as N chevrons;
                # otherwise `group` is only an identity and the count comes from encounter order
                if mark.chevrons is not None:
                    group_str = f"parallel{mark.chevrons}"
                else:
                    group_str = f"parallel_{mark.group}" if mark.group is not None else "parallel"
                self._renders.append(MarkSegments(segs=seg_ids, group=group_str))
                for i in range(len(seg_ids)):
                    for j in range(i + 1, len(seg_ids)):
                        self._checks.append(Parallel(
                            l1=seg_ids[i], l2=seg_ids[j],
                            source=f"annotation: mark_parallel group={mark.group}",
                        ))
            elif isinstance(mark, MarkProportional):
                seg_ids = [self._ensure_segment(pair[0], pair[1]) for pair in mark.segments]
                group_str = f"proportional_{mark.group}" if mark.group is not None else "proportional"
                self._renders.append(MarkSegments(segs=seg_ids, group=group_str, ticks=mark.ticks))
                # Collect the pair for cross-entry ratio checks below
                if len(seg_ids) >= 2:
                    proportional_pairs.append(seg_ids)
            elif isinstance(mark, MarkAnglePair):
                self._pending_angle_pairs.append(PendingAnglePair(
                    v1=mark.vertices[0],
                    v2=mark.vertices[1],
                    relation=mark.relation,
                    ray_ref_v1=mark.rays_along[0],
                    ray_ref_v2=mark.rays_along[1],
                    group=str(mark.group) if mark.group is not None else None,
                ))
            elif isinstance(mark, DSLMarkArcs):
                # Same plain stringification as mark_equal_lengths — NOT
                # mark_parallel's "parallel_N" prefixed convention — so a
                # shared group number here actually joins ir.MarkArcs into
                # ir.MarkSegments' group namespace.
                group_str = str(mark.group) if mark.group is not None else None
                self._renders.append(IRMarkArcs(arcs=list(mark.arcs), group=group_str))

        # Cross-entry proportionality: all mark_proportional entries claim the
        # same ratio.  e.g. [AB,DE], [BC,EF], [AC,DF] → AB/DE == BC/EF == AC/DF.
        if len(proportional_pairs) >= 2:
            ref = proportional_pairs[0]
            for i in range(1, len(proportional_pairs)):
                cur = proportional_pairs[i]
                self._checks.append(RatioEqual(
                    s1=ref[0], s2=ref[1],
                    s3=cur[0], s4=cur[1],
                    source="annotation: mark_proportional (constant ratio)",
                ))

        for group_id, angles in angle_groups.items():
            for i in range(len(angles)):
                for j in range(i + 1, len(angles)):
                    self._checks.append(AngleEqual(
                        a1=angles[i], a2=angles[j],
                        source=f"annotation: mark_angle group={group_id}",
                    ))

        for label in ann.labels:
            if isinstance(label, DSLLabelSegment):
                p, q = label.endpoints[0], label.endpoints[1]
                seg_id = self._ensure_segment(p, q)
                self._renders.append(IRLabelSegment(
                    seg=seg_id,
                    text=label.text,
                    pos=_POS_TO_ANGLE[label.pos],
                ))
            elif isinstance(label, DSLLabelPoint):
                self._renders.append(IRLabelPoint(
                    p=label.point,
                    text=label.text,
                    pos=label.pos,
                    show_coords=label.show_coords,
                ))
            elif isinstance(label, DSLLabelAngle):
                a, vertex, b = self._resolve_angle_mark(label)
                text = self._resolve_label_angle_text(a, vertex, b, label)
                self._renders.append(IRLabelAngle(
                    angle=AnglePoints(a=a, o=vertex, b=b),
                    text=text,
                    pos=_POS_TO_ANGLE[label.pos],
                ))
            elif isinstance(label, DSLLabelFreeText):
                self._renders.append(IRLabelFreeText(
                    text=label.text,
                    at=label.at,
                    centroid_of=label.centroid_of,
                ))
            elif isinstance(label, DSLLabelAlongArc):
                self._renders.append(IRLabelAlongArc(
                    arc=label.arc,
                    text=label.text,
                    side=label.side,
                    pos=label.pos,
                    flip=label.flip,
                ))

        # Explicit draws (with optional per-element styles)
        for draw_obj in ann.draws:
            style_key = self._resolve_style(draw_obj.style)
            if draw_obj.endpoints is not None:
                seg_id = self._ensure_segment(draw_obj.endpoints[0], draw_obj.endpoints[1])
                self._renders.append(Draw(obj=seg_id, style=style_key))
            else:
                alias = self._edge_aliases.get(draw_obj.obj)
                obj = alias[0] if alias is not None else draw_obj.obj
                self._renders.append(Draw(obj=obj, style=style_key))

    def _ensure_segment(self, p: str, q: str) -> str:
        """Return the id of a Segment def for endpoints (p, q), creating one if needed."""
        edge = self._prism_edge(p, q)
        if edge is not None:
            return edge
        for d in self._defs:
            if isinstance(d, Segment) and {d.a, d.b} == {p, q}:
                return d.id
        seg_id = f"__mark_seg_{p}_{q}"
        self._defs.append(Segment(id=seg_id, a=p, b=q))
        return seg_id

    def _prism_edge(self, p: str, q: str) -> str | None:
        """The prism's own derived edge id when p, q are the two ends of one
        edge of the same prism (corner bits differ on exactly one axis); None
        for diagonals, non-edges and corners of different prisms."""
        owner = self._prism_edge_owner(p, q)
        return owner[0] if owner is not None else None

    def _prism_edge_owner(self, p: str, q: str) -> tuple[str, str] | None:
        """(edge id, prism id) for ``_prism_edge``; None when it has none."""
        for stmt in self._prisms.values():
            edge = _prism.edge_between(stmt.id, _prism.corner_names(stmt), p, q)
            if edge is not None:
                return edge, stmt.id
        return None

    def _prune_unreferenced_edge_aliases(self) -> None:
        """Drop the Segment def of each edge-alias segment op (see
        ``_edge_aliases``) that no other definition, check or render op names:
        the prism's own edge stands for it."""
        if not self._edge_aliases:
            return
        named: set[str] = set()
        for d in self._defs:
            named |= {r for r in def_references(d) if r != d.id}
        for r in self._renders:
            named |= {oid for _, oid in render_refs(r)}
        for c in self._checks:
            named |= _string_values(c.model_dump(exclude={"kind", "level", "source"}))
        self._defs = [
            d for d in self._defs
            if not (isinstance(d, Segment) and d.id in self._edge_aliases and d.id not in named)
        ]

    # ------------------------------------------------------------------
    # Explicit checks (the document's `checks:` field)
    # ------------------------------------------------------------------

    def _lower_checks(self, dsl_checks: list) -> None:
        """Lower the document's explicit `checks:` field into ir.Check
        objects, tagged source="explicit check: ..." so a failure is
        distinguishable from a construction op's own auto-generated
        safety-net check (e.g. circle_tangent_at's CirclesTangent, appended
        directly by its own _lower_* method, never through here)."""
        for check in dsl_checks:
            if isinstance(check, CheckDistance):
                seg_id = self._ensure_segment(check.points[0], check.points[1])
                self._checks.append(DistanceEquals(
                    seg=seg_id, expected=check.expected,
                    source=f"explicit check: distance({check.points[0]},{check.points[1]})",
                ))
            elif isinstance(check, CheckParallel):
                seg1 = self._ensure_segment(check.seg1[0], check.seg1[1])
                seg2 = self._ensure_segment(check.seg2[0], check.seg2[1])
                self._checks.append(Parallel(
                    l1=seg1, l2=seg2,
                    source=f"explicit check: parallel({check.seg1},{check.seg2})",
                ))
            elif isinstance(check, CheckPerpendicular):
                seg1 = self._ensure_segment(check.seg1[0], check.seg1[1])
                seg2 = self._ensure_segment(check.seg2[0], check.seg2[1])
                self._checks.append(Perpendicular(
                    l1=seg1, l2=seg2,
                    source=f"explicit check: perpendicular({check.seg1},{check.seg2})",
                ))
            elif isinstance(check, CheckAngleEquals):
                a, vertex, b = check.points
                self._checks.append(AngleValue(
                    angle=AnglePoints(a=a, o=vertex, b=b),
                    expected_deg=check.expected,
                    source=f"explicit check: angle_equals({a},{vertex},{b})",
                ))
            elif isinstance(check, CheckCollinear):
                self._checks.append(Collinear(
                    points=list(check.points),
                    source=f"explicit check: collinear({check.points})",
                ))
            elif isinstance(check, CheckPointOnCircle):
                self._checks.append(Contains(
                    p=check.point, obj=check.circle,
                    source=f"explicit check: on_circle({check.point},{check.circle})",
                ))
            elif isinstance(check, CheckTangent):
                self._checks.append(self._build_tangent_check(check.obj1, check.obj2))
            elif isinstance(check, CheckVolume):
                self._checks.append(VolumeEquals(
                    prism=check.prism, expected=check.expected,
                    source=f"explicit check: volume({check.prism})",
                ))
            elif isinstance(check, CheckCubeCount):
                self._checks.append(CubeCountEquals(
                    stack=check.stack, expected=check.expected,
                    source=f"explicit check: cube_count({check.stack})",
                ))
            elif isinstance(check, CheckTrueLength):
                if len(check.points) != 2:
                    raise LoweringError("check 'true_length': 'points' must be exactly two corner ids")
                seg_id = self._ensure_segment(check.points[0], check.points[1])
                self._checks.append(TrueLengthEquals(
                    seg=seg_id, expected=check.expected,
                    source=f"explicit check: true_length({check.points[0]},{check.points[1]})",
                ))

    def _build_tangent_check(self, obj1: str, obj2: str) -> Check:
        """CheckTangent's obj1/obj2 carry no type tag, so disambiguate by
        circle-ness via self._circle_centers (populated for every
        circle-producing op, by id): both circles -> CirclesTangent, exactly
        one -> Tangent(line=the other, circle=that one). Order-agnostic,
        since the DSL doesn't document which of obj1/obj2 must be the
        circle."""
        obj1_is_circle = obj1 in self._circle_centers
        obj2_is_circle = obj2 in self._circle_centers
        source = f"explicit check: tangent({obj1},{obj2})"
        if obj1_is_circle and obj2_is_circle:
            return CirclesTangent(c1=obj1, c2=obj2, source=source)
        if obj1_is_circle:
            return Tangent(line=obj2, circle=obj1, source=source)
        if obj2_is_circle:
            return Tangent(line=obj1, circle=obj2, source=source)
        raise LoweringError(
            f"check 'tangent': neither {obj1!r} nor {obj2!r} is a known circle id -- "
            "a tangent check needs exactly one circle (line-circle tangency) "
            "or two circles (circle-circle tangency)"
        )

    # ------------------------------------------------------------------
    # Canvas
    # ------------------------------------------------------------------

    def _auto_canvas(self) -> Canvas:
        """Compute canvas from solved coordinate floats with 1-unit padding.

        Also accounts for circles and ellipses with numeric radii so that a
        large circle whose center is the only point in coord_floats doesn't
        produce a tiny canvas that clips most of the circle.
        """
        if not self._coord_floats and not self._extent_points:
            return Canvas()  # default
        xs = [c[0] for c in self._coord_floats.values()] + [c[0] for c in self._extent_points]
        ys = [c[1] for c in self._coord_floats.values()] + [c[1] for c in self._extent_points]
        for d in self._defs:
            if d.kind == "circle_center_radius":
                center = self._coord_floats.get(d.center)
                if center is not None:
                    try:
                        r = float(d.radius)
                        xs.extend([center[0] - r, center[0] + r])
                        ys.extend([center[1] - r, center[1] + r])
                    except (TypeError, ValueError):
                        pass
            elif d.kind == "circle_center_point":
                center = self._coord_floats.get(d.center)
                through = self._coord_floats.get(d.through)
                if center is not None and through is not None:
                    r = ((center[0] - through[0]) ** 2 + (center[1] - through[1]) ** 2) ** 0.5
                    xs.extend([center[0] - r, center[0] + r])
                    ys.extend([center[1] - r, center[1] + r])
            elif d.kind == "ellipse_center_axes":
                center = self._coord_floats.get(d.center)
                if center is not None:
                    try:
                        a = float(d.hradius)
                        b = float(d.vradius)
                        xs.extend([center[0] - a, center[0] + a])
                        ys.extend([center[1] - b, center[1] + b])
                    except (TypeError, ValueError):
                        pass
        pad = 1.0
        return Canvas(
            xmin=round(min(xs) - pad, 1),
            xmax=round(max(xs) + pad, 1),
            ymin=round(min(ys) - pad, 1),
            ymax=round(max(ys) + pad, 1),
        )

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _add(self, stmt: DefStmt) -> None:
        ghost = self._ghosts.pop(stmt.id, None)
        if ghost is not None:   # an op that names its own output point (`mid`, `center`) supersedes the guessed origin
            self._defs.remove(ghost)
            self._point_ids.remove(stmt.id)   # the op that defined it lists it again, once
        for d in self._defs:
            if d.id == stmt.id:
                if d == stmt:   # the same definition said twice (a `mid` naming an existing midpoint): harmless
                    return
                raise LoweringError(f"'{stmt.id}' is defined twice")
        self._defs.append(stmt)
        # A registered kind that spans more than its points (a solid) records
        # the points the auto canvas must contain (registry canvas_extent).
        self._extent_points.extend(DERIVED_REGISTRY.canvas_extent(stmt, self._origin_xy))


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def lower_to_ir(dsl: RecipeDSL) -> DiagramIR:
    """Compile RecipeDSL to DiagramIR.

    Args:
        dsl: A validated RecipeDSL object.

    Returns:
        DiagramIR ready for compile_defs() -> run_checks() -> ir_to_tikz().

    Raises:
        LoweringError: If the DSL cannot be lowered (e.g., undefined reference).
    """
    return _Lowerer().lower(dsl)
