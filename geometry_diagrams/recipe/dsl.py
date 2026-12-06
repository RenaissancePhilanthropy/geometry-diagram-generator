# recipe/dsl.py
"""RecipeDSL Pydantic schema — the high-level geometry DSL.

LLMs generate RecipeDSL JSON; the lowering pass compiles it to DiagramIR.
IDs starting with '__' are reserved for lowering intermediates and are
rejected at parse time.
"""
from __future__ import annotations

from typing import Annotated, Any, Literal, Optional, Union
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from ..ir.ir import PickRule


# ---------------------------------------------------------------------------
# Shared validators
# ---------------------------------------------------------------------------

def _reject_reserved_id(id_: str) -> str:
    if id_.startswith("__"):
        raise ValueError(f"IDs starting with '__' are reserved for lowering intermediates; got {id_!r}")
    return id_


# ---------------------------------------------------------------------------
# Base
# ---------------------------------------------------------------------------

class DSLOpBase(BaseModel):
    model_config = ConfigDict(extra="forbid")
    op: str
    id: str
    visible: bool = True  # set False to suppress from auto_draw_all

    @field_validator("id")
    @classmethod
    def id_not_reserved(cls, v: str) -> str:
        return _reject_reserved_id(v)


# ---------------------------------------------------------------------------
# Foundation ops
# ---------------------------------------------------------------------------

class TriangleOp(DSLOpBase):
    """Triangle defined by side lengths and/or angles.

    ``vertices``: exactly 3 vertex names for this triangle, e.g. ["D","E","F"].

    ``spec`` keys use THIS triangle's own vertex letters (never fixed A/B/C
    slots): ``side_XY`` or ``side_YX`` for a side length (either letter order
    is accepted — they name the same segment; provide each edge only once),
    ``angle_X`` for the angle at vertex X in degrees, ``right_angle_at: "X"``
    naming the vertex with a right angle (takes priority over angle
    constraints). Provide any combination that uniquely determines the
    triangle:

    Supported forms:
        SSS:       side_XY, side_YZ, side_ZX
        SAS:       two sides + included angle (e.g. side_XY, angle_Y, side_YZ)
        ASA/AAS:   two angles + one side
        right_at:  right_angle_at + at least 2 other constraints
    """
    op: Literal["triangle"] = "triangle"
    vertices: list[str]  # exactly 3 names for the vertices
    spec: dict[str, float | str] = Field(
        default_factory=dict,
        description=(
            "Side/angle constraints keyed by THIS triangle's own vertex letters: "
            'side_XY (or side_YX) for a side length, angle_X for an angle in '
            'degrees, right_angle_at: "X" naming the vertex with the right angle.'
        ),
    )
    center: Optional[list[float]] = None

    @field_validator("vertices")
    @classmethod
    def _three_distinct_vertices(cls, v: list[str]) -> list[str]:
        if len(v) != 3:
            raise ValueError(f"TriangleOp requires exactly 3 vertices, got {len(v)}")
        if len(set(v)) != 3:
            raise ValueError(f"TriangleOp vertices must be distinct, got {v}")
        return v

    @model_validator(mode="after")
    def _validate_and_normalize_spec(self) -> "TriangleOp":
        """Parse spec's real-vertex-letter keys against this triangle's own
        vertices (rather than fixed positional A/B/C slots — see the bug
        thread that led here: a triangle whose vertices happen to be a
        permutation of "A"/"B"/"C" made positional and real-vertex-letter
        keys indistinguishable from the key string alone, causing both
        silent data corruption and silent misinterpretation). Every key is
        checked against this triangle's actual vertices, either letter order
        is accepted for a side, and the sufficiency/defaulting logic (SSS/
        SAS/ASA/AAS counting, equilateral/AAA/3-4-5 defaults) runs on the
        parsed real-vertex-keyed constraints."""
        v0, v1, v2 = self.vertices
        pairs = [(v0, v1), (v1, v2), (v2, v0)]
        if not self.spec:
            # A triangle over already-placed points takes their positions;
            # lowering decides whether an empty spec is legal.
            return self
        sides: dict[frozenset, float] = {}
        angles: dict[str, float] = {}
        right_angle_at: Optional[str] = None

        for key, value in self.spec.items():
            matched_edge = None
            for a, b in pairs:
                if key in (f"side_{a}{b}", f"side_{b}{a}"):
                    matched_edge = frozenset((a, b))
                    break
            if matched_edge is not None:
                if matched_edge in sides:
                    a, b = tuple(matched_edge)
                    raise ValueError(
                        f"Triangle '{self.id}': side between {a} and {b} given twice "
                        f"(both letter orderings) — provide it once."
                    )
                if not isinstance(value, (int, float)):
                    raise ValueError(f"Triangle '{self.id}': {key} must be a number, got {value!r}")
                sides[matched_edge] = float(value)
                continue
            if key.startswith("angle_"):
                vertex = key[len("angle_"):]
                if vertex not in self.vertices:
                    raise ValueError(
                        f"Triangle '{self.id}': angle_{vertex} — {vertex!r} is not one of "
                        f"this triangle's vertices {self.vertices}"
                    )
                if not isinstance(value, (int, float)):
                    raise ValueError(f"Triangle '{self.id}': {key} must be a number, got {value!r}")
                angles[vertex] = float(value)
                continue
            if key == "right_angle_at":
                if value not in self.vertices:
                    raise ValueError(
                        f"Triangle '{self.id}': right_angle_at={value!r} is not one of "
                        f"this triangle's vertices {self.vertices}"
                    )
                right_angle_at = value
                continue
            raise ValueError(
                f"Triangle '{self.id}': unknown spec key {key!r}. Valid keys for vertices "
                f"{self.vertices}: side_{v0}{v1} (or side_{v1}{v0}), "
                f"side_{v1}{v2} (or side_{v2}{v1}), side_{v2}{v0} (or side_{v0}{v2}), "
                f"angle_{v0}, angle_{v1}, angle_{v2}, right_angle_at."
            )

        n_sides, n_angles = len(sides), len(angles)
        if right_angle_at is not None:
            if n_sides + n_angles == 0:
                # "a right triangle at B" with nothing else specified — no
                # shape or scale was ever requested, so default to a classic
                # 3-4-5 right triangle (legs adjacent to the right angle).
                other = [v for v in self.vertices if v != right_angle_at]
                sides[frozenset((right_angle_at, other[0]))] = 3.0
                sides[frozenset((right_angle_at, other[1]))] = 4.0
            elif n_sides + n_angles + 1 < 3:
                raise ValueError(
                    f"Triangle '{self.id}': right_angle_at triangle needs at least 2 "
                    f"additional constraints (sides and/or angles)"
                )
        else:
            total = n_sides + n_angles
            # equilateral shortcut: one side + at most one angle, and any given
            # angle is 60° — the other two angles default to 60° rather than
            # requiring them to be spelled out.
            if n_sides == 1 and total < 3 and all(a == 60 for a in angles.values()):
                for v in self.vertices:
                    angles.setdefault(v, 60.0)
            # AAA shortcut: two or three angles given and no side at all — a
            # bare "draw a triangle" request has no scale to honor, so default
            # one side to a standard length rather than rejecting the shape.
            elif n_sides == 0 and n_angles >= 2:
                sides[frozenset((v0, v1))] = 4.0
            elif total < 3:
                raise ValueError(
                    f"Triangle '{self.id}' needs at least 3 constraints, got {total}. "
                    f"Supported: SSS, SAS, ASA, AAS, or right_angle_at+2."
                )
            elif n_sides == 0:
                raise ValueError(
                    f"Triangle '{self.id}': at least one side length is required "
                    f"(AAA is underdetermined — infinitely many similar triangles)"
                )

        normalized: dict[str, float | str] = {}
        for a, b in pairs:
            edge = frozenset((a, b))
            if edge in sides:
                normalized[f"side_{a}{b}"] = sides[edge]
        for v in self.vertices:
            if v in angles:
                normalized[f"angle_{v}"] = angles[v]
        if right_angle_at is not None:
            normalized["right_angle_at"] = right_angle_at
        self.spec = normalized
        return self


class CircleOp(DSLOpBase):
    """Circle from center + radius or center + through-point."""
    op: Literal["circle"] = "circle"
    center: str
    radius: Optional[Union[int, float, str]] = None
    through: Optional[str] = None

    @model_validator(mode="after")
    def radius_or_through(self) -> "CircleOp":
        if self.radius is None and self.through is None:
            raise ValueError("CircleOp requires either 'radius' or 'through'")
        return self


class EllipseOp(DSLOpBase):
    """Axis-aligned oval (non-circular ellipse).  Exactly one form must be specified:

    - center_axes: {center, hradius, vradius}
    - bbox:        {bbox: [corner1_id, corner2_id]}
    - foci:        {foci: [focus1_id, focus2_id], major_axis: 2a}
                   or {foci: [...], through: point_id}
    - eccentricity:{center, semi_major, eccentricity, orientation}

    "oval" is the canonical op name; "ellipse" is accepted as a deprecated
    alias (models tend to reach for it out of raw-SVG habit, which invites
    <ellipse cx cy> muscle memory — i.e. treating it as circle-drawing
    shorthand — even though a plain circle should use the 'circle' op).
    """
    op: Literal["oval", "ellipse"] = "oval"
    # center_axes form
    center: Optional[str] = None
    hradius: Optional[Union[int, float, str]] = None
    vradius: Optional[Union[int, float, str]] = None
    # bbox form
    bbox: Optional[list[str]] = None          # [corner1_id, corner2_id]
    # foci form
    foci: Optional[list[str]] = None          # [focus1_id, focus2_id]
    major_axis: Optional[Union[int, float, str]] = None   # total length 2a
    through: Optional[str] = None             # point on ellipse (foci form only)
    # eccentricity form
    semi_major: Optional[Union[int, float, str]] = None
    eccentricity: Optional[Union[int, float, str]] = None
    orientation: Optional[Literal["horizontal", "vertical"]] = None

    @model_validator(mode="after")
    def _exactly_one_form(self) -> "EllipseOp":
        if self.center is not None and self.id == self.center:
            raise ValueError(
                f"'{self.op}' op '{self.id}' names itself as its own center — "
                "'id' must be a NEW name for the shape being created, not the id of "
                "the center point. Did you mean a plain circle centered at "
                f"'{self.center}'? Use {{op:'circle', id:'<new_id>', "
                f"center:'{self.center}', radius:<r>}} instead."
            )
        center_axes = self.center is not None and self.hradius is not None and self.vradius is not None
        bbox = self.bbox is not None
        foci = self.foci is not None and (self.major_axis is not None or self.through is not None)
        ecc = (self.center is not None and self.semi_major is not None and self.eccentricity is not None)
        forms = [center_axes, bbox, foci, ecc]
        if forms.count(True) != 1:
            raise ValueError(
                f"'{self.op}' op '{self.id}' requires exactly one form: "
                "center_axes ({center, hradius, vradius}), "
                "bbox ({bbox:[c1,c2]}), "
                "foci ({foci:[f1,f2], major_axis or through}), "
                "or eccentricity ({center, semi_major, eccentricity}). "
                f"Got: center_axes={center_axes}, bbox={bbox}, foci={foci}, eccentricity={ecc}. "
                "If you actually wanted a plain circle, use the 'circle' op instead "
                "({op, id, center, radius} or {op, id, center, through}), or "
                "'circumcircle'/'incircle' for a circle tied to a triangle — 'oval' is "
                "only for non-circular ovals. If this shape isn't needed at all, remove "
                "the op entirely."
            )
        if bbox and (self.bbox is None or len(self.bbox) != 2):
            raise ValueError("EllipseOp bbox must be a list of exactly 2 point IDs")
        if foci and (self.foci is None or len(self.foci) != 2):
            raise ValueError("EllipseOp foci must be a list of exactly 2 point IDs")
        return self


class PolygonOp(DSLOpBase):
    """Polygon from existing named vertices."""
    op: Literal["polygon"] = "polygon"
    vertices: list[str]  # 3 or more


class PointOp(DSLOpBase):
    """Explicit point with coordinates (grid mode)."""
    op: Literal["point"] = "point"
    coords: list[float]  # [x, y]


class PointExternalOp(DSLOpBase):
    """Point outside a circle at a given direction and distance ratio."""
    op: Literal["point_external"] = "point_external"
    relative_to: str   # circle id
    direction: Union[Literal["left", "right", "above", "below"], float]  # Cardinals or numeric angle in degrees
    distance_ratio: float  # multiple of radius


class CanvasOp(DSLOpBase):
    """Set canvas bounds (maps to DiagramIR.canvas, not a def statement)."""
    op: Literal["canvas"] = "canvas"
    x_range: list[float]  # [xmin, xmax]
    y_range: list[float]  # [ymin, ymax]
    grid: bool = False
    axes: bool = False
    # Styling passthroughs to ir.Canvas. None means "use the IR default".
    show_ticks: bool = False
    show_tick_labels: bool = False
    show_axis_labels: bool = False
    grid_step: Optional[float] = Field(default=None, gt=0)
    tick_step: Optional[float] = Field(default=None, gt=0)
    x_tick_step: Optional[float] = Field(default=None, gt=0)
    y_tick_step: Optional[float] = Field(default=None, gt=0)
    x_grid_step: Optional[float] = Field(default=None, gt=0)
    y_grid_step: Optional[float] = Field(default=None, gt=0)
    aspect: Optional[float] = Field(default=None, gt=0, allow_inf_nan=False)


# ---------------------------------------------------------------------------
# Derived ops (IR passthroughs)
# ---------------------------------------------------------------------------

class MidpointOp(DSLOpBase):
    op: Literal["midpoint"] = "midpoint"
    of: list[str]  # exactly [P, Q]


class IntersectionOp(DSLOpBase):
    op: Literal["intersection"] = "intersection"
    of: list[str]  # exactly [obj1, obj2]
    selector: Optional[PickRule] = None


class PerpendicularOp(DSLOpBase):
    op: Literal["perpendicular"] = "perpendicular"
    to_line: Union[str, list[str]]  # line id OR [A, B] point pair (avoids forced LineThroughOp)
    through: str


class ParallelOp(DSLOpBase):
    op: Literal["parallel"] = "parallel"
    to_line: Union[str, list[str]]  # line id OR [A, B] point pair
    through: str


class LineThroughOp(DSLOpBase):
    op: Literal["line_through"] = "line_through"
    points: list[str]  # exactly [A, B]


class SegmentOp(DSLOpBase):
    op: Literal["segment"] = "segment"
    endpoints: list[str]  # exactly [A, B]


class RayOp(DSLOpBase):
    op: Literal["ray"] = "ray"
    from_: str = Field(alias="from")
    through: str
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class ReflectionOp(DSLOpBase):
    op: Literal["reflection"] = "reflection"
    point: str    # source
    over: str     # axis (line id or point id)


class RotationOp(DSLOpBase):
    op: Literal["rotation"] = "rotation"
    point: str    # source
    center: str
    angle: Union[int, float, str]  # degrees; lowering converts to radians


class PointOnSegmentOp(DSLOpBase):
    op: Literal["point_on_segment"] = "point_on_segment"
    segment: list[str]  # [A, B]
    ratio: Optional[Union[float, str]] = None  # 0–1 or "m:n"


class TangentLineOp(DSLOpBase):
    op: Literal["tangent_line"] = "tangent_line"
    circle: str
    at: Optional[str] = None          # point on the circle → tangent at that point
    from_point: Optional[str] = None  # external point → tangent lines from there
    selector: Optional[PickRule] = None

    @model_validator(mode="after")
    def _validate_exactly_one_point(self) -> "TangentLineOp":
        if (self.at is None) == (self.from_point is None):
            raise ValueError("tangent_line requires exactly one of 'at' or 'from_point'")
        return self


class CircleTangentAtOp(DSLOpBase):
    """New circle of `radius`, tangent to `circle` at boundary point `point`.

    ``tangency="external"``: the new circle sits outside `circle`, touching
    from opposite sides. ``tangency="internal"``: the new circle sits on the
    same side (nested inside or enclosing `circle`, depending on `radius`).
    See ``ir.CircleTangentAt`` for the full geometric definition.
    """
    op: Literal["circle_tangent_at"] = "circle_tangent_at"
    circle: str  # reference circle id
    point: str   # tangency point; must already lie on `circle`
    radius: Union[int, float, str]
    tangency: Literal["external", "internal"] = "external"


# ---------------------------------------------------------------------------
# Composite ops
# ---------------------------------------------------------------------------

class AltitudeOp(DSLOpBase):
    """Altitude from vertex to opposite side.

    id resolves to the altitude *line* (the perpendicular).
    foot is a separately-named point on the base.

    Preferred: specify `triangle` (triangle id) — lowering infers the opposite side.
    Fallback: specify `to_side` ([P, Q]) — explicit base points for non-triangle cases.
    """
    op: Literal["altitude"] = "altitude"
    from_vertex: str
    triangle: Optional[str] = None    # preferred: triangle id; lowering infers opposite side
    to_side: Optional[list[str]] = None  # explicit 2-point base, for non-triangle cases
    foot: str

    @model_validator(mode="after")
    def _validate_base(self) -> "AltitudeOp":
        if self.triangle is None and self.to_side is None:
            raise ValueError("altitude requires either 'triangle' or 'to_side'")
        if self.triangle is not None and self.to_side is not None:
            raise ValueError("altitude: specify 'triangle' or 'to_side', not both")
        return self


class CircumcircleOp(DSLOpBase):
    """Circumscribed circle of a triangle or three points.

    Specify exactly one of:
      - ``of``: a triangle ID (existing form)
      - ``points``: exactly 3 point IDs
    """
    op: Literal["circumcircle"] = "circumcircle"
    of: Optional[str] = None        # triangle id
    points: Optional[list[str]] = None  # OR exactly 3 point IDs
    center: str                     # name for circumcenter point

    @model_validator(mode="after")
    def _of_xor_points(self) -> "CircumcircleOp":
        if not self.of and not self.points:
            raise ValueError("CircumcircleOp requires 'of' (triangle) or 'points' (3 points)")
        if self.of and self.points:
            raise ValueError("CircumcircleOp: specify 'of' or 'points', not both")
        if self.points is not None and len(self.points) != 3:
            raise ValueError(f"'points' must have exactly 3 point IDs, got {len(self.points)}")
        return self


class IncircleOp(DSLOpBase):
    """Inscribed circle of a triangle or three points.

    Specify exactly one of:
      - ``of``: a triangle ID (existing form)
      - ``points``: exactly 3 point IDs
    """
    op: Literal["incircle"] = "incircle"
    of: Optional[str] = None
    points: Optional[list[str]] = None
    center: str

    @model_validator(mode="after")
    def _of_xor_points(self) -> "IncircleOp":
        if not self.of and not self.points:
            raise ValueError("IncircleOp requires 'of' (triangle) or 'points' (3 points)")
        if self.of and self.points:
            raise ValueError("IncircleOp: specify 'of' or 'points', not both")
        if self.points is not None and len(self.points) != 3:
            raise ValueError(f"'points' must have exactly 3 point IDs, got {len(self.points)}")
        return self


class PerpendicularBisectorOp(DSLOpBase):
    """Perpendicular bisector of a segment."""
    op: Literal["perpendicular_bisector"] = "perpendicular_bisector"
    of: list[str]   # [P, Q]
    mid: str        # name for midpoint
    point_on_line: Optional[str] = None  # optional named point on the bisector line (useful for mark_right_angle)


class AngleBisectorOp(DSLOpBase):
    """Angle bisector line at a vertex."""
    op: Literal["angle_bisector"] = "angle_bisector"
    vertex: str
    ray1_toward: str
    ray2_toward: str


class CentroidOp(DSLOpBase):
    """Centroid of a triangle."""
    op: Literal["centroid"] = "centroid"
    of: str  # triangle id


class MedianOp(DSLOpBase):
    """Median from vertex to midpoint of opposite side.

    Preferred: specify `triangle` (triangle id) — lowering infers the opposite side.
    Fallback: specify `to_side` ([P, Q]) — explicit base points for non-triangle cases.
    """
    op: Literal["median"] = "median"
    from_vertex: str
    triangle: Optional[str] = None    # preferred: triangle id
    to_side: Optional[list[str]] = None  # explicit 2-point base
    mid: str

    @model_validator(mode="after")
    def _validate_base(self) -> "MedianOp":
        if self.triangle is None and self.to_side is None:
            raise ValueError("median requires either 'triangle' or 'to_side'")
        if self.triangle is not None and self.to_side is not None:
            raise ValueError("median: specify 'triangle' or 'to_side', not both")
        return self


class PolygonExteriorOp(DSLOpBase):
    """Regular polygon on exterior of an edge (e.g., square on segment)."""
    op: Literal["polygon_exterior"] = "polygon_exterior"
    base: list[str]   # [P, Q] — edge
    ref_point: str    # polygon placed on opposite side from this point
    n: int            # number of sides (3=equilateral triangle, 4=square)
    vertices: list[str] = Field(default_factory=list)  # names for computed vertices (v2..v_{n-1}); omitted entries get auto-names {id}_v{k}


class RegularPolygonOp(DSLOpBase):
    """Regular polygon computed from center, radius, and start angle.

    Lowering emits N point_fixed defs (named by `vertices`) then a polygon def.
    Set star=True to connect every 2nd vertex (star polygon, e.g. pentagram {5/2}).
    Requires an odd number of vertices >= 5.
    """
    op: Literal["regular_polygon"] = "regular_polygon"
    center: str
    radius: Union[int, float, str]
    start_angle: Union[int, float, str] = 0  # degrees; 0 = first vertex at rightmost
    vertices: list[str]  # exactly N names, one per vertex
    star: bool = False  # True → connect every 2nd vertex (star polygon)

    @model_validator(mode="after")
    def _check_star_valid(self) -> "RegularPolygonOp":
        if self.star:
            n = len(self.vertices)
            if n < 5 or n % 2 == 0:
                raise ValueError(
                    f"star=True requires an odd number of vertices >= 5 (got {n})"
                )
        return self


class PointAlongOp(DSLOpBase):
    """Point at a given distance along a line from a reference point.

    Lowering computes the unit vector from `from_` toward `toward`,
    then places the result at from_ + distance * unit_vector.
    """
    op: Literal["point_along"] = "point_along"
    on: str                        # line/segment/ray id (for context; may be unused in lowering)
    from_: str = Field(alias="from")
    distance: Union[int, float, str]
    toward: str                    # named point indicating direction of travel
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class ExtendSegmentOp(DSLOpBase):
    """Point beyond a specified endpoint of a segment by a given extra distance.

    Lowering emits a PointFixed computed beyond `beyond` in the direction away from
    the other endpoint.
    """
    op: Literal["extend_segment"] = "extend_segment"
    segment: list[str]              # [A, B]
    beyond: str                     # which endpoint to extend beyond (must be A or B)
    by: Union[int, float, str]      # extra distance beyond that endpoint


class PointFootOp(DSLOpBase):
    """Foot of perpendicular from a point onto a line.

    Projects `source` onto `onto` without constructing a named altitude line.
    Equivalent to IR's `point_foot` directly.
    """
    op: Literal["point_foot"] = "point_foot"
    source: str   # the point to project
    onto: str     # line/segment id


class CircleThrough3Op(DSLOpBase):
    """Circumcircle through three arbitrary points (not necessarily a named triangle)."""
    op: Literal["circle_through_3"] = "circle_through_3"
    through: list[str]  # exactly 3 point IDs
    center: str         # name for the circumcenter point


class RectangleOp(DSLOpBase):
    """Axis-aligned rectangle with labeled side lengths.

    ``vertices`` lists the 4 corner names in perimeter order (AB and BC are
    adjacent sides), e.g. ["P","Q","R","S"]. Default layout (rotation=0):
    first top-left, second top-right, third bottom-right, fourth bottom-left.

    ``spec`` keys use THIS rectangle's own vertex letters (never fixed
    A/B/C/D slots): ``side_XY`` or ``side_YX`` for the length of the side
    between vertices X and Y (either letter order accepted — they name the
    same segment). Provide at least two ADJACENT side lengths (opposite
    sides, e.g. the two long sides, are not sufficient — they don't fix the
    rectangle's other dimension).

    ``rotation`` (optional, degrees CCW, default 0).
    ``center`` (optional): [x, y] override for the rectangle centroid; default (2, 2).
    """
    op: Literal["rectangle"] = "rectangle"
    vertices: list[str]
    spec: dict[str, float] = Field(
        default_factory=dict,
        description=(
            "Side-length constraints keyed by THIS rectangle's own vertex "
            "letters: side_XY (or side_YX). Provide at least two adjacent sides."
        ),
    )
    rotation: float = 0.0  # degrees CCW
    center: Optional[list[float]] = None

    @field_validator("vertices")
    @classmethod
    def _four_vertices(cls, v: list[str]) -> list[str]:
        if len(v) != 4:
            raise ValueError(f"RectangleOp requires exactly 4 vertices, got {len(v)}")
        if len(set(v)) != 4:
            raise ValueError(f"RectangleOp vertices must be distinct, got {v}")
        return v

    @model_validator(mode="after")
    def _validate_and_normalize_spec(self) -> "RectangleOp":
        v0, v1, v2, v3 = self.vertices
        pairs = [(v0, v1), (v1, v2), (v2, v3), (v3, v0)]
        if not self.spec:
            # A rectangle over already-placed points takes their positions;
            # lowering decides whether an empty spec is legal.
            return self
        sides: dict[frozenset, float] = {}

        for key, value in self.spec.items():
            matched_edge = None
            for a, b in pairs:
                if key in (f"side_{a}{b}", f"side_{b}{a}"):
                    matched_edge = frozenset((a, b))
                    break
            if matched_edge is None:
                raise ValueError(
                    f"Rectangle '{self.id}': unknown spec key {key!r}. Valid keys for "
                    f"vertices {self.vertices}: side_{v0}{v1} (or side_{v1}{v0}), "
                    f"side_{v1}{v2} (or side_{v2}{v1}), side_{v2}{v3} (or side_{v3}{v2}), "
                    f"side_{v3}{v0} (or side_{v0}{v3})."
                )
            if matched_edge in sides:
                a, b = tuple(matched_edge)
                raise ValueError(
                    f"Rectangle '{self.id}': side between {a} and {b} given twice "
                    f"(both letter orderings) — provide it once."
                )
            sides[matched_edge] = float(value)

        if len(sides) < 2:
            raise ValueError(
                f"Rectangle '{self.id}' needs at least 2 side lengths. "
                f"Provide two adjacent sides, e.g. side_{v0}{v1} and side_{v1}{v2}."
            )
        adjacent_pairs = [
            (frozenset((v0, v1)), frozenset((v1, v2))),
            (frozenset((v1, v2)), frozenset((v2, v3))),
            (frozenset((v2, v3)), frozenset((v3, v0))),
            (frozenset((v3, v0)), frozenset((v0, v1))),
        ]
        given = set(sides.keys())
        if not any(e1 in given and e2 in given for e1, e2 in adjacent_pairs):
            raise ValueError(
                f"Rectangle '{self.id}' needs two adjacent side lengths (sharing a "
                f"vertex). Opposite sides given are not sufficient."
            )

        normalized: dict[str, float] = {}
        for a, b in pairs:
            edge = frozenset((a, b))
            if edge in sides:
                normalized[f"side_{a}{b}"] = sides[edge]
        self.spec = normalized
        return self


class PolygonFromSidesOp(DSLOpBase):
    """Polygon constructed from given consecutive side lengths.

    Vertices are placed to form the maximum-area polygon.
    side_lengths[i] = distance from vertices[i] to vertices[(i+1) % N].
    """
    op: Literal["polygon_from_sides"] = "polygon_from_sides"
    vertices: list[str]
    side_lengths: list[float]
    center: Optional[list[float]] = None

    @model_validator(mode="after")
    def _check_lengths_match(self) -> "PolygonFromSidesOp":
        if len(self.vertices) != len(self.side_lengths):
            raise ValueError(
                f"polygon_from_sides: len(vertices)={len(self.vertices)} "
                f"must equal len(side_lengths)={len(self.side_lengths)}"
            )
        if len(self.vertices) < 3:
            raise ValueError(
                f"polygon_from_sides requires at least 3 vertices, got {len(self.vertices)}"
            )
        return self


class PolygonFromAnglesAndSidesOp(DSLOpBase):
    """Polygon constructed from consecutive side lengths AND interior angles.

    Uses turtle-graphics placement: vertex[0] at origin, heading east, walking
    each side and turning left by the exterior angle at each successive vertex.

    side_lengths[i] = distance from vertices[i] to vertices[(i+1) % N].
    angles[i] = interior angle (degrees) at vertices[i].

    angles may have N or N-1 entries:
      N entries: validated to sum to (N-2)*180.
      N-1 entries: the last angle is inferred from the sum constraint.
    More than N or fewer than N-1 angles is an error.
    """
    op: Literal["polygon_from_angles_and_sides"] = "polygon_from_angles_and_sides"
    vertices: list[str]
    side_lengths: list[float]
    angles: list[float]
    center: Optional[list[float]] = None
    rotation: float = 0.0   # degrees CCW, standalone mode only
    base: Optional[list[str]] = None       # [P, Q] — anchors vertices[0] and vertices[1]
    ref_point: Optional[str] = None        # required when base is set

    @model_validator(mode="after")
    def _check_counts_match(self) -> "PolygonFromAnglesAndSidesOp":
        n = len(self.vertices)
        if n < 3:
            raise ValueError(
                f"polygon_from_angles_and_sides requires at least 3 vertices, got {n}"
            )

        # side_lengths count check
        ns = len(self.side_lengths)
        if self.base is not None:
            # Edge-anchored: N-1 (base edge omitted) or N (base edge included for validation)
            if ns < n - 1 or ns > n:
                raise ValueError(
                    f"polygon_from_angles_and_sides with base: len(side_lengths)={ns} "
                    f"must be N-1={n-1} (omit base edge) or N={n} (include for validation)"
                )
        else:
            # Standalone: N (all sides given) or N-1 (last side inferred from closure)
            if ns < n - 1 or ns > n:
                raise ValueError(
                    f"polygon_from_angles_and_sides: len(side_lengths)={ns} "
                    f"must be N={n} or N-1={n - 1} (last side inferred from closure)"
                )

        # angles count check (N-1 or N, both modes)
        na = len(self.angles)
        if na > n:
            raise ValueError(
                f"polygon_from_angles_and_sides: len(angles)={na} exceeds "
                f"len(vertices)={n}; provide at most N angles"
            )
        if na < n - 1:
            raise ValueError(
                f"polygon_from_angles_and_sides: len(angles)={na} is too few for "
                f"{n} vertices; provide N-1 (last inferred) or N angles"
            )

        # base / ref_point rules
        if self.base is not None:
            if len(self.base) != 2:
                raise ValueError("polygon_from_angles_and_sides: base must be a list of exactly 2 point ids")
            if self.ref_point is None:
                raise ValueError("polygon_from_angles_and_sides: ref_point is required when base is set")
            if self.center is not None:
                raise ValueError("polygon_from_angles_and_sides: center and base are mutually exclusive")
            if self.rotation != 0.0:
                raise ValueError("polygon_from_angles_and_sides: rotation and base are mutually exclusive")
            if len(self.vertices) >= 2 and (self.vertices[0] != self.base[0] or self.vertices[1] != self.base[1]):
                raise ValueError(
                    f"polygon_from_angles_and_sides: vertices[0:2]={self.vertices[:2]} "
                    f"must equal base={self.base}"
                )
        else:
            if self.ref_point is not None:
                raise ValueError("polygon_from_angles_and_sides: ref_point requires base to be set")

        return self


class ArcOp(DSLOpBase):
    """Circular arc from ``start`` CCW to the ray through ``end``.

    Radius = |center − start|.  The arc sweeps counter-clockwise starting at
    ``start`` until it reaches the ray from ``center`` through ``end``.
    ``end`` need not lie on the circle; only its direction from ``center`` is
    used.  For a full-circle sweep, use a ``circle`` op instead.

    Example (quarter-arc of the unit circle from the +x axis to the +y axis):
      {op: "arc", id: "arc1", center: "O", start: "A", end: "B"}
    """
    op: Literal["arc"] = "arc"
    center: str
    start: str
    end: str
    reflex: bool = False


class SectorOp(DSLOpBase):
    """A closed, fillable circular sector (pie slice).

    The sector region is bounded by two radii (center→start and center→end)
    and the arc between them.  Use Fill to shade it; use Draw to stroke the
    outline (both radii + arc).

    ``center``, ``start``, and ``end`` must all be defined point IDs.
    The radius is inferred as distance(center, start) — ensure start and end
    lie on the same circle.

    ``reflex=True`` selects the major sector (>180°); default is the minor.

    Example:
      {op: "sector", id: "sec1", center: "O", start: "A", end: "B"}
      {op: "fill", id: "shade", obj: "sec1", style: {"fill": "cyan!20"}, opacity: 0.4}
    """
    op: Literal["sector"] = "sector"
    center: str
    start: str
    end: str
    reflex: bool = False


class RegularSectorsOp(DSLOpBase):
    """Divide a circle into N equal sectors and emit all as Sector defs.

    Generates N spoke-endpoint points (``{id}__r0`` … ``{id}__r{N-1}``) and
    N sector defs (``{id}__0`` … ``{id}__{N-1}``), all drawable by default.

    ``center``: ID of the center point (must have known coordinates at lower time).
    ``radius``: numeric radius of the circle.
    ``n``: number of equal sectors.
    ``start_angle``: angle in degrees of the first spoke (default 0 = east).

    Example — 6 equal sectors, center O, radius 3:
      {op: "regular_sectors", id: "pie", center: "O", radius: 3, n: 6}
    Then fill individual sectors:
      {op: "fill", id: "f0", obj: "pie__0", style: {"fill": "red"}, opacity: 0.4}
    Or draw all at once with auto_draw_all (sectors are in _drawable).
    """
    op: Literal["regular_sectors"] = "regular_sectors"
    center: str
    radius: float
    n: int
    start_angle: float = 0.0


class FillOp(DSLOpBase):
    """Fill a closed shape, optionally punching holes with the even-odd rule.

    ``obj``: the outer closed shape to fill (polygon, circle, triangle id).
    ``holes``: list of shape IDs that cut transparent regions from ``obj``.
    ``opacity``: fill opacity (0.0–1.0).
    ``style``: named style key or inline style dict (same as DrawObj).

    Example (shade ring between circle and quadrilateral):
      {op: "fill", id: "shade", obj: "circ", holes: ["quad"], opacity: 0.3}
    """
    op: Literal["fill"] = "fill"
    obj: str
    holes: list[str] = Field(default_factory=list)
    opacity: float = 1.0
    style: Optional[Union[str, dict[str, Any]]] = None


class PrismOp(DSLOpBase):
    """Rectangular prism (box) drawn as a parallel projection; lowers to the IR
    ``rectangular_prism`` definition (solids feature group).

    ``origin`` is the front-bottom-left corner (an existing point id);
    ``length`` runs along the front bottom edge, ``width`` along the right
    bottom edge, ``height`` is vertical. See the IR definition for the derived
    corner/edge/face ids.
    """
    op: Literal["prism"] = "prism"
    origin: str
    length: Union[int, float, str]
    width: Union[int, float, str]
    height: Union[int, float, str]
    unit_cubes: bool = False
    vertex_names: Optional[list[str]] = None
    view: Literal["isometric", "oblique"] = "oblique"
    depth_angle: Optional[Union[int, float]] = None
    depth_scale: Optional[Union[int, float]] = None
    side: Literal["right", "left"] = "right"
    # Verbatim label text for each dimension / the base area; lowered to the
    # IR fields of the same name (an empty string is rejected).
    length_label: Optional[str] = Field(default=None, min_length=1)
    width_label: Optional[str] = Field(default=None, min_length=1)
    height_label: Optional[str] = Field(default=None, min_length=1)
    base_area_label: Optional[str] = Field(default=None, min_length=1)


class StackOp(DSLOpBase):
    """Irregular stack of unit cubes drawn as a parallel projection; lowers to
    the IR ``block_stack`` definition (solids feature group).

    ``origin`` is the front-bottom-left corner (an existing point id), like the
    prism's. Give exactly one of ``heights`` (``heights[z][x]``: rows front to
    back, columns left to right) and ``cubes`` (``[x, y, z]`` triples, only for
    shapes a height map cannot express). View fields are the prism's.
    """
    op: Literal["stack"] = "stack"
    origin: str
    heights: Optional[list[list[Union[int, float]]]] = None
    cubes: Optional[list[list[Union[int, float]]]] = None
    view: Literal["isometric", "oblique"] = "oblique"
    depth_angle: Optional[Union[int, float]] = None
    depth_scale: Optional[Union[int, float]] = None
    side: Literal["right", "left"] = "right"
    front_color: Optional[str] = None
    side_color: Optional[str] = None
    top_color: Optional[str] = None
    # Verbatim label for the total, lowered to the IR field (empty is rejected).
    count_label: Optional[str] = Field(default=None, min_length=1)


# ---------------------------------------------------------------------------
# DSLOp discriminated union
# ---------------------------------------------------------------------------

DSLOp = Annotated[
    Union[
        # Foundation
        TriangleOp, CircleOp, EllipseOp, PolygonOp, PointOp, PointExternalOp, CanvasOp,
        # Derived
        MidpointOp, IntersectionOp, PerpendicularOp, ParallelOp,
        LineThroughOp, SegmentOp, RayOp, ReflectionOp, RotationOp,
        PointOnSegmentOp, TangentLineOp, CircleTangentAtOp, PointFootOp, CircleThrough3Op,
        # Composite
        AltitudeOp, CircumcircleOp, IncircleOp, PerpendicularBisectorOp,
        AngleBisectorOp, CentroidOp, MedianOp, PolygonExteriorOp,
        # Foundation (continued)
        RegularPolygonOp, RectangleOp, PolygonFromSidesOp, PolygonFromAnglesAndSidesOp, ArcOp, SectorOp, RegularSectorsOp,
        # Derived (continued)
        PointAlongOp, ExtendSegmentOp,
        # Solids (feature group "solids")
        PrismOp, StackOp,
        # Render-only
        FillOp,
    ],
    Field(discriminator="op")
]


# ---------------------------------------------------------------------------
# Annotation models (typed; LLM errors caught at parse time)
# ---------------------------------------------------------------------------

class MarkAngle(BaseModel):
    """Mark an angle arc at `vertex` between rays toward `a` and `b`."""
    model_config = ConfigDict(extra="forbid")
    kind: Literal["mark_angle"] = "mark_angle"
    a: Optional[str] = None
    vertex: Optional[str] = None
    b: Optional[str] = None
    at: Optional[str] = None  # vertex name within triangle (shorthand)
    of: Optional[str] = None  # triangle id (shorthand)
    group: Optional[int] = None  # tick-group for equal-angle marking
    expected: Optional[Union[float, Literal["acute", "right", "obtuse"]]] = None

    @model_validator(mode="after")
    def _check_form(self) -> "MarkAngle":
        has_explicit = all(v is not None for v in [self.a, self.vertex, self.b])
        has_shorthand = self.at is not None and self.of is not None
        if has_explicit == has_shorthand:
            raise ValueError(
                "mark_angle: specify exactly one of (a, vertex, b) or (at, of)"
            )
        return self


class MarkRightAngle(BaseModel):
    """Mark a right-angle square at `vertex`."""
    model_config = ConfigDict(extra="forbid")
    kind: Literal["mark_right_angle"] = "mark_right_angle"
    a: Optional[str] = None
    vertex: Optional[str] = None
    b: Optional[str] = None
    at: Optional[str] = None  # vertex name within triangle (shorthand)
    of: Optional[str] = None  # triangle id (shorthand)

    @model_validator(mode="after")
    def _check_form(self) -> "MarkRightAngle":
        has_explicit = all(v is not None for v in [self.a, self.vertex, self.b])
        has_shorthand = self.at is not None and self.of is not None
        if has_explicit == has_shorthand:
            raise ValueError(
                "mark_right_angle: specify exactly one of (a, vertex, b) or (at, of)"
            )
        return self


def _mark_count(value: Optional[int], name: str) -> Optional[int]:
    if value is not None and (isinstance(value, bool) or not isinstance(value, int) or value < 1):
        raise ValueError(f"{name} must be an integer >= 1, got {value!r}")
    return value


class MarkEqualLengths(BaseModel):
    """Mark equal-length tick marks on a group of segments. `group` only says which segments
    share a mark; `ticks=N` draws exactly N ticks (use it when the request states a count)."""
    model_config = ConfigDict(extra="forbid")
    kind: Literal["mark_equal_lengths"] = "mark_equal_lengths"
    segments: list[list[str]]   # [[A,B],[C,D], ...]
    group: Optional[int] = None
    ticks: Optional[int] = None

    @field_validator("ticks", mode="before")
    @classmethod
    def _ticks_positive(cls, v):
        return _mark_count(v, "ticks")


class MarkParallel(BaseModel):
    """Mark parallel arrow marks on a group of segments. `group` only says which segments share a
    mark; `chevrons=N` draws exactly N chevrons (use it when the request says single, double, ...)."""
    model_config = ConfigDict(extra="forbid")
    kind: Literal["mark_parallel"] = "mark_parallel"
    segments: list[list[str]]
    group: Optional[int] = None
    chevrons: Optional[int] = None

    @field_validator("chevrons", mode="before")
    @classmethod
    def _chevrons_positive(cls, v):
        return _mark_count(v, "chevrons")


class MarkProportional(BaseModel):
    """Mark proportional-length tick marks on groups of corresponding segments.

    Use instead of mark_equal_lengths when segments are proportional but not
    equal (e.g. corresponding sides of similar triangles).  Each inner list is
    a pair [P, Q] of endpoints.  The lowerer verifies that the ratio between
    consecutive pairs is constant.
    """
    model_config = ConfigDict(extra="forbid")
    kind: Literal["mark_proportional"] = "mark_proportional"
    segments: list[list[str]]   # [[A,B],[D,E], ...] — corresponding segments
    group: Optional[int] = None
    ticks: Optional[int] = None

    @field_validator("ticks", mode="before")
    @classmethod
    def _ticks_positive(cls, v):
        return _mark_count(v, "ticks")


class MarkAnglePair(BaseModel):
    """Mark two angles related by a named geometric relation between two vertices
    (e.g. two lines cut by a transversal, or a triangle side acting as a
    transversal to a line through the opposite vertex).

    Unlike `mark_angle`, the LLM does NOT pick which specific rays realize the
    relation — it names the two vertices and, at each vertex, any ONE point on
    the "other" line through that vertex (`rays_along`). The lowerer defers
    picking the correct ray direction to a resolver that runs once real
    coordinates are known, because that choice requires a "which side of the
    transversal" spatial judgment that LLMs get wrong very consistently even
    when told the answer explicitly.

    `co_interior` (consecutive/same-side interior angles) is deliberately not
    supported here — those angles are supplementary, not equal, and need
    different check semantics than the equal-angle group mechanism this uses.
    """
    model_config = ConfigDict(extra="forbid")
    kind: Literal["mark_angle_pair"] = "mark_angle_pair"
    relation: Literal["corresponding", "alternate_interior", "alternate_exterior"]
    vertices: list[str]     # exactly 2 point ids: [v1, v2]
    rays_along: list[str]   # exactly 2 point ids: any point on the "other" line at v1, then at v2
    group: Optional[int] = None

    @model_validator(mode="after")
    def _check_shape(self) -> "MarkAnglePair":
        if len(self.vertices) != 2:
            raise ValueError("mark_angle_pair: 'vertices' must have exactly 2 point ids")
        if len(self.rays_along) != 2:
            raise ValueError("mark_angle_pair: 'rays_along' must have exactly 2 point ids")
        return self


class LabelSegment(BaseModel):
    """Place a text label at the midpoint of a segment."""
    model_config = ConfigDict(extra="forbid")
    kind: Literal["label_segment"] = "label_segment"
    endpoints: list[str]  # [A, B]
    text: str
    pos: Literal[
        "auto", "above", "below", "left", "right",
        "above left", "above right", "below left", "below right",
    ] = "auto"


class LabelPoint(BaseModel):
    """Place/override the label text at a point.

    When a point already has an auto-generated label (auto_label_points=true),
    a matching label_point entry overrides its text and/or position.  Omit
    ``text`` to keep the point id but change only ``pos``.

    Set ``show_coords=True`` to append the point's compiled (x, y) coordinates
    to the label text.  Useful for coordinate geometry problems.
    """
    model_config = ConfigDict(extra="forbid")
    kind: Literal["label_point"] = "label_point"
    point: str
    text: Optional[str] = None  # None → use point id
    pos: Literal[
        "auto", "above", "below", "left", "right",
        "above left", "above right", "below left", "below right",
    ] = "auto"
    show_coords: bool = False


class LabelAngle(BaseModel):
    """Place a text label inside the angle at ``vertex`` between rays to ``a`` and ``b``.

    Accepts the same explicit/shorthand forms as ``mark_angle``:
      - explicit: a, vertex, b
      - shorthand: at (vertex within triangle), of (triangle id)
    Pair with a ``mark_angle`` entry in ``annotations.marks`` if you also want
    the arc to be drawn.

    ``text``: omit it (leave ``None``) to auto-derive the label from the
    constructed geometry, e.g. "72°" — this is the default and the
    recommended choice whenever the label is just this angle's measure.
    Give an explicit numeric-degree string (e.g. "70°") to additionally
    VALIDATE it against the constructed geometry (same 5° tolerance as
    ``mark_angle``'s ``expected``) — set ``given=True`` to skip that
    validation when the label is a problem's stated value that isn't
    expected to reproduce exactly (e.g. a rounded or approximate given).
    Any other text (an algebraic label like "x°"/"2x", angle numbering like
    "1"/"2", or any string without a degree sign) is never validated and
    passes through unchanged, since there's no single geometric value to
    check it against.
    """
    model_config = ConfigDict(extra="forbid")
    kind: Literal["label_angle"] = "label_angle"
    a: Optional[str] = None
    vertex: Optional[str] = None
    b: Optional[str] = None
    at: Optional[str] = None  # vertex name within triangle (shorthand)
    of: Optional[str] = None  # triangle id (shorthand)
    text: Optional[str] = None  # None -> derive the measure from constructed geometry
    given: bool = False  # True -> a numeric-degree text is a stated given; skip validation
    pos: Literal[
        "auto", "above", "below", "left", "right",
        "above left", "above right", "below left", "below right",
    ] = "auto"

    @model_validator(mode="after")
    def _check_form(self) -> "LabelAngle":
        has_explicit = all(v is not None for v in [self.a, self.vertex, self.b])
        has_shorthand = self.at is not None and self.of is not None
        if has_explicit == has_shorthand:
            raise ValueError(
                "label_angle: specify exactly one of (a, vertex, b) or (at, of)"
            )
        return self


class MarkArcs(BaseModel):
    """Mark congruence tick marks across one or more already-defined arcs.

    Mirrors ``mark_equal_lengths`` field-for-field, but on arcs instead of
    segments, and SHARES ITS `group` NAMESPACE the same plain way (a bare
    stringified group number, NOT the "parallel_N"-style prefixed
    convention ``mark_parallel``/``mark_proportional`` use) — this is what
    lets a segment marked equal via ``mark_equal_lengths`` and an arc marked
    equal via ``mark_arcs`` in the same group actually render the same tick
    count. ``arcs`` names one or more already-defined ``arc`` or ``sector``
    ids; for a sector the ticks land on its curved edge only.
    """
    model_config = ConfigDict(extra="forbid")
    kind: Literal["mark_arcs"] = "mark_arcs"
    arcs: list[str]   # already-defined arc/sector ids
    group: Optional[int] = None


AnnotationMark = Annotated[
    Union[MarkAngle, MarkRightAngle, MarkEqualLengths, MarkParallel, MarkProportional, MarkAnglePair, MarkArcs],
    Field(discriminator="kind")
]


# ---------------------------------------------------------------------------
# DSL checks (typed; validated at parse time; lowered by _Lowerer._lower_checks())
# ---------------------------------------------------------------------------

class CheckDistance(BaseModel):
    """Assert distance between two points equals expected."""
    model_config = ConfigDict(extra="forbid")
    check: Literal["distance"] = "distance"
    points: list[str]   # [A, B]
    expected: float


class CheckParallel(BaseModel):
    """Assert two segments are parallel."""
    model_config = ConfigDict(extra="forbid")
    check: Literal["parallel"] = "parallel"
    seg1: list[str]     # [A, B]
    seg2: list[str]     # [C, D]


class CheckPerpendicular(BaseModel):
    """Assert two segments are perpendicular."""
    model_config = ConfigDict(extra="forbid")
    check: Literal["perpendicular"] = "perpendicular"
    seg1: list[str]
    seg2: list[str]


class CheckAngleEquals(BaseModel):
    """Assert angle at vertex (a–vertex–b) equals expected degrees."""
    model_config = ConfigDict(extra="forbid")
    check: Literal["angle_equals"] = "angle_equals"
    points: list[str]   # [a, vertex, b]
    expected: float     # degrees


class CheckCollinear(BaseModel):
    """Assert 3+ points are collinear."""
    model_config = ConfigDict(extra="forbid")
    check: Literal["collinear"] = "collinear"
    points: list[str]   # 3 or more point IDs


class CheckPointOnCircle(BaseModel):
    """Assert a point lies on a circle."""
    model_config = ConfigDict(extra="forbid")
    check: Literal["on_circle"] = "on_circle"
    point: str
    circle: str


class CheckTangent(BaseModel):
    """Assert two objects are tangent."""
    model_config = ConfigDict(extra="forbid")
    check: Literal["tangent"] = "tangent"
    obj1: str
    obj2: str


class CheckVolume(BaseModel):
    """Assert a prism's true volume (length x width x height) equals expected."""
    model_config = ConfigDict(extra="forbid")
    check: Literal["volume"] = "volume"
    prism: str
    expected: float


class CheckTrueLength(BaseModel):
    """Assert the true 3D length of the segment joining two corners of one
    prism (edge, face diagonal or space diagonal) equals expected."""
    model_config = ConfigDict(extra="forbid")
    check: Literal["true_length"] = "true_length"
    points: list[str]   # [corner, corner] of the same prism
    expected: float


class CheckCubeCount(BaseModel):
    """Assert a block stack's total cube count equals expected."""
    model_config = ConfigDict(extra="forbid")
    check: Literal["cube_count"] = "cube_count"
    stack: str
    expected: int


DSLCheck = Annotated[
    Union[
        CheckDistance, CheckParallel, CheckPerpendicular,
        CheckAngleEquals, CheckCollinear, CheckPointOnCircle,
        CheckTangent, CheckVolume, CheckTrueLength, CheckCubeCount,
    ],
    Field(discriminator="check"),
]

class LabelFreeText(BaseModel):
    """Place arbitrary text at explicit coordinates or at a polygon/triangle centroid.

    Use ``at`` for explicit placement or ``centroid_of`` to automatically
    place the label at the geometric centroid of a named polygon or triangle.
    ``text`` supports LaTeX notation: ``^{2}`` (superscript), ``_{n}`` (subscript),
    ``\\pi``, ``\\sqrt{3}``, etc.

    Examples::

        {"kind": "label_free_text", "text": "S_1", "centroid_of": "poly1"}
        {"kind": "label_free_text", "text": "s^{2} = r^{2} + h^{2}", "at": [3.0, 1.5]}
    """
    model_config = ConfigDict(extra="forbid")
    kind: Literal["label_free_text"] = "label_free_text"
    text: str
    at: Optional[list[float]] = None
    centroid_of: Optional[str] = None

    @model_validator(mode="after")
    def _check_exactly_one(self) -> "LabelFreeText":
        has_at = self.at is not None
        has_cof = self.centroid_of is not None
        if has_at == has_cof:
            raise ValueError(
                "label_free_text: specify exactly one of 'at' or 'centroid_of'"
            )
        return self


class LabelAlongArc(BaseModel):
    """Text laid out along an already-defined circular arc, one rotated
    glyph at a time — distinct from ``label_segment``'s existing arc
    handling, which places a single upright label near the arc's midpoint.

    Close-to-pure field passthrough to ``ir.LabelAlongArc``: ``side``,
    ``pos``, and ``flip`` carry the same defaults the render op itself
    already has. ``arc`` names an already-defined ``arc`` or ``sector`` id;
    for a sector the text follows its curved edge only.

    Examples::

        {"kind": "label_along_arc", "arc": "arc1", "text": "60 degrees"}
        {"kind": "label_along_arc", "arc": "arc1", "text": "R", "side": "inside", "pos": 0.25}
    """
    model_config = ConfigDict(extra="forbid")
    kind: Literal["label_along_arc"] = "label_along_arc"
    arc: str
    text: str
    side: Literal["outside", "inside"] = "outside"
    pos: float = 0.5
    flip: Optional[bool] = None


AnnotationLabel = Annotated[
    Union[LabelSegment, LabelPoint, LabelAngle, LabelFreeText, LabelAlongArc],
    Field(discriminator="kind")
]


class DrawObj(BaseModel):
    """Explicit draw directive for a single element.

    Use ``obj`` to reference an existing construction ID (triangle, segment, etc.)
    or ``endpoints`` as a vertex-pair shorthand — the lowerer auto-creates the
    segment def via ``_ensure_segment``.

    ``style`` accepts:
    - a string: a named key into ``annotations.styles``, or a bare color such as
      ``"red"``, ``"#9ec5ea"``, ``"rgb(158, 197, 234)"``, ``"hsv(210, 0.5, 0.8)"``
      or ``"blue!30"`` (see ``render_util.parse_color``).
    - a dict: inline TikZ style properties, e.g. ``{"color": "red", "thick": True}``.
      The lowerer registers these in ``DiagramIR.styles`` under an auto-generated key.
    """
    model_config = ConfigDict(extra="forbid")
    obj: Optional[str] = None
    endpoints: Optional[list[str]] = None
    style: Optional[Union[str, dict[str, Any]]] = None

    @model_validator(mode="after")
    def _exactly_one_target(self) -> "DrawObj":
        if self.obj is None and self.endpoints is None:
            raise ValueError("DrawObj requires either 'obj' or 'endpoints'")
        if self.obj is not None and self.endpoints is not None:
            raise ValueError("DrawObj: specify 'obj' or 'endpoints', not both")
        return self


# ---------------------------------------------------------------------------
# Annotations
# ---------------------------------------------------------------------------

class DSLAnnotations(BaseModel):
    model_config = ConfigDict(extra="allow")  # allow extra annotation keys for future use
    auto_draw_all: bool = True
    auto_label_points: bool = True
    auto_mark_right_angles: bool = False
    draws: list[DrawObj] = Field(default_factory=list)
    marks: list[AnnotationMark] = Field(default_factory=list)
    labels: list[AnnotationLabel] = Field(default_factory=list)
    styles: dict[str, Any] = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# Top-level RecipeDSL
# ---------------------------------------------------------------------------

class RecipeDSL(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Literal["abstract", "grid", "mixed"] = "abstract"
    construction: list[DSLOp]
    annotations: DSLAnnotations = Field(default_factory=DSLAnnotations)
    checks: list[DSLCheck] = Field(default_factory=list)
    # Lowered by _Lowerer._lower_checks(), tagged source="explicit check: ..."
    # so a failure is distinguishable from a construction op's own
    # auto-generated safety-net check (e.g. circle_tangent_at's
    # CirclesTangent).

    @model_validator(mode="before")
    @classmethod
    def check_reserved_ids(cls, data: Any) -> Any:
        """Reject any construction op whose id starts with '__', or that references
        a '__'-prefixed ID in its 'of' field (e.g. intersection targets)."""
        construction = data.get("construction", [])
        for op in construction:
            if not isinstance(op, dict):
                continue
            id_ = op.get("id", "")
            if isinstance(id_, str) and id_.startswith("__"):
                raise ValueError(
                    f"IDs starting with '__' are reserved for lowering intermediates; got {id_!r}"
                )
            # Also check reference fields that take object IDs
            of_ = op.get("of")
            if isinstance(of_, list):
                for ref in of_:
                    if isinstance(ref, str) and ref.startswith("__"):
                        raise ValueError(
                            f"Op '{id_}': reference {ref!r} in 'of' starts with '__', "
                            "which is reserved. Use the actual op id (without '__')."
                        )
        return data


# ---------------------------------------------------------------------------
# Feature gating (recipe level)
# ---------------------------------------------------------------------------

# DSL op / check discriminator -> feature group. The recipe strategy binds its
# schema statically, so these stay visible to the model with the group off; the
# rejection below (run before lowering) is the gate, with the IR-level
# ``require_features`` on the lowered diagram as the backstop.
OP_FEATURES: dict[str, str] = {"prism": "solids", "stack": "solids"}
CHECK_FEATURES: dict[str, str] = {
    "volume": "solids", "true_length": "solids", "cube_count": "solids",
}


def reject_disabled_ops(dsl: "RecipeDSL", enabled: "frozenset[str] | set[str]") -> None:
    """Raise FeatureNotEnabledError naming the first op or check whose feature
    group is not in ``enabled``. Pure; call before lowering."""
    from ..features import FeatureNotEnabledError

    def _fail(what: str, name: str, ident: str, group: str) -> None:
        raise FeatureNotEnabledError(
            f"Recipe {what} {name!r} ({ident}) belongs to the {group!r} feature group; that "
            f"group is not enabled. Do not use the {name!r} {what}: build the diagram without "
            f"it. (To allow it, enable the group with GEOMETRY_FEATURES={group} or "
            f"GeometryConfig(features=frozenset({{{group!r}}})).)"
        )

    for op in dsl.construction:
        group = OP_FEATURES.get(getattr(op, "op", ""))
        if group and group not in enabled:
            _fail("op", op.op, f"id {op.id!r}", group)
    for check in dsl.checks:
        group = CHECK_FEATURES.get(getattr(check, "check", ""))
        if group and group not in enabled:
            _fail("check", check.check, "in 'checks'", group)
