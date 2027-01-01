from __future__ import annotations

from typing import Annotated, Dict, List, Literal, Optional, Union
import math
from pydantic import BaseModel, Field, ConfigDict, PrivateAttr, model_validator

# -----------------------
# IDs
# -----------------------

PointId = str
LineId = str
SegmentId = str
RayId = str
CircleId = str
EllipseId = str
TriangleId = str
PolygonId = str
StyleId = str
ObjId = str  # compiler resolves actual type (line/segment/ray/circle/triangle/polygon)


# -----------------------
# Params / Canvas
# -----------------------

class Params(BaseModel):
    model_config = ConfigDict(extra="forbid")
    assign: Dict[str, Union[int, float, str]] = Field(default_factory=dict)


class Canvas(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["cartesian"] = "cartesian"
    xmin: float = -5
    xmax: float = 5
    ymin: float = -5
    ymax: float = 5
    grid: bool = False
    grid_step: float = 1.0
    axes: bool = False
    tick_step: float = 1.0
    show_ticks: bool = False
    show_tick_labels: bool = False
    show_axis_labels: bool = False
    clip: bool = True
    # Optional per-axis overrides of grid_step/tick_step, for axes labeled in
    # different units (e.g. x by 5, y by 50). None means "use the shared field".
    x_tick_step: Optional[float] = Field(default=None, gt=0)
    y_tick_step: Optional[float] = Field(default=None, gt=0)
    x_grid_step: Optional[float] = Field(default=None, gt=0)
    y_grid_step: Optional[float] = Field(default=None, gt=0)
    # Visual length of one y unit relative to one x unit (matplotlib's set_aspect
    # convention). None draws equal units. Use it when the axes are labeled in
    # different units (x by 5, y by 50): for a plane x 0..40, y 0..450 drawn roughly
    # square, aspect ~ 40/450 ~ 0.09. Circles and arcs then draw as ellipses.
    aspect: Optional[float] = Field(default=None, gt=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def _check_aspect_box_ratio(self) -> "Canvas":
        if self.aspect is not None and self.xmax > self.xmin and self.ymax > self.ymin:
            ratio = (self.ymax - self.ymin) * self.aspect / (self.xmax - self.xmin)
            if not (1 / 20 <= ratio <= 20):
                raise ValueError(
                    f"canvas aspect={self.aspect} draws the plot box {ratio:.3g}:1 (height:width); "
                    f"keep it between 1:20 and 20:1 -- aspect is (visual y-unit length)/(visual x-unit length), "
                    f"so for a roughly square plot use about (xmax-xmin)/(ymax-ymin)"
                )
        return self

    def tick_steps(self) -> tuple[float, float]:
        """(x, y) tick spacing, each axis falling back to the shared tick_step."""
        shared = self.tick_step if self.tick_step > 0 else 1.0
        return (self.x_tick_step or shared, self.y_tick_step or shared)

    def grid_steps(self) -> tuple[float, float]:
        """(x, y) grid spacing, each axis falling back to the shared grid_step."""
        shared = self.grid_step if self.grid_step > 0 else 1.0
        return (self.x_grid_step or shared, self.y_grid_step or shared)


class PointOnMethod(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: str


class PointOnRandom(PointOnMethod):
    kind: Literal["random"] = "random"


class PointOnParam(PointOnMethod):
    kind: Literal["param"] = "param"
    # For lines/segments/rays: parameter along object; compiler decides mapping
    # For circles/ellipses: parameter interpreted as angle in radians by convention
    # For arcs/sectors (circular or elliptical): fraction of the drawn sweep,
    #   0 = start, 1 = end; outside [0, 1] continues along the full circle/
    #   ellipse past the end points (like a segment's t > 1)
    # A string is an expression evaluated like other numeric fields (pi, sqrt,
    # params, length()/radius()/angle() of earlier definitions).
    t: Union[float, str]



# -----------------------
# Spatial constraints for PointOnIntent
# -----------------------

class SpatialConstraintBase(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: str


class SameSideConstraint(SpatialConstraintBase):
    """Point must be on the same side of the given line as ref."""
    kind: Literal["same_side"] = "same_side"
    line: List[PointId]  # exactly 2 point IDs defining the line
    ref: PointId


class NotNearConstraint(SpatialConstraintBase):
    """Point must be at least min_dist away from the given reference point."""
    kind: Literal["not_near"] = "not_near"
    point: PointId
    min_dist: float = 0.5


class ArcBetweenConstraint(SpatialConstraintBase):
    """For circles: point must be on the arc from from_point to to_point (CCW).

    `from_point`/`to_point` are points on the circle's boundary; the sampled
    point is restricted to the counter-clockwise sweep between them (endpoints
    included), not to whichever of the two arcs is shorter."""
    kind: Literal["arc_between"] = "arc_between"
    from_point: PointId
    to_point: PointId


SpatialConstraint = Annotated[
    Union[SameSideConstraint, NotNearConstraint, ArcBetweenConstraint],
    Field(discriminator="kind")
]


class PointOnIntent(PointOnMethod):
    """Constraint-based placement: compiler samples until all constraints are satisfied."""
    kind: Literal["intent"] = "intent"
    constraints: List[SpatialConstraint]


PointOnHow = Annotated[Union[PointOnRandom, PointOnParam, PointOnIntent], Field(discriminator="kind")]


# -----------------------
# Angle specs
# -----------------------

class AnglePoints(BaseModel):
    """Classic (a, o, b) point triple: angle at o, from ray oa to ray ob."""
    model_config = ConfigDict(extra="forbid")
    a: PointId
    o: PointId
    b: PointId


# AngleSpec is just AnglePoints; kept as alias for forward-compatible field annotations
AngleSpec = AnglePoints


# -----------------------
# Picking / disambiguation
# -----------------------

class PickBase(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: str


class PickIndex(PickBase):
    kind: Literal["index"] = "index"
    k: int = 0


class PickOnObject(PickBase):
    """
    Choose the candidate point that lies on `obj` (segment/ray/line/circle),
    using SymPy .contains when available.
    """
    kind: Literal["on_object"] = "on_object"
    obj: ObjId


class PickClosestTo(PickBase):
    kind: Literal["closest_to"] = "closest_to"
    p: PointId


class PickSameSide(PickBase):
    kind: Literal["same_side"] = "same_side"
    line: List[PointId]  # oriented line through (a,b), expects exactly 2 elements
    ref_point: PointId


class PickInsideTriangle(PickBase):
    kind: Literal["inside_triangle"] = "inside_triangle"
    tri: TriangleId


class PickBetween(PickBase):
    """Candidate lies strictly between points a and b (on segment AB)."""
    kind: Literal["between"] = "between"
    a: PointId
    b: PointId


class PickBeyond(PickBase):
    """Candidate is on the far side of past_point from from_point."""
    kind: Literal["beyond"] = "beyond"
    from_point: PointId
    past_point: PointId


class PickInterior(PickBase):
    """Candidate lies inside the given polygon."""
    kind: Literal["interior"] = "interior"
    polygon: PolygonId


class PickExterior(PickBase):
    """Candidate lies outside the given polygon."""
    kind: Literal["exterior"] = "exterior"
    polygon: PolygonId


class PickOppositeSide(PickBase):
    """Candidate is on the opposite side of the directed line from ref_point."""
    kind: Literal["opposite_side"] = "opposite_side"
    line_through: List[PointId]  # exactly 2 elements
    ref_point: PointId


class PickUpperOfLine(PickBase):
    """Candidate is above the directed line A→B (positive cross-product side)."""
    kind: Literal["upper_of_line"] = "upper_of_line"
    a: PointId
    b: PointId


class PickLowerOfLine(PickBase):
    """Candidate is below the directed line A→B (negative cross-product side)."""
    kind: Literal["lower_of_line"] = "lower_of_line"
    a: PointId
    b: PointId


class PickChain(PickBase):
    """Apply rules as sequential filters; each rule narrows the candidate set."""
    kind: Literal["chain"] = "chain"
    rules: List["PickRule"]  # forward reference resolved by model_rebuild() below


PickRule = Annotated[
    Union[
        PickIndex, PickOnObject, PickClosestTo, PickSameSide, PickInsideTriangle,
        PickBetween, PickBeyond, PickInterior, PickExterior,
        PickOppositeSide, PickUpperOfLine, PickLowerOfLine,
        PickChain,
    ],
    Field(discriminator="kind")
]

# PickChain.rules references PickRule — rebuild to resolve the forward reference.
PickChain.model_rebuild()


# -----------------------
# Definitions (DAG)
# -----------------------

class DefBase(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    kind: str
    # Id of the statement whose kind synthesized this definition (see
    # derived.DerivedRegistry.synthesized), or None for an authored one. A
    # private attribute: never serialized, never in the schema, so a model
    # cannot claim it; it only lets the effective view recognize its own
    # output when it is handed an already-effective definition list.
    # Never serialize an effective diagram and re-feed it: model_dump /
    # model_validate drops this marker, so the re-fed synthesized definitions
    # look authored and collide with the ones synthesized again.
    _synthesized_by: Optional[str] = PrivateAttr(default=None)


class PointFixed(DefBase):
    kind: Literal["point_fixed"] = "point_fixed"
    x: Union[int, float, str]
    y: Union[int, float, str]


class PointFree(DefBase):
    kind: Literal["point_free"] = "point_free"
    hint_xy: Optional[List[float]] = None  # soft preferred location [x, y]; compiler may ignore


class PointOn(DefBase):
    kind: Literal["point_on"] = "point_on"
    on: ObjId
    how: PointOnHow


class Segment(DefBase):
    kind: Literal["segment"] = "segment"
    a: PointId
    b: PointId


class Ray(DefBase):
    kind: Literal["ray"] = "ray"
    a: PointId
    b: PointId  # ray from a through b


class LineThrough(DefBase):
    kind: Literal["line_through"] = "line_through"
    p: PointId
    q: PointId


class LineParallelThrough(DefBase):
    kind: Literal["line_parallel_through"] = "line_parallel_through"
    through: PointId
    to_line: LineId


class LinePerpendicularThrough(DefBase):
    kind: Literal["line_perp_through"] = "line_perp_through"
    through: PointId
    to_line: LineId


class CircleCenterPoint(DefBase):
    kind: Literal["circle_center_point"] = "circle_center_point"
    center: PointId
    through: PointId


class CircleCenterRadius(DefBase):
    kind: Literal["circle_center_radius"] = "circle_center_radius"
    center: PointId
    radius: Union[int, float, str]


class CircleThrough3(DefBase):
    kind: Literal["circle_through3"] = "circle_through3"
    a: PointId
    b: PointId
    c: PointId


def tangent_circle_center_id(def_id: str) -> str:
    """The derived id under which CircleTangentAt registers its computed center.

    Single source of truth for the convention, so the compiler, later
    definitions and tests all agree on the name.
    """
    return f"{def_id}_center"


class CircleTangentAt(DefBase):
    """Circle of the given `radius`, tangent to `circle` at the boundary point `point`.

    `point` must already lie on `circle` (validated at compile time — an
    off-circle point is a contradiction, not something to reinterpret). The
    new circle's center is placed on the line from `circle`'s center through
    `point`, at whichever distance makes the two circles tangent:

    - ``tangency="external"``: the circles touch from opposite sides, their
      centers ``r_ref + radius`` apart — the new circle sits outside the
      reference one.
    - ``tangency="internal"``: the circles touch from the same side, their
      centers ``|r_ref - radius|`` apart. ``radius < r_ref`` nests the new
      circle inside the reference one; ``radius > r_ref`` makes it enclose the
      reference one instead. ``radius == r_ref`` is rejected — it would
      reproduce the reference circle exactly.

    `circle` must be a genuine circle; an ellipse is rejected.

    The computed center is registered as its own referenceable point under
    ``{id}_center`` (see `tangent_circle_center_id`), so later definitions can
    address it directly — e.g. to join the two centers or drop a radius.
    """
    kind: Literal["circle_tangent_at"] = "circle_tangent_at"
    circle: CircleId
    point: PointId  # tangency point; must lie on `circle`
    radius: Union[int, float, str]
    tangency: Literal["external", "internal"] = "external"

    @model_validator(mode="after")
    def _check_radius_positive(self) -> "CircleTangentAt":
        # String radii are expressions resolved later; the compiler re-checks
        # the evaluated value.
        if isinstance(self.radius, (int, float)) and self.radius <= 0:
            raise ValueError(f"circle_tangent_at: 'radius' must be positive, got {self.radius}")
        return self


def _check_numeric_radius_positive(kind: str, radius: Union[int, float, str, None]) -> None:
    """A literal radius must be positive; a string is an expression, re-checked
    by the compiler once evaluated."""
    if isinstance(radius, (int, float)) and radius <= 0:
        raise ValueError(f"{kind}: 'radius' must be positive, got {radius}")


class ArcCenterStartEnd(DefBase):
    """Circular arc between `start` and `end` around `center`.
    Draws the minor (≤180°) arc by default; set `reflex=True` for the >180°
    arc. When `start`/`end` are exactly antipodal (a diameter), both arcs
    are 180° and `reflex` can't disambiguate which one you get — pass
    `bulge_toward` (a point on whichever side you want the arc to bulge
    toward) instead; give at most one of `reflex`/`bulge_toward`.

    `radius` (optional; a number or an expression like `radius(K)` or
    `length(P, Q)`) makes the arc's circle the one about `center` with that
    radius, and `start`/`end` mere directions from `center`: the arc runs
    between the points of that circle in those directions, wherever the given
    points lie. Without it the radius is |center - start| and `end` is only a
    direction."""
    kind: Literal["arc_center_start_end"] = "arc_center_start_end"
    center: PointId
    start: PointId
    end: PointId
    radius: Optional[Union[int, float, str]] = None
    reflex: bool = False
    bulge_toward: Optional[PointId] = None

    @model_validator(mode="after")
    def _check_reflex_xor_bulge(self) -> "ArcCenterStartEnd":
        if self.reflex and self.bulge_toward is not None:
            raise ValueError("arc_center_start_end: give at most one of 'reflex' or 'bulge_toward'")
        return self

    @model_validator(mode="after")
    def _check_radius_positive(self) -> "ArcCenterStartEnd":
        _check_numeric_radius_positive("arc_center_start_end", self.radius)
        return self


class SectorCenterStartEnd(DefBase):
    """Closed circular sector between `start` and `end` around `center`.

    Represents the pie-slice region bounded by two radii and an arc.
    Minor sector (≤180°) by default; set `reflex=True` for the >180° sector.
    Unlike ArcCenterStartEnd (which is just the curved edge), this is a
    closed region and can be used as the `obj` of a Fill render op. When
    `start`/`end` are exactly antipodal (a diameter), both sectors are
    half-discs and `reflex` can't disambiguate which one you get — pass
    `bulge_toward` (a point on whichever side you want the sector to
    bulge toward) instead; give at most one of `reflex`/`bulge_toward`.

    `radius` (optional; a number or an expression like `radius(K)` or
    `length(P, Q)`) works as for ArcCenterStartEnd: the sector's circle is the
    one about `center` with that radius and `start`/`end` are only directions.
    """
    kind: Literal["sector_center_start_end"] = "sector_center_start_end"
    center: PointId
    start: PointId
    end: PointId
    radius: Optional[Union[int, float, str]] = None
    reflex: bool = False
    bulge_toward: Optional[PointId] = None

    @model_validator(mode="after")
    def _check_reflex_xor_bulge(self) -> "SectorCenterStartEnd":
        if self.reflex and self.bulge_toward is not None:
            raise ValueError("sector_center_start_end: give at most one of 'reflex' or 'bulge_toward'")
        return self

    @model_validator(mode="after")
    def _check_radius_positive(self) -> "SectorCenterStartEnd":
        _check_numeric_radius_positive("sector_center_start_end", self.radius)
        return self


class EllipticalArcCenterStartEnd(DefBase):
    """Elliptical arc: the boundary curve of an axis-aligned ellipse between
    start and end. Mirrors ArcCenterStartEnd but for a non-uniform-radius
    ellipse — hradius/vradius replace the single implicit radius. See
    ArcCenterStartEnd's docstring re: `bulge_toward` for the antipodal
    (diameter) case."""
    kind: Literal["elliptical_arc_center_start_end"] = "elliptical_arc_center_start_end"
    center: PointId
    hradius: Union[int, float, str]
    vradius: Union[int, float, str]
    start: PointId
    end: PointId
    reflex: bool = False
    bulge_toward: Optional[PointId] = None

    @model_validator(mode="after")
    def _check_reflex_xor_bulge(self) -> "EllipticalArcCenterStartEnd":
        if self.reflex and self.bulge_toward is not None:
            raise ValueError("elliptical_arc_center_start_end: give at most one of 'reflex' or 'bulge_toward'")
        return self


class EllipticalSectorCenterStartEnd(DefBase):
    """Elliptical sector: the closed pie-slice region of an axis-aligned
    ellipse bounded by the two radii to start/end and the arc between them.
    Mirrors SectorCenterStartEnd, including `bulge_toward` for the
    antipodal (diameter) case."""
    kind: Literal["elliptical_sector_center_start_end"] = "elliptical_sector_center_start_end"
    center: PointId
    hradius: Union[int, float, str]
    vradius: Union[int, float, str]
    start: PointId
    end: PointId
    reflex: bool = False
    bulge_toward: Optional[PointId] = None

    @model_validator(mode="after")
    def _check_reflex_xor_bulge(self) -> "EllipticalSectorCenterStartEnd":
        if self.reflex and self.bulge_toward is not None:
            raise ValueError("elliptical_sector_center_start_end: give at most one of 'reflex' or 'bulge_toward'")
        return self


class EllipseCenterAxes(DefBase):
    """Ellipse defined by center and semi-axis lengths. ``hradius`` is the
    semi-axis along ``rotation_deg`` (degrees counter-clockwise from +x;
    horizontal when it is 0, the default) and ``vradius`` the one
    perpendicular to it. A nonzero rotation (a tilted ellipse) belongs to the
    ``tilted_ellipses`` feature group at generation surfaces."""
    kind: Literal["ellipse_center_axes"] = "ellipse_center_axes"
    center: PointId
    hradius: Union[int, float, str]  # semi-axis along rotation_deg (horizontal at 0)
    vradius: Union[int, float, str]  # semi-axis perpendicular to it (vertical at 0)
    rotation_deg: Union[int, float, str] = 0


class EllipseBBox(DefBase):
    """Axis-aligned ellipse inscribed in the bounding box defined by two opposite corners."""
    kind: Literal["ellipse_bbox"] = "ellipse_bbox"
    corner1: PointId
    corner2: PointId


class EllipseFoci(DefBase):
    """Axis-aligned ellipse from two foci plus major-axis length or a through-point.

    The foci must lie on the same horizontal or vertical line (axis-aligned).
    Exactly one of major_axis or through must be provided.
    """
    kind: Literal["ellipse_foci"] = "ellipse_foci"
    focus1: PointId
    focus2: PointId
    major_axis: Optional[Union[int, float, str]] = None  # total length 2a
    through: Optional[PointId] = None

    @model_validator(mode="after")
    def _major_axis_or_through(self) -> "EllipseFoci":
        if (self.major_axis is None) == (self.through is None):
            raise ValueError("EllipseFoci requires exactly one of 'major_axis' or 'through'")
        return self


class EllipseCenterEccentricity(DefBase):
    """Ellipse from center, semi-major axis length, eccentricity, and
    orientation, turned counter-clockwise about its center by
    ``rotation_deg`` degrees (default 0: axis-aligned, the major axis
    horizontal or vertical per ``orientation``). A nonzero rotation belongs to
    the ``tilted_ellipses`` feature group at generation surfaces."""
    kind: Literal["ellipse_center_eccentricity"] = "ellipse_center_eccentricity"
    center: PointId
    semi_major: Union[int, float, str]  # length of the semi-major axis
    eccentricity: Union[int, float, str]  # e in [0, 1)
    orientation: Literal["horizontal", "vertical"] = "horizontal"
    rotation_deg: Union[int, float, str] = 0


class Triangle(DefBase):
    kind: Literal["triangle"] = "triangle"
    a: PointId
    b: PointId
    c: PointId


class Polygon(DefBase):
    """Closed polygon with 3+ vertices (in order). Subsumes Triangle for drawing."""
    kind: Literal["polygon"] = "polygon"
    points: List[PointId]  # 3 or more, closed automatically


class PolylineOpen(DefBase):
    """Open (non-closed) chain of 2 or more points, in order. Unlike Polygon, the
    last point does NOT connect back to the first — no closing edge is
    drawn. Used for tracing paths (e.g. locus construction) rather than
    filled regions."""
    kind: Literal["polyline_open"] = "polyline_open"
    points: List[PointId]  # 2 or more, NOT closed


class PolygonExterior(DefBase):
    """Regular polygon built on edge (a, b), placed on the opposite side from ref.

    The compiler auto-computes the correct rotation direction so the polygon is
    always on the exterior side of the edge relative to the reference point. Use
    this instead of manual point_rotate when you need squares or equilateral
    triangles on triangle sides — it eliminates rotation-sign errors.

    sides=4 → square, sides=3 → equilateral triangle.
    Vertex sub-points are registered as {id}_v2, {id}_v3, ... (v0=a, v1=b).
    """
    kind: Literal["polygon_exterior"] = "polygon_exterior"
    a: PointId    # first edge endpoint (polygon vertex 0)
    b: PointId    # second edge endpoint (polygon vertex 1)
    ref: PointId  # reference point — polygon is placed on the OPPOSITE side
    sides: int = 4  # number of sides (4=square, 3=equilateral triangle)
    vertex_names: Optional[list[str]] = None  # explicit names for all n vertices; if set, used instead of {id}_v{i}


class PolygonOnEdge(DefBase):
    """Irregular polygon built on edge (a→b), placed on the opposite side from ref.

    Analogous to PolygonExterior but supports arbitrary side lengths and angles.

    vertex_names: all N vertex names ([0]=a, [1]=b, [2..N-1]=new vertices)
    side_lengths: exactly N-1 values (non-base sides):
        side_lengths[0] = b→vertices[2]
        side_lengths[1] = vertices[2]→vertices[3]
        ...
        side_lengths[N-2] = vertices[N-1]→a  (closing side)
    angles: N values (fully expanded), sum = (N-2)*180
    claimed_base_length: if set, validated against |a-b| at compile time
    """
    kind: Literal["polygon_on_edge"] = "polygon_on_edge"
    a: PointId
    b: PointId
    ref: PointId
    vertex_names: list[str]
    side_lengths: list[float]    # N-1 non-base sides
    angles: list[float]          # N angles
    claimed_base_length: Optional[float] = None


class RectangularPrism(DefBase):
    """A rectangular prism (box) drawn as a parallel projection.

    ``origin`` is the front-bottom-left corner; ``length`` runs along the
    front bottom edge, ``width`` along the right bottom edge (the depth) and
    ``height`` is vertical. Each dimension is a positive number or an
    expression over params and other definitions; with ``unit_cubes`` the
    three must be literal positive integers, each at most 100 (use wireframe
    mode for larger prisms).

    The eight corners are registered as points ``{id}_v{a}{b}{c}`` where the
    bits are (length-max, height-max, width-max), e.g. ``P_v000`` is the
    origin and ``P_v111`` the opposite corner; ``vertex_names`` (exactly
    eight) renames them in that same order (``itertools.product((0, 1),
    repeat=3)``).

    View: ``view`` is ``oblique`` (default; ``depth_angle`` in degrees and
    ``depth_scale`` override the receding depth axis) or ``isometric`` (no
    overrides). ``side`` ``right`` shows the front, right and top faces;
    ``left`` shows the front, left and top faces.

    Derived ids (public; any authored definition with one of these ids is a
    compile error): faces ``{id}_front``, ``{id}_back``, ``{id}_left``,
    ``{id}_right``, ``{id}_top``, ``{id}_bottom`` (the bottom face is the
    base) and twelve edges ``{id}_e_{abc}_{abc}`` named by their endpoint
    corner bits, smaller first (``P_e_000_100`` is the front bottom edge).
    Drawing the prism id draws the visible face outlines and, unless
    ``unit_cubes``, the three hidden edges dashed.

    Label fields (optional text, used verbatim; None for no label, an empty
    string is rejected): ``length_label``, ``width_label`` and
    ``height_label`` label one silhouette edge of that dimension, placed
    outside the silhouette (length: the front bottom edge; height: the
    vertical edge on the near side of the visible lateral face; width: the
    bottom depth edge on the visible side); ``base_area_label`` is centered
    on the bottom face (meant for wireframe prisms, where the base is seen).
    They are drawn once, only when the prism is drawn (its id or any of its
    faces or edges).
    """
    kind: Literal["rectangular_prism"] = "rectangular_prism"
    origin: PointId
    length: Union[int, float, str]
    width: Union[int, float, str]
    height: Union[int, float, str]
    unit_cubes: bool = False
    vertex_names: Optional[List[str]] = None
    view: Literal["isometric", "oblique"] = "oblique"
    depth_angle: Optional[Union[int, float]] = None  # degrees; oblique only
    depth_scale: Optional[Union[int, float]] = None  # oblique only
    side: Literal["right", "left"] = "right"
    length_label: Optional[str] = Field(default=None, min_length=1)
    width_label: Optional[str] = Field(default=None, min_length=1)
    height_label: Optional[str] = Field(default=None, min_length=1)
    base_area_label: Optional[str] = Field(default=None, min_length=1)


class BlockStack(DefBase):
    """An irregular stack of unit cubes drawn as a parallel projection.

    ``origin`` is the front-bottom-left corner of the bounding box. ``heights``
    is a list of rows of non-negative integers: ``heights[z][x]`` is the number
    of cubes stacked at column ``x`` (left to right) of row ``z`` (rows run from
    the front row to the back row). Axes are the prism's: x = length, y =
    height, z = width (depth). All values are literal integers; at most 400
    cubes and at most 20 cells along any axis. ``cubes`` (a list of ``[x, y, z]``
    non-negative integer triples, each the unit cube from (x, y, z) to
    (x+1, y+1, z+1), no duplicates) is for shapes a height map cannot express
    (an overhang: a cube with an empty cell beneath it); such a cube set is
    drawn but warns that it is not a height map. Give exactly one of
    ``heights`` and ``cubes``.

    View fields are the prism's: ``view`` ``oblique`` (default; ``depth_angle``
    degrees and ``depth_scale``) or ``isometric`` (no overrides); ``side``
    ``right`` shows the front, right and top faces, ``left`` the front, left and
    top. ``front_color``, ``side_color`` (the visible lateral face) and
    ``top_color`` set the face colors.

    ``count_label`` (optional, non-empty text, used verbatim) labels the whole
    stack, e.g. its cube total: one label, centered above the stack's
    silhouette, emitted once when the stack is drawn.

    Derived ids (public; an authored definition with one of these ids is a
    compile error): ``{id}_top_{x}_{z}``, the top face of the column at (x, z)
    (columns of height 0 have none). The lattice points are hidden.
    """
    kind: Literal["block_stack"] = "block_stack"
    origin: PointId
    heights: Optional[List[List[Union[int, float]]]] = None
    cubes: Optional[List[List[Union[int, float]]]] = None
    view: Literal["isometric", "oblique"] = "oblique"
    depth_angle: Optional[Union[int, float]] = None  # degrees; oblique only
    depth_scale: Optional[Union[int, float]] = None  # oblique only
    side: Literal["right", "left"] = "right"
    front_color: Optional[str] = None
    side_color: Optional[str] = None
    top_color: Optional[str] = None
    count_label: Optional[str] = Field(default=None, min_length=1)


class PointMidpoint(DefBase):
    """Midpoint of segment PQ. Semantic sugar over PointOn(param=0.5)."""
    kind: Literal["point_midpoint"] = "point_midpoint"
    p: PointId
    q: PointId


class PointFoot(DefBase):
    """Foot of the perpendicular from `source` to the line containing `onto`.
    Works for line/segment/ray — always projects onto the infinite line."""
    kind: Literal["point_foot"] = "point_foot"
    source: PointId
    onto: ObjId


class PointBetween(DefBase):
    """A point on the segment from `a` to `b` at position given by `ratio`.

    ratio: float 0-1 (fraction from a toward b), or string "m:n" (m parts
           from a, n parts toward b). Defaults to 0.5 (midpoint).
    """
    kind: Literal["point_between"] = "point_between"
    a: PointId
    b: PointId
    ratio: Optional[Union[float, str]] = None


class PointTriangleCenter(DefBase):
    """Named center of a triangle. Maps to Triangle(a,b,c).<which> in SymPy."""
    kind: Literal["point_triangle_center"] = "point_triangle_center"
    tri: TriangleId
    which: Literal["circumcenter", "incenter", "centroid", "orthocenter"]


class LineAngleBisector(DefBase):
    """Line bisecting angle A-vertex-B."""
    kind: Literal["line_angle_bisector"] = "line_angle_bisector"
    a: PointId
    vertex: PointId
    b: PointId


class LineTangent(DefBase):
    """Tangent line from an external point to a circle. Maps to Circle.tangent_lines(point)."""
    kind: Literal["line_tangent"] = "line_tangent"
    point: PointId
    circle: CircleId
    pick: Optional[PickRule] = None


class PointRotate(DefBase):
    """Point obtained by rotating source around center by angle (radians). Maps to Point.rotate().
    An expression using the angle() function (which returns degrees) must wrap it: radians(angle(A, O, B))."""
    kind: Literal["point_rotate"] = "point_rotate"
    center: PointId
    source: PointId
    angle: Union[int, float, str]  # radians; str allows symbolic (e.g. "pi/2")


class PointReflect(DefBase):
    """Reflection of `source` across a point (point symmetry) or line/segment/ray (mirror)."""
    kind: Literal["point_reflect"] = "point_reflect"
    source: PointId
    across: ObjId  # a PointId (point reflection) or LineId/SegmentId/RayId (mirror)


class PointDilate(DefBase):
    """Point obtained by scaling source about center by ratio k: result = center + k*(source - center).
    k=1 leaves source unchanged; k=0 maps to center; k=-1 is point reflection across center."""
    kind: Literal["point_dilate"] = "point_dilate"
    center: PointId
    source: PointId
    ratio: Union[int, float, str]


class PointIntersection(DefBase):
    """
    Intersection of two objects intended to yield a single point.
    Compiler computes candidates via SymPy and applies pick to disambiguate.
    """
    kind: Literal["point_intersection"] = "point_intersection"
    obj1: ObjId
    obj2: ObjId
    pick: Optional[PickRule] = None


class PointAlias(DefBase):
    """A point that is the same as another named point.

    Used by the recipe lowerer to expose user-friendly names for auto-generated
    sub-points (e.g., polygon_exterior vertex names -> {id}_v{i}).
    """
    kind: Literal["point_alias"] = "point_alias"
    ref: PointId


DefStmt = Annotated[
    Union[
        PointFixed, PointFree, PointOn, PointMidpoint, PointFoot, PointBetween, PointRotate, PointReflect, PointDilate,
        PointTriangleCenter, PointIntersection, PointAlias,
        Segment, Ray,
        LineThrough, LineParallelThrough, LinePerpendicularThrough,
        LineAngleBisector, LineTangent,
        CircleCenterPoint, CircleCenterRadius, CircleThrough3, CircleTangentAt,
        ArcCenterStartEnd,
        SectorCenterStartEnd,
        EllipticalArcCenterStartEnd,
        EllipticalSectorCenterStartEnd,
        EllipseCenterAxes, EllipseBBox, EllipseFoci, EllipseCenterEccentricity,
        Triangle, Polygon, PolygonExterior, PolygonOnEdge, PolylineOpen,
        RectangularPrism, BlockStack,
    ],
    Field(discriminator="kind")
]


# -----------------------
# Checks (predicates)
# -----------------------

class CheckBase(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: str
    level: Literal["must", "prefer"] = "must"
    tol: Optional[float] = None
    source: Optional[str] = None


class DistinctPoints(CheckBase):
    kind: Literal["distinct_points"] = "distinct_points"
    a: PointId
    b: PointId


class CoincidentPoints(CheckBase):
    kind: Literal["coincident_points"] = "coincident_points"
    a: PointId
    b: PointId


class DistinctObjects(CheckBase):
    kind: Literal["distinct_objects"] = "distinct_objects"
    a: ObjId
    b: ObjId


class NonCollinear(CheckBase):
    kind: Literal["non_collinear"] = "non_collinear"
    a: PointId
    b: PointId
    c: PointId


class Contains(CheckBase):
    kind: Literal["contains"] = "contains"
    p: PointId
    obj: ObjId


class NotContains(CheckBase):
    kind: Literal["not_contains"] = "not_contains"
    p: PointId
    obj: ObjId


class Parallel(CheckBase):
    kind: Literal["parallel"] = "parallel"
    l1: LineId
    l2: LineId


class NotParallel(CheckBase):
    kind: Literal["not_parallel"] = "not_parallel"
    l1: LineId
    l2: LineId


class Perpendicular(CheckBase):
    kind: Literal["perpendicular"] = "perpendicular"
    l1: LineId
    l2: LineId


class AngleEqual(CheckBase):
    kind: Literal["angle_equal"] = "angle_equal"
    a1: AngleSpec
    a2: AngleSpec


class PendingAnglePair(BaseModel):
    """Unresolved mark_angle_pair annotation. Lowering emits this because it
    cannot compute real coordinates (that's SymPy's job, done later); a
    post-compile resolver (geometry_diagrams/ir/angle_pairs.py) replaces each
    entry with concrete MarkAngles render ops once coordinates are known.
    Never reaches a renderer directly — it lives in its own DiagramIR field,
    not in `render` or `checks`, so it can't accidentally leak into rendering."""
    model_config = ConfigDict(extra="forbid")
    kind: Literal["pending_angle_pair"] = "pending_angle_pair"
    v1: PointId
    v2: PointId
    relation: Literal["corresponding", "alternate_interior", "alternate_exterior"]
    ray_ref_v1: PointId
    ray_ref_v2: PointId
    group: Optional[str] = None


class SimilarTriangles(CheckBase):
    kind: Literal["similar_triangles"] = "similar_triangles"
    t1: TriangleId
    t2: TriangleId
    # Optional correspondence for labeling/ratios; compiler can validate consistency
    correspond: Optional[List[List[PointId]]] = None  # each inner list is [t1_vertex, t2_vertex]


class RatioEqual(CheckBase):
    """
    |s1|/|s2| == |s3|/|s4|
    """
    kind: Literal["ratio_equal"] = "ratio_equal"
    s1: SegmentId
    s2: SegmentId
    s3: SegmentId
    s4: SegmentId


class Collinear(CheckBase):
    """Three or more points are collinear. Maps to Point.is_collinear(...)."""
    kind: Literal["collinear"] = "collinear"
    points: List[PointId]  # 3+


class EqualLength(CheckBase):
    """All listed segments have the same length."""
    kind: Literal["equal_length"] = "equal_length"
    segs: List[SegmentId]  # 2+


class DistanceEquals(CheckBase):
    kind: Literal["distance_equals"] = "distance_equals"
    seg: SegmentId
    expected: float


class RightAngle(CheckBase):
    """Angle a-o-b is 90 degrees."""
    kind: Literal["right_angle"] = "right_angle"
    angle: AngleSpec


class Tangent(CheckBase):
    """A line/ray/segment is tangent to a circle. Maps to Line.is_tangent(circle)."""
    kind: Literal["tangent"] = "tangent"
    line: ObjId
    circle: CircleId


class OppositeSide(CheckBase):
    """Points p and q are on opposite sides of the line through line_a and line_b."""
    kind: Literal["opposite_side"] = "opposite_side"
    p: PointId
    q: PointId
    line_a: PointId
    line_b: PointId


class SameSide(CheckBase):
    """Points p and q are on the same side of the line through line_a and line_b."""
    kind: Literal["same_side"] = "same_side"
    p: PointId
    q: PointId
    line_a: PointId
    line_b: PointId


class Centroid(CheckBase):
    """Point g is the centroid of triangle abc, i.e. g = (a + b + c) / 3.

    Symmetric to the eval-side `centroid` predicate in
    `util/tikz_geometry.py`; lets `structured` self-validate centroid
    derivations before TikZ emission.
    """
    kind: Literal["centroid"] = "centroid"
    g: PointId
    a: PointId
    b: PointId
    c: PointId


class Convex(CheckBase):
    """Polygon (or triangle) vertices form a convex shape. Maps to Polygon.is_convex()."""
    kind: Literal["convex"] = "convex"
    polygon: ObjId


class CCW(CheckBase):
    """Polygon (or triangle) vertices are wound counter-clockwise (positive signed area)."""
    kind: Literal["ccw"] = "ccw"
    polygon: ObjId


class MinDistance(CheckBase):
    """Points a and b are at least min_dist apart; fails if strictly closer."""
    kind: Literal["min_distance"] = "min_distance"
    a: PointId
    b: PointId
    min_dist: float


class CongruentTriangles(CheckBase):
    """Triangles t1 and t2 are congruent (SSS): sorted side lengths match pairwise
    within tolerance. No vertex correspondence is required — mirrors
    SimilarTriangles's precedent of sorting and ignoring correspondence.
    """
    kind: Literal["congruent_triangles"] = "congruent_triangles"
    t1: TriangleId
    t2: TriangleId


class EqualRadius(CheckBase):
    """All listed circles have the same radius. Mirrors EqualLength, but for
    circle radii rather than segment lengths — a shared check would force a
    model to guess which concept it means."""
    kind: Literal["equal_radius"] = "equal_radius"
    circles: List[CircleId]  # 2+

    @model_validator(mode="after")
    def _check_min_two_circles(self) -> "EqualRadius":
        if len(self.circles) < 2:
            raise ValueError("equal_radius: requires at least two circles")
        return self


class RadiusEquals(CheckBase):
    """A circle's radius equals an expected value. Same relative-tolerance
    convention as DistanceEquals: |actual - expected| < tol * max(actual, expected) (no absolute floor).
    """
    kind: Literal["radius_equals"] = "radius_equals"
    circle: CircleId
    expected: float


class VolumeEquals(CheckBase):
    """A rectangular prism's true volume (length x width x height) equals an
    expected value. Prism dimensions are exact, so the default tolerance is
    near-exact: |actual - expected| <= tol * max(|actual|, |expected|) with tol
    1e-9 unless ``tol`` is given (an off-by-one volume fails)."""
    kind: Literal["volume_equals"] = "volume_equals"
    prism: ObjId
    expected: float


class CubeCountEquals(CheckBase):
    """A block stack's total cube count equals an expected integer (exact; any
    ``tol`` is ignored). ``expected`` is coerced to int, so 12 and 12.0 are
    accepted and 12.5 is rejected at validation."""
    kind: Literal["cube_count_equals"] = "cube_count_equals"
    stack: ObjId
    expected: int


class TrueLengthEquals(CheckBase):
    """The true 3D length of a segment joining two corners of one prism (an
    edge, a face diagonal or the space diagonal) equals an expected value --
    unlike distance_equals, which measures the drawn (projected) 2D length.
    Same near-exact default tolerance as volume_equals."""
    kind: Literal["true_length_equals"] = "true_length_equals"
    seg: SegmentId
    expected: float


class CongruentArcs(CheckBase):
    """Two or more circular arcs/sectors are congruent: equal radius AND equal
    central-angle sweep. The sweep comparison is reflex-aware — a minor arc
    and a reflex arc sharing the same two endpoints are not congruent. `tol`
    is relative for the radius term and absolute, in radians, for the sweep
    term. Arcs must be circular (`arc_center_start_end` /
    `sector_center_start_end`); an elliptical arc/sector is rejected with a
    clear error rather than an opaque attribute error.
    """
    kind: Literal["congruent_arcs"] = "congruent_arcs"
    arcs: List[ObjId]  # 2+

    @model_validator(mode="after")
    def _check_min_two_arcs(self) -> "CongruentArcs":
        if len(self.arcs) < 2:
            raise ValueError("congruent_arcs: requires at least two arcs")
        return self


class AngleValue(CheckBase):
    """Angle a-o-b equals an expected absolute value, in degrees. Complements
    AngleEqual, which only compares two angles to each other, never to an
    absolute value."""
    kind: Literal["angle_value"] = "angle_value"
    angle: AngleSpec
    expected_deg: float


class CirclesTangent(CheckBase):
    """Two circles are tangent to each other: externally (centers separated by
    the sum of the radii) or internally (centers separated by the difference
    of the radii). Distinct from Tangent, whose `line` field is explicitly a
    line/segment/ray tangent to a circle. Two identical circles (same center,
    same radius) are not considered tangent.
    """
    kind: Literal["circles_tangent"] = "circles_tangent"
    c1: CircleId
    c2: CircleId


class Midpoint(CheckBase):
    """Point m is the midpoint of segment ab: |m - (a + b)/2| <= tol * |ab|
    (relative to the segment's own length, so the verdict is scale-free; when
    a and b coincide there is no scale and m must equal them exactly). Gated by
    the ``measured_checks`` feature group at generation surfaces only. Not the
    ``point_midpoint`` definition, which constructs a midpoint rather than
    asserting one."""
    kind: Literal["midpoint"] = "midpoint"
    m: PointId
    a: PointId
    b: PointId


class ProportionalLengths(CheckBase):
    """The listed segments' lengths are proportional to ``values``, at any
    scale: for every i, |len_i/len_0 - v_i/v_0| <= tol * (v_i/v_0). ``segs``
    has two or more entries, ``values`` the same count, every value finite and
    > 0 (validated at parse time). Gated by the ``measured_checks`` group."""
    kind: Literal["proportional_lengths"] = "proportional_lengths"
    segs: List[SegmentId]
    values: List[float]

    @model_validator(mode="after")
    def _validate_lists(self) -> "ProportionalLengths":
        if len(self.segs) < 2:
            raise ValueError("proportional_lengths needs at least two segs")
        if len(self.values) != len(self.segs):
            raise ValueError(
                f"proportional_lengths needs the same number of values as segs "
                f"(got {len(self.segs)} segs, {len(self.values)} values)"
            )
        if not all(math.isfinite(v) and v > 0 for v in self.values):
            raise ValueError("proportional_lengths values must all be positive finite numbers")
        return self


class Between(CheckBase):
    """Point p lies strictly between a and b on segment ab: p is within
    ``tol * |ab|`` of the segment and farther than ``tol * |ab|`` from each end
    (same tol). A check kind with its own kind ``"between"``, distinct from the
    ``between`` pick rule (``PickBetween``) that selects among candidates in a
    definition. Coincident a and b have no segment, so the check fails. Gated by
    the ``measured_checks`` group."""
    kind: Literal["between"] = "between"
    p: PointId
    a: PointId
    b: PointId


def _positive_finite_factor(kind: str, factor: float) -> float:
    if not (math.isfinite(factor) and factor > 0):
        raise ValueError(f"{kind} factor must be a positive finite number (got {factor!r})")
    return factor


class LengthMultiple(CheckBase):
    """|s1| equals ``factor`` times |s2| (compared relative to the larger
    length). ``factor`` must be positive and finite. Gated by the
    ``measured_checks`` group."""
    kind: Literal["length_multiple"] = "length_multiple"
    s1: SegmentId
    s2: SegmentId
    factor: float

    @model_validator(mode="after")
    def _validate_factor(self) -> "LengthMultiple":
        _positive_finite_factor(self.kind, self.factor)
        return self


class AngleMultiple(CheckBase):
    """Angle ``a1`` equals ``factor`` times angle ``a2``, both measured as
    ``angle_equal`` measures them (unsigned interior angle, radians); ``tol`` is
    absolute, in radians, on |a1 - factor * a2|. ``factor`` must be positive
    and finite. Gated by the ``measured_checks`` group."""
    kind: Literal["angle_multiple"] = "angle_multiple"
    a1: AngleSpec
    a2: AngleSpec
    factor: float

    @model_validator(mode="after")
    def _validate_factor(self) -> "AngleMultiple":
        _positive_finite_factor(self.kind, self.factor)
        return self


class PointAt(CheckBase):
    """Point ``p`` has compiled coordinates (``x``, ``y``) in construction
    units (independent of the canvas). ``tol`` is relative to
    max(|x|, |y|, |p.x|, |p.y|); when that is 0 (expected and actual both at
    the origin) the comparison is exact-only. ``x`` and ``y`` must be finite.
    Gated by the ``measured_checks`` group."""
    kind: Literal["point_at"] = "point_at"
    p: PointId
    x: float
    y: float

    @model_validator(mode="after")
    def _validate_coords(self) -> "PointAt":
        if not (math.isfinite(self.x) and math.isfinite(self.y)):
            raise ValueError("point_at x and y must be finite numbers")
        return self


class TranslationTransform(BaseModel):
    """Translate by the vector from point ``from_point`` to point ``to_point``."""
    model_config = ConfigDict(extra="forbid")
    kind: Literal["translation"] = "translation"
    from_point: PointId
    to_point: PointId


class DilationTransform(BaseModel):
    """Scale about ``center`` by ``factor`` (same meaning as ``point_dilate``'s
    ``ratio``); any finite non-zero number, negatives allowed."""
    model_config = ConfigDict(extra="forbid")
    kind: Literal["dilation"] = "dilation"
    center: PointId
    factor: float

    @model_validator(mode="after")
    def _validate_factor(self) -> "DilationTransform":
        if not math.isfinite(self.factor) or self.factor == 0:
            raise ValueError("dilation factor must be a finite, non-zero number")
        return self


class RotationTransform(BaseModel):
    """Rotate about ``center`` by ``angle`` RADIANS, counter-clockwise positive
    (same meaning as ``point_rotate``'s ``angle``)."""
    model_config = ConfigDict(extra="forbid")
    kind: Literal["rotation"] = "rotation"
    center: PointId
    angle: float

    @model_validator(mode="after")
    def _validate_angle(self) -> "RotationTransform":
        if not math.isfinite(self.angle):
            raise ValueError("rotation angle must be a finite number (radians)")
        return self


class ReflectionTransform(BaseModel):
    """Reflect across ``across``: a point (point symmetry) or a line, segment
    or ray (mirror), the same operands as ``point_reflect``."""
    model_config = ConfigDict(extra="forbid")
    kind: Literal["reflection"] = "reflection"
    across: ObjId


ImageTransform = Annotated[
    Union[TranslationTransform, DilationTransform, RotationTransform, ReflectionTransform],
    Field(discriminator="kind"),
]


class ImageOf(CheckBase):
    """Point ``q`` is the image of point ``p`` under ``transform``. ``tol`` is
    relative to the distance from the transformation's anchor (centre,
    reflection line or point, or the translation vector's length) to ``p``;
    when that distance is 0 the comparison is exact-only. Gated by the
    ``measured_checks`` group."""
    kind: Literal["image_of"] = "image_of"
    q: PointId
    p: PointId
    transform: ImageTransform


# NEW CHECK KINDS: add the class above and list it in this union (the
# completeness test in tests/test_check_kind_gating.py enumerates the union).
Check = Annotated[
    Union[
        DistinctPoints, CoincidentPoints, DistinctObjects,
        NonCollinear, Collinear,
        Contains, NotContains,
        Parallel, NotParallel, Perpendicular,
        RightAngle, AngleEqual, AngleValue,
        EqualLength, DistanceEquals, RatioEqual,
        EqualRadius, RadiusEquals,
        VolumeEquals, TrueLengthEquals, CubeCountEquals,
        SimilarTriangles, CongruentTriangles, CongruentArcs,
        Tangent, CirclesTangent,
        OppositeSide, SameSide,
        Centroid,
        Convex, CCW, MinDistance,
        Midpoint, ProportionalLengths, Between,
        LengthMultiple, AngleMultiple, PointAt, ImageOf,
    ],
    Field(discriminator="kind")
]


# -----------------------
# Render ops (semantic)
# -----------------------

class RenderBase(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: str
    style: Optional[StyleId] = None


class Draw(RenderBase):
    kind: Literal["draw"] = "draw"
    obj: ObjId
    # Optional for infinite lines: tkzDrawLine add=... style, etc.
    add: Optional[List[float]] = None  # [forward, backward] extensions


class DrawPoints(RenderBase):
    kind: Literal["draw_points"] = "draw_points"
    points: List[PointId]


class MarkAngles(RenderBase):
    kind: Literal["mark_angles"] = "mark_angles"
    angles: List[AngleSpec]
    which: Literal["interior", "exterior", "reflex"] = "interior"
    group: Optional[str] = None


class MarkSegments(RenderBase):
    kind: Literal["mark_segments"] = "mark_segments"
    segs: List[SegmentId]
    group: Optional[str] = None
    # Explicit tick count, taking priority over any count implied by `group`
    # (a "tickN" name or first-encounter order). Unlike the group-derived
    # count, which is capped by the renderers' fixed symbol palette, this
    # has no upper bound in either renderer. Always renders as plain
    # perpendicular tick marks — meaningless combined with a "parallelN"
    # group name (those always render as chevrons instead).
    ticks: Optional[int] = None

    @model_validator(mode="after")
    def _check_ticks_positive(self) -> "MarkSegments":
        if self.ticks is not None and self.ticks < 1:
            raise ValueError("MarkSegments.ticks must be >= 1")
        return self


class MarkArcs(RenderBase):
    """Congruence tick marks across an arc: short strokes across the curve
    (radial on a circular arc), centered on the arc's own midpoint.

    Mirrors MarkSegments field-for-field and SHARES ITS `group` NAMESPACE:
    a group name used by both a MarkSegments op and a MarkArcs op resolves
    to the same group index on both, so "this chord is congruent to this
    arc" reads correctly. Caveat: shared INDEX, not glyph. Indices 1-3
    render identically on both (1/2/3 strokes); from index 4 on, a segment
    switches to the renderers' slash-mark palette ("s", "s|", "s||"), while
    an arc, which has no slash form, just draws N plain ticks.

    `arcs` may name an `arc_center_start_end` or a `sector_center_start_end`.
    For a SECTOR the ticks go on its CURVED EDGE ONLY — never on either of
    its two straight radii. Elliptical variants
    (`elliptical_arc_center_start_end`, `elliptical_sector_center_start_end`)
    are supported too: the ticks follow the ellipse's own normal at the
    parametric midpoint, spaced evenly by arc length.

    A "parallelN" group name is meaningless here (parallelism is not an arc
    property) — it still resolves to N, rendered as N plain ticks, never as
    the chevrons MarkSegments would draw for that name.
    """
    kind: Literal["mark_arcs"] = "mark_arcs"
    arcs: List[ObjId]
    group: Optional[str] = None
    # Explicit tick count, taking priority over any count implied by `group`.
    # Same semantics as MarkSegments.ticks: no upper bound in either renderer.
    ticks: Optional[int] = None

    @model_validator(mode="after")
    def _check_ticks_positive(self) -> "MarkArcs":
        if self.ticks is not None and self.ticks < 1:
            raise ValueError("MarkArcs.ticks must be >= 1")
        return self


LabelDirection = Literal[
    "auto", "above", "below", "left", "right",
    "above left", "above right", "below left", "below right",
]


class LabelPoint(RenderBase):
    kind: Literal["label_point"] = "label_point"
    p: PointId
    text: Optional[str] = None
    pos: LabelDirection = "auto"
    show_coords: bool = False


class LabelAngle(RenderBase):
    kind: Literal["label_angle"] = "label_angle"
    angle: AngleSpec
    text: str
    pos: Optional[float] = None  # tkz label pos fraction if you want
    # Which side of the vertex the label sits on. "reflex" puts it on the major
    # side, to go with MarkAngles(which="reflex"); a/b order does not matter.
    which: Literal["interior", "reflex"] = "interior"


class LabelSegment(RenderBase):
    kind: Literal["label_segment"] = "label_segment"
    seg: SegmentId
    text: str
    pos: Optional[float] = Field(None, description="Fraction along the segment or arc from 0 to 1")
    direction: LabelDirection = "auto"

    def validate_position(self) -> None:
        """Validate new authoring while keeping older stored diagrams readable."""
        if self.pos is not None and not 0 <= self.pos <= 1:
            raise ValueError(
                f"LabelSegment pos={self.pos} for '{self.seg}' must be a finite fraction "
                "from 0 to 1 along the segment or arc. Use 0.5 for the midpoint. "
                "Angles in degrees are invalid."
            )


class LabelFreeText(RenderBase):
    """Place text at coordinates, a shape center or a preferred interior corner.

    Exactly one of ``at``, ``centroid_of`` or ``corner_of`` must be set.
    ``text`` follows the same LaTeX notation as other labels (^{}, _{}, \\pi, etc.).
    """
    kind: Literal["label_free_text"] = "label_free_text"
    text: str
    at: Optional[List[float]] = None       # [x, y] in construction coordinates
    centroid_of: Optional[ObjId] = None
    corner_of: Optional[ObjId] = None

    @property
    def shape_id(self) -> Optional[ObjId]:
        return self.corner_of if self.corner_of is not None else self.centroid_of

    @model_validator(mode="after")
    def _check_exactly_one(self) -> "LabelFreeText":
        if sum(v is not None for v in (self.at, self.centroid_of, self.corner_of)) != 1:
            raise ValueError("LabelFreeText requires exactly one of 'at', 'centroid_of' or 'corner_of'")
        return self


class PrismBaseLabel(LabelFreeText):
    """Render-only label. The first corner joins the two visible base edges.

    Kept out of the authored RenderOp union. TikZ handles it as free text.
    """
    corners: tuple[str, str, str]
    covering_faces: tuple[str, str]


class LabelAlongArc(RenderBase):
    """Text laid out along an arc, one rotated glyph at a time.

    Distinct from LabelSegment's existing arc handling, which places a
    single upright label near the arc's midpoint: this one follows the
    curve, glyph by glyph.

    `arc` may name an `arc_center_start_end` or a `sector_center_start_end`;
    for a sector the text follows its CURVED EDGE ONLY. Elliptical variants
    (`elliptical_arc_center_start_end`, `elliptical_sector_center_start_end`)
    are supported too: glyph spacing is arc length along the offset curve.

    Fallback: a `text` that cannot be split into glyphs — anything the
    mathtext engine owns (LaTeX commands, $...$, fractions, Greek letters)
    or anything carrying a sub/superscript — degrades to a single unrotated
    label at the arc anchor, plus a warning, rather than silently dropping
    the un-layoutable part. Both backends apply the identical gate, so the
    same IR never curves on one backend and not the other.

    Rendering carries no new dependencies: SVG emits one rotated <text> per
    glyph inside a wrapper <g>, TikZ one `\\node[rotate=...]` per glyph. No
    SVG <textPath>, no TikZ `decorations.text` library, no preamble change.
    """
    kind: Literal["label_along_arc"] = "label_along_arc"
    arc: ObjId
    text: str
    # Which radial side of the curve the glyphs sit on.
    side: Literal["outside", "inside"] = "outside"
    # Fraction along the arc's CCW sweep the string is CENTERED on. 0.5 is
    # the midpoint arc_label_anchor() uses. Not clamped away from the
    # endpoints: pos=0 centers the string on the start point, so half of it
    # overhangs before the arc begins.
    pos: float = 0.5
    # None = auto: glyph tops point away from the center on the upper half
    # of the circle and toward it on the lower half, so text on the bottom
    # of a circle reads right-side up rather than upside down. One decision
    # for the whole string, taken at the anchor angle. True/False force tops
    # inward/outward — useful for a sweep crossing the horizontal, where no
    # single auto choice is right everywhere, or for deliberate seal-style
    # text.
    flip: Optional[bool] = None

    @model_validator(mode="after")
    def _check_pos_in_range(self) -> "LabelAlongArc":
        if not (0.0 <= self.pos <= 1.0):
            raise ValueError("LabelAlongArc.pos must be in [0, 1]")
        return self


class MarkRightAngles(RenderBase):
    """Emits the square symbol at each angle. Distinct from MarkAngles (arc)."""
    kind: Literal["mark_right_angles"] = "mark_right_angles"
    angles: List[AngleSpec]


class Fill(RenderBase):
    """Fill a closed object (polygon, triangle, circle) with optional opacity.

    If ``holes`` is non-empty the fill is rendered with the even-odd rule so
    each hole-shape punches a transparent cutout in the outer ``obj`` shape.
    """
    kind: Literal["fill"] = "fill"
    obj: ObjId
    holes: List[ObjId] = Field(default_factory=list)
    opacity: float = 1.0


class DrawBrace(RenderBase):
    """Curly brace spanning two literal points, for composite connectors and
    tape-diagram/number-bond-style groupings.

    Like ``LabelFreeText.at``, ``p1``/``p2`` are literal [x, y] construction
    coordinates with no dependency on any defined geometric object.
    """
    kind: Literal["draw_brace"] = "draw_brace"
    p1: List[float]          # [x, y] in construction coordinates
    p2: List[float]          # [x, y] in construction coordinates
    direction: Literal["left", "right", "up", "down"] = "up"
    label: Optional[str] = None   # optional text centered at the brace's tip
    width: float = 0.3       # perpendicular distance from p1-p2 to the brace's tip, in
                             # construction units. Must match render_util.BRACE_WIDTH's
                             # value -- duplicated here (rather than imported) to avoid a
                             # circular import, since render_util.py already imports this
                             # module; render_util.brace_quadratic_points() itself still
                             # owns the real default for any caller that skips this field.


class OrderedPolygon(BaseModel):
    """An opaque filled polygon that carries its own stroke and is painted in
    strict list order, so painter's-algorithm stacks hide what is behind a face.

    Unlike ``Fill`` + ``Draw`` (every fill is hoisted before every stroke),
    each OrderedPolygon paints its fill and its outline together, at its own
    position among the draw-layer operations. ``fill`` and ``stroke`` are
    color-layer strings (named, ``#rrggbb``/``#rgb``, ``rgb(...)``,
    ``hsv(...)``, xcolor mixes); the fill is always opaque. ``points`` are ids
    of defined points, in boundary order.

    ``stroke_width``: ``None`` (the default) is each backend's ordinary draw
    width, the width a plain ``Draw`` gets (SVG 1.5 px; TikZ tkz-euclide's
    ``line style``); the units differ, so no one number can match both.
    ``"thin"`` / ``"thick"`` are the backends' ordinary thin / thick widths
    (what a ``thin`` / ``thick`` draw style gives); a number is used as-is
    (px in SVG, pt in TikZ, like a style's ``line_width``).

    Deliberately NOT a member of ``RenderOp``: it is emitted by registry
    ``lower_draw`` hooks (``derived.Lowering``), never authored in JSON, so
    the LLM-facing schemas and prompts are unchanged.
    """
    model_config = ConfigDict(extra="forbid")
    kind: Literal["ordered_polygon"] = "ordered_polygon"
    points: List[PointId] = Field(min_length=3)
    fill: str
    stroke: str = "black"
    stroke_width: Optional[Union[float, Literal["thin", "thick"]]] = None


RenderOp = Annotated[
    Union[
        Draw, DrawPoints, Fill, DrawBrace,
        MarkAngles, MarkRightAngles, MarkSegments, MarkArcs,
        LabelPoint, LabelAngle, LabelSegment, LabelFreeText, LabelAlongArc,
    ],
    Field(discriminator="kind")
]


# -----------------------
# Top-level IR
# -----------------------

class DiagramIR(BaseModel):
    model_config = ConfigDict(extra="forbid")

    params: Optional[Params] = None
    canvas: Optional[Canvas] = None

    define: List[DefStmt]
    checks: List[Check] = Field(default_factory=list)
    render: List[RenderOp] = Field(default_factory=list)
    pending_angle_pairs: List[PendingAnglePair] = Field(default_factory=list)

    styles: Dict[str, Dict[str, Union[str, int, float, bool]]] = Field(default_factory=dict)
