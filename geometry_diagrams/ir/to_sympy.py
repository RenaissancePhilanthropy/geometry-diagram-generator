from __future__ import annotations

import ast
import functools
import math
import operator
from graphlib import CycleError, TopologicalSorter
from random import Random
from typing import Any, Callable

import sympy as sp
import sympy.geometry as spg

from . import ir
from .derived import REGISTRY as DERIVED_REGISTRY, effective_defs
from .conic_kernel import (
    CoincidentConicsError, EllipseFrame, intersect_conics, line_ellipse_crossings, tangent_touch_points,
    touch_point_for_line,
)
from .errors import (
    ExprEvalError, IntersectionError, IRCompileError, PickError, UndefinedRefError,
)
from .refs import def_references

# Symbol table: maps definition id -> SymPy geometry object
SymTable = dict[str, Any]

# Tolerance for CircleTangentAt's degeneracy checks: how far the tangency point
# may sit off the reference circle's boundary, and how close the new radius may
# come to the reference radius before an internal tangency counts as the same
# circle. Anything larger is a contradiction, not floating-point noise.
CIRCLE_TANGENT_TOL = 1e-6

# Angular slack (in degrees) allowed when deciding whether a point lies within
# an arc's/sector's sweep, so that a point landing exactly on a sweep endpoint
# counts as inside despite floating-point noise. Shared by the intersection
# sweep filter here and by checks.py's containment test, so the two can never
# disagree about a boundary point.
SWEEP_TOL_DEG = 1e-6

# How far off an arc's/sector's radius a candidate point may sit and still count
# as lying on its curved edge, when a pick rule asks. Candidates reaching a pick
# rule come from an exact SymPy intersection, so this only absorbs float noise —
# checks.py deliberately uses its own (looser) check tolerance instead.
PICK_ON_ARC_TOL = 1e-9

# Near-tangency handling for circle x circle and line x circle intersections.
# SymPy rounds float coordinates/radii to fractions when it builds an object, so
# objects that are tangent by construction land on either side of exact tangency
# at random: no points, or two points ~1e-8 apart. Gaps are relative to
# L = max(radii, centre distance, largest coordinate); the perturbation scales
# with coordinate magnitude, not just object size.
INTERSECT_TANGENT_TOL = 1e-9   # gap (a length) at or below which "disjoint" means tangent
INTERSECT_MERGE_TOL = 1e-7     # two candidates closer than this are one point
# Tolerance for "is this candidate on that object" in pick rules and for a side
# pick accepting a lone candidate lying on its line.
PICK_CONTAINS_TOL = 1e-7


class Arc:
    """Marker type for a circular arc in the symbol table.

    SymPy has no native Arc type, so we store this lightweight wrapper.
    ``center``, ``start``, ``end`` are SymPy ``Point`` objects, and
    ``radius`` is a numeric (sympy expression) = ``center.distance(start)``.
    The arc sweeps counter-clockwise from ``start`` to the point where the
    ray ``center → end`` meets the circle.
    """

    __slots__ = ("center", "start", "end", "radius", "reflex")

    def __init__(self, center: spg.Point, start: spg.Point, end: spg.Point, radius: Any, reflex: bool = False):
        self.center = center
        self.start = start
        self.end = end
        self.radius = radius
        self.reflex = reflex

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"Arc(center={self.center}, start={self.start}, end={self.end}, r={self.radius})"


class Sector:
    """Marker type for a closed circular sector in the symbol table.

    Represents the pie-slice region (center + arc). Like Arc, SymPy has no
    native Sector type. Fields mirror Arc but the object is treated as a
    closed fillable region rather than just the curved edge.
    """

    __slots__ = ("center", "start", "end", "radius", "reflex")

    def __init__(self, center: spg.Point, start: spg.Point, end: spg.Point, radius: Any, reflex: bool = False):
        self.center = center
        self.start = start
        self.end = end
        self.radius = radius
        self.reflex = reflex

    def __repr__(self) -> str:  # pragma: no cover
        return f"Sector(center={self.center}, start={self.start}, end={self.end}, r={self.radius})"


class EllipticalArc:
    """Marker type for an elliptical arc in the symbol table.

    Mirrors Arc, but with independent horizontal/vertical radii
    (``hradius``, ``vradius``) instead of a single circular ``radius``.
    """

    __slots__ = ("center", "start", "end", "hradius", "vradius", "reflex")

    def __init__(
        self,
        center: spg.Point,
        start: spg.Point,
        end: spg.Point,
        hradius: Any,
        vradius: Any,
        reflex: bool = False,
    ):
        self.center = center
        self.start = start
        self.end = end
        self.hradius = hradius
        self.vradius = vradius
        self.reflex = reflex

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return (
            f"EllipticalArc(center={self.center}, start={self.start}, end={self.end}, "
            f"hradius={self.hradius}, vradius={self.vradius}, reflex={self.reflex})"
        )


class EllipticalSector:
    """Marker type for a closed elliptical sector in the symbol table.

    Mirrors Sector, but with independent horizontal/vertical radii
    (``hradius``, ``vradius``) instead of a single circular ``radius``.
    """

    __slots__ = ("center", "start", "end", "hradius", "vradius", "reflex")

    def __init__(
        self,
        center: spg.Point,
        start: spg.Point,
        end: spg.Point,
        hradius: Any,
        vradius: Any,
        reflex: bool = False,
    ):
        self.center = center
        self.start = start
        self.end = end
        self.hradius = hradius
        self.vradius = vradius
        self.reflex = reflex

    def __repr__(self) -> str:  # pragma: no cover
        return (
            f"EllipticalSector(center={self.center}, start={self.start}, end={self.end}, "
            f"hradius={self.hradius}, vradius={self.vradius}, reflex={self.reflex})"
        )


class RotatedEllipse:
    """Marker type for a tilted full ellipse in the symbol table.

    Deliberately NOT an ``spg.Ellipse``: SymPy's ellipse is axis-aligned by
    construction, so a subclass would make every ``isinstance(obj,
    spg.Ellipse)`` site (and SymPy's own ``intersection``/``tangent_lines``/
    ``contains``) silently answer for the untilted ellipse. A site that has
    not been taught about this type falls through to its unsupported-type
    branch instead.

    ``center`` is an ``spg.Point``; ``hradius`` / ``vradius`` are SymPy
    numbers (the semi-axis along the rotation and the one perpendicular to
    it); ``rotation`` is a Python float in radians, counter-clockwise from +x
    to the ``hradius`` axis, never an exact SymPy angle (exact angles that do
    not simplify stall SymPy). A rotation of exactly 0 never builds this
    type: it compiles to today's ``spg.Ellipse``.

    The rotation math lives in ``frame`` (a ``conic_kernel.EllipseFrame``, the
    one home of it); the methods below delegate. ``to_local`` / ``to_world`` map
    between world coordinates and the ellipse's own frame (origin at the center,
    u along ``hradius``), and the parametric angle t is measured in that frame
    from the ``hradius`` axis,
    ``point_at(t) = center + R(rotation) (hr cos t, vr sin t)``.
    """

    __slots__ = ("center", "hradius", "vradius", "rotation", "frame")

    def __init__(self, center: spg.Point, hradius: Any, vradius: Any, rotation: float):
        self.center = center
        self.hradius = hradius
        self.vradius = vradius
        self.rotation = float(rotation)
        self.frame = EllipseFrame(
            float(center.x.evalf()), float(center.y.evalf()),
            float(sp.N(hradius)), float(sp.N(vradius)), self.rotation,
        )

    @property
    def rotation_deg(self) -> float:
        return math.degrees(self.rotation)

    def to_local(self, x: float, y: float) -> tuple[float, float]:
        return self.frame.to_local(x, y)

    def to_world(self, u: float, v: float) -> tuple[float, float]:
        return self.frame.to_world(u, v)

    def point_at(self, t: float) -> tuple[float, float]:
        """World point at parametric angle t (measured from the hradius axis)."""
        return self.frame.point_at(t)

    def param_of(self, x: float, y: float) -> float:
        """Parametric angle of a world point (the inverse of ``point_at`` on the curve)."""
        return self.frame.param_of(x, y)

    def boundary_gap(self, x: float, y: float) -> float:
        """Signed length-based gap of a world point from the curve (``f / |grad f|``,
        positive outside; see ``EllipseFrame.boundary_gap``)."""
        return self.frame.boundary_gap(x, y)

    def half_widths(self) -> tuple[float, float]:
        """Half-width and half-height of the axis-aligned box around the curve."""
        return self.frame.half_widths()

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return (
            f"RotatedEllipse(center={self.center}, hradius={self.hradius}, "
            f"vradius={self.vradius}, rotation={self.rotation!r})"
        )


# Full ellipses of either compiled form, for sites whose answer does not
# depend on the tilt (radii, area, perimeter, center).
FULL_ELLIPSE_TYPES = (spg.Ellipse, RotatedEllipse)  # spg.Ellipse covers Circle


# ---------------------------------------------------------------------------
# Angular sweep helpers (shared with checks.py)
# ---------------------------------------------------------------------------

def angle_about_deg(point: spg.Point, cx: float, cy: float) -> float:
    """Polar angle of `point` about the center (cx, cy), in [0, 360)."""
    px, py = float(point.x.evalf()), float(point.y.evalf())
    return math.degrees(math.atan2(py - cy, px - cx)) % 360.0


def angle_within_sweep(
    theta_deg: float,
    start_deg: float,
    end_deg: float,
    tol_deg: float = SWEEP_TOL_DEG,
) -> bool:
    """Is `theta_deg` inside the counter-clockwise sweep `start_deg` → `end_deg`?

    Both endpoints count as inside (within `tol_deg`). `end_deg` must already be
    unwrapped so that ``start_deg < end_deg <= start_deg + 360`` — exactly the
    form ``render_util.arc_params()`` returns.
    """
    span = end_deg - start_deg
    offset = (theta_deg - start_deg) % 360.0
    return offset <= span + tol_deg or offset >= 360.0 - tol_deg


SEMICIRCLE_SNAP_DEG = 1e-9


def snap_semicircle_deg(ccw_deg: float) -> float:
    """Snap a counter-clockwise sweep within float noise of 180 to exactly 180,
    so a diameter chord is a semicircle however its endpoint angles round."""
    return 180.0 if abs(ccw_deg - 180.0) < SEMICIRCLE_SNAP_DEG else ccw_deg


def snap_semicircle_rad(ccw_rad: float) -> float:
    """Radian twin of ``snap_semicircle_deg``."""
    return math.pi if abs(ccw_rad - math.pi) < math.radians(SEMICIRCLE_SNAP_DEG) else ccw_rad


def arc_sweep_degrees(arc: Arc | Sector) -> tuple[float, float, float, float]:
    """Return (cx, cy, start_deg, end_deg) for a circular arc/sector's CCW sweep.

    The canonical sweep computation for everything that is *not* rendering:
    the sweep filter and containment logic below, and ``checks.py``'s
    ``congruent_arcs`` validation. Mirrors ``render_util.arc_params()``'s
    reflex handling — including the endpoint swap that makes the traversal
    counter-clockwise — but is duplicated here deliberately: ``render_util``
    imports this module for the Arc/Sector marker types, so importing it back
    would be a circular import. Validation code belongs on this copy, not on
    the rendering one.

    The object's radius is deliberately not part of the return: a caller that
    needs it reads ``float(arc.radius.evalf())`` directly.
    """
    cx = float(arc.center.x.evalf())
    cy = float(arc.center.y.evalf())
    s_deg = angle_about_deg(arc.start, cx, cy)
    e_deg = angle_about_deg(arc.end, cx, cy)
    ccw = (e_deg - s_deg) % 360.0
    if ccw == 0:
        ccw = 360.0
    ccw = snap_semicircle_deg(ccw)
    # Swap endpoints iff the math-CCW traversal does NOT match the requested arc
    if (ccw <= 180.0) == bool(arc.reflex):
        s_deg, e_deg = e_deg, s_deg
    if e_deg <= s_deg:
        e_deg += 360.0
    return (cx, cy, s_deg, e_deg)


def _point_within_arc_sweep(point: spg.Point, arc: Arc | Sector) -> bool:
    """Does `point` fall within the angular sweep of a circular arc/sector?"""
    cx, cy, start_deg, end_deg = arc_sweep_degrees(arc)
    return angle_within_sweep(angle_about_deg(point, cx, cy), start_deg, end_deg)


def ellipse_boundary_gap(frame: EllipseFrame, x: float, y: float) -> float:
    """``frame.boundary_gap(x, y)`` (a length, positive outside), with a clean
    ``IRCompileError`` for an ellipse with a zero (or negative) radius instead
    of a ZeroDivisionError. The one containment metric for axis-aligned and
    tilted ellipses and elliptical arcs/sectors."""
    if not (frame.a > 0 and frame.b > 0):
        raise IRCompileError(
            "<containment>",
            f"ellipse has a non-positive radius (hradius={frame.a}, vradius={frame.b}); "
            "containment is undefined",
        )
    return frame.boundary_gap(x, y)


def point_on_arc(
    point: spg.Point, arc: Arc | Sector | EllipticalArc | EllipticalSector, tol: float,
) -> bool:
    """Is `point` on the curved edge of an arc/sector (circular or elliptical)
    — on its circle (within `tol` of the radius) or ellipse (within `tol` of
    it, as ``EllipseFrame.boundary_gap``, a length) and within its sweep?

    A sector's two straight radii and its filled interior are deliberately not
    part of this: a model that needs those has them as ordinary segments from
    the center to the start/end points. Shared by every caller that asks "does
    this point lie on this arc" — the `pick_on_object` rule below and
    ``checks.py``'s containment check.
    """
    if isinstance(arc, (EllipticalArc, EllipticalSector)):
        gap = ellipse_boundary_gap(arc_frame(arc), float(point.x.evalf()), float(point.y.evalf()))
        return abs(gap) < tol and _point_in_arc_sweep(point, arc)
    radius_error = abs(float(point.distance(arc.center).evalf()) - float(arc.radius.evalf()))
    return radius_error < tol and _point_within_arc_sweep(point, arc)


def _underlying_circle(obj: Any) -> Any:
    """Substitute the full underlying circle for a circular arc/sector.

    Any other object is returned unchanged, so callers can run the ordinary
    SymPy intersection machinery over the result.
    """
    if isinstance(obj, (Arc, Sector)):
        return spg.Circle(obj.center, obj.radius)
    return obj


def _f(v: Any) -> float:
    return float(sp.N(v, 17))


def _lift(x: float, y: float) -> spg.Point:
    """A SymPy point at float coordinates, kept as Floats.

    evaluate=False: the default would rationalize each Float through nsimplify (an
    mpmath pslq search, ~25 ms a point) into a plain base-10 Rational. Float() of
    either form is identical, but a lifted point is now a Float point, so a circle
    centred on one goes through the numeric kernel (_kernel_conic_pair) and exact
    predicates see Floats. A tangent point can differ by ~1e-8 from the rational
    route, far inside the tolerances the checks use.
    """
    return spg.Point(sp.Float(x, 17), sp.Float(y, 17), evaluate=False)


def _identity(x: float, y: float) -> tuple[float, float]:
    return x, y


def _frame_of(obj: Any) -> EllipseFrame:
    """The float frame of a circle, ellipse or tilted ellipse (rotation 0 for the SymPy kinds)."""
    if isinstance(obj, RotatedEllipse):
        return obj.frame
    return EllipseFrame(_f(obj.center.x), _f(obj.center.y), _f(obj.hradius), _f(obj.vradius))


def _is_conic(obj: Any) -> bool:
    return isinstance(obj, FULL_ELLIPSE_TYPES)


def _kernel_conic_pair(obj1: Any, obj2: Any) -> bool:
    """Does this circle/ellipse pair go through the numeric kernel? A tilted
    ellipse always does (SymPy cannot carry it), and so does a float-valued pair
    (SymPy rounds floats to fractions and either fails or takes seconds). An
    exact axis-aligned pair keeps SymPy's exact result, and circle x circle
    keeps its closed form."""
    if not (_is_conic(obj1) and _is_conic(obj2)):
        return False
    if isinstance(obj1, spg.Circle) and isinstance(obj2, spg.Circle):
        return False
    return any(isinstance(o, RotatedEllipse) or o.has(sp.Float) for o in (obj1, obj2))


def _kernel_intersection(obj1: Any, obj2: Any, did: str, id1: str, id2: str) -> list[spg.Point]:
    """Circle/ellipse intersection through the numeric kernel, lifted to Float points."""
    try:
        found = intersect_conics(
            _frame_of(obj1), _frame_of(obj2),
            tangent_tol=INTERSECT_TANGENT_TOL, merge_tol=INTERSECT_MERGE_TOL, ids=(id1, id2),
        )
    except CoincidentConicsError as exc:
        raise IntersectionError(did, f"no intersection points: {exc}") from exc
    return [_lift(x, y) for x, y in found]


def _line_tilted_ellipse_crossings(line: Any, ell: RotatedEllipse) -> list[spg.Point]:
    """Crossings of a line/segment/ray with a tilted ellipse (closed form in its frame)."""
    kind = "segment" if isinstance(line, spg.Segment) else "ray" if isinstance(line, spg.Ray) else "line"
    p, q = (_f(line.p1.x), _f(line.p1.y)), (_f(line.p2.x), _f(line.p2.y))
    scale = max(ell.frame.a, ell.frame.b, abs(ell.frame.cx), abs(ell.frame.cy), *map(abs, p), *map(abs, q))
    found = line_ellipse_crossings(ell.frame, p, q, kind=kind, slack=INTERSECT_TANGENT_TOL * scale)
    return [_lift(x, y) for x, y in found]


def _tangent_candidates(
    obj1: Any, obj2: Any, points: list[spg.Point], def_id: str, id1: str, id2: str,
) -> list[spg.Point]:
    """Reconcile circle x circle / line x circle/ellipse candidates with float noise.

    Well-separated results (1 point, or 2 distinct points) pass through unchanged.
    Two candidates closer than INTERSECT_MERGE_TOL collapse to one; no candidates
    within INTERSECT_TANGENT_TOL of tangency snap to the tangent point. Any other
    empty result raises an IntersectionError naming the case and the gap. Other
    object pairs, and empty results this cannot explain, return `points` unchanged.
    A line against a tilted ellipse is judged in the ellipse's own frame (the line's
    endpoints mapped in, the snapped point mapped back).
    """
    circle1, circle2 = isinstance(obj1, spg.Circle), isinstance(obj2, spg.Circle)
    if circle1 and circle2:
        c1x, c1y, r1 = _f(obj1.center.x), _f(obj1.center.y), _f(obj1.radius)
        c2x, c2y, r2 = _f(obj2.center.x), _f(obj2.center.y), _f(obj2.radius)
        d = math.hypot(c2x - c1x, c2y - c1y)
        scale = max(r1, r2, d, abs(c1x), abs(c1y), abs(c2x), abs(c2y))
    elif (
        isinstance(obj1, (spg.Line, spg.Segment, spg.Ray)) != isinstance(obj2, (spg.Line, spg.Segment, spg.Ray))
        and isinstance(obj1 if isinstance(obj2, (spg.Line, spg.Segment, spg.Ray)) else obj2, FULL_ELLIPSE_TYPES)
    ):
        line, ell = (obj1, obj2) if isinstance(obj2, FULL_ELLIPSE_TYPES) else (obj2, obj1)
        cx, cy = _f(ell.center.x), _f(ell.center.y)
        ha, va = _f(ell.hradius), _f(ell.vradius)
        ax, ay = _f(line.p1.x), _f(line.p1.y)
        bx, by = _f(line.p2.x), _f(line.p2.y)
        scale = max(ha, va, abs(cx), abs(cy), abs(ax), abs(ay), abs(bx), abs(by))
        back = _identity
        if isinstance(ell, RotatedEllipse):
            ax, ay = ell.to_local(ax, ay)
            bx, by = ell.to_local(bx, by)
            cx = cy = 0.0
            back = ell.to_world
    else:
        return points
    scale = scale or 1.0
    tol = INTERSECT_TANGENT_TOL * scale

    if len(points) == 2:
        (x0, y0), (x1, y1) = ((_f(p.x), _f(p.y)) for p in points)
        if math.hypot(x1 - x0, y1 - y0) <= INTERSECT_MERGE_TOL * scale:
            return [_lift((x0 + x1) / 2, (y0 + y1) / 2)]
        return points
    if points:
        return points

    def miss(why: str, gap: float) -> IntersectionError:
        return IntersectionError(
            def_id, f"no intersection points between {id1!r} and {id2!r}: {why} (gap {gap:.3g})"
        )

    if circle1 and circle2:
        if d <= tol:
            if abs(r1 - r2) <= tol:
                raise IntersectionError(
                    def_id, f"no intersection points between {id1!r} and {id2!r}: the circles are identical"
                )
            raise IntersectionError(
                def_id, f"no intersection points between {id1!r} and {id2!r}: the circles are concentric"
            )
        outer_gap = d - (r1 + r2)
        inner_gap = abs(r1 - r2) - d
        if abs(outer_gap) <= tol:
            return [_lift(c1x + (c2x - c1x) / d * r1, c1y + (c2y - c1y) / d * r1)]
        if outer_gap > tol:
            raise miss("the circles are disjoint", outer_gap)
        if abs(inner_gap) <= tol:
            (bx_, by_, br), (sx, sy) = ((c1x, c1y, r1), (c2x, c2y)) if r1 >= r2 else ((c2x, c2y, r2), (c1x, c1y))
            return [_lift(bx_ + (sx - bx_) / d * br, by_ + (sy - by_) / d * br)]
        if inner_gap > tol:
            raise miss("one circle is contained in the other", inner_gap)
        return points

    # Work in the ellipse's unit-circle frame: the line is tangent exactly when its
    # distance from the centre there is 1. For a circle (ha == va == r) the length
    # gap is dist - r; for an ellipse the length gap is between gap*min and gap*max
    # of the semi-axes, so the tolerance uses the larger one (never over-snaps).
    dx, dy = bx - ax, by - ay
    length = math.hypot(dx, dy)
    du, dv = dx / ha, dy / va
    q = du * du + dv * dv
    if length == 0 or q == 0:
        return points
    u0, v0 = (ax - cx) / ha, (ay - cy) / va
    t = -(u0 * du + v0 * dv) / q
    gap = math.hypot(u0 + t * du, v0 + t * dv) - 1.0
    if abs(gap) <= tol / max(ha, va):
        slack = tol / length
        if isinstance(line, spg.Segment) and not (-slack <= t <= 1 + slack):
            return points
        if isinstance(line, spg.Ray) and t < -slack:
            return points
        return [_lift(*back(ax + t * dx, ay + t * dy))]
    if gap > tol / max(ha, va):
        raise miss(f"the line misses the {'circle' if isinstance(ell, spg.Circle) else 'ellipse'} (disjoint)", gap * min(ha, va))
    return points


def _on_object(obj: Any, p: spg.Point) -> bool:
    """`obj.contains(p)`, plus a float-tolerant fallback for circles, lines, segments and
    rays: SymPy's exact containment rejects points computed in floating point. A tilted
    ellipse (no SymPy form) uses its length-based boundary gap."""
    px, py = _f(p.x), _f(p.y)
    if isinstance(obj, RotatedEllipse):
        cx, cy = _f(obj.center.x), _f(obj.center.y)
        scale = max(_f(obj.hradius), _f(obj.vradius), abs(cx), abs(cy), abs(px), abs(py)) or 1.0
        return abs(obj.boundary_gap(px, py)) <= PICK_CONTAINS_TOL * scale
    if obj.contains(p):
        return True
    if isinstance(obj, spg.Circle):
        cx, cy, r = _f(obj.center.x), _f(obj.center.y), _f(obj.radius)
        scale = max(r, abs(cx), abs(cy), abs(px), abs(py)) or 1.0
        return abs(math.hypot(px - cx, py - cy) - r) <= PICK_CONTAINS_TOL * scale
    if isinstance(obj, (spg.Line, spg.Segment, spg.Ray)):
        ax, ay, bx, by = _f(obj.p1.x), _f(obj.p1.y), _f(obj.p2.x), _f(obj.p2.y)
        dx, dy = bx - ax, by - ay
        length = math.hypot(dx, dy)
        if length == 0:
            return False
        scale = max(length, abs(ax), abs(ay), abs(px), abs(py))
        t = ((px - ax) * dx + (py - ay) * dy) / (length * length)
        slack = PICK_CONTAINS_TOL * scale / length
        if isinstance(obj, spg.Segment) and not (-slack <= t <= 1 + slack):
            return False
        if isinstance(obj, spg.Ray) and t < -slack:
            return False
        off_line = abs(dx * (py - ay) - dy * (px - ax)) / length
        return off_line <= PICK_CONTAINS_TOL * scale
    return False


def _lone_candidate_on_line(points: list[spg.Point], a: spg.Point, b: spg.Point) -> list[spg.Point]:
    """A side pick has nothing to choose when the only candidate (e.g. a snapped tangent
    point) lies on the line itself; accept it when it is within tolerance of that line."""
    if len(points) != 1:
        return []
    ax, ay, bx, by = _f(a.x), _f(a.y), _f(b.x), _f(b.y)
    px, py = _f(points[0].x), _f(points[0].y)
    length = math.hypot(bx - ax, by - ay)
    if length == 0:
        return []
    scale = max(length, abs(ax), abs(ay), abs(px), abs(py))
    off_line = abs((bx - ax) * (py - ay) - (by - ay) * (px - ax)) / length
    return list(points) if off_line <= PICK_CONTAINS_TOL * scale else []


def _intersection_points(obj1: Any, obj2: Any, did: str, id1: str, id2: str) -> list[spg.Point]:
    """Candidates for a pair the float probe could not settle: the numeric kernel
    for a circle/ellipse pair it owns and for a line against a tilted ellipse,
    SymPy's exact intersection for everything else."""
    if _kernel_conic_pair(obj1, obj2):
        return _kernel_intersection(obj1, obj2, did, id1, id2)
    for ell, other in ((obj1, obj2), (obj2, obj1)):
        if isinstance(ell, RotatedEllipse) and isinstance(other, (spg.Line, spg.Segment, spg.Ray)):
            return _tangent_candidates(obj1, obj2, _line_tilted_ellipse_crossings(other, ell), did, id1, id2)
    try:
        raw = obj1.intersection(obj2)
    except ValueError as exc:
        if "LinearEntity" in str(exc):
            raise IRCompileError(
                did,
                f"intersection failed: line/circle intersection received invalid arguments — "
                f"ensure the line is defined as a LineThrough, Ray, or Segment, not as two separate points "
                f"(underlying error: {exc})"
            ) from exc
        raise
    # SymPy may return the geometry object itself (not a list) when objects
    # are identical (e.g. two equal circles → Circle, not []).
    candidates = raw if isinstance(raw, list) else []
    points = [c for c in candidates if isinstance(c, spg.Point)]
    if not points and isinstance(obj1, spg.Line) and isinstance(obj2, spg.Line):
        overlap = all(_on_object(obj1, p) for p in obj2.points)
        reason = "coincident within tolerance" if overlap else "parallel"
        raise IntersectionError(
            did,
            f"no intersection points between {id1!r} and {id2!r}: the lines are {reason}, "
            "so there is no unique crossing."
        )
    return _tangent_candidates(obj1, obj2, points, did, id1, id2)


# ---------------------------------------------------------------------------
# Point transforms (shared by the point definitions and the image_of check)
# ---------------------------------------------------------------------------

def rotate_point(source: spg.Point, center: spg.Point, angle: Any) -> spg.Point:
    """``source`` rotated about ``center`` by ``angle`` radians, counter-clockwise
    positive. The one implementation behind ``point_rotate`` and ``image_of``."""
    return source.rotate(angle, center)


def reflect_point(source: spg.Point, across: Any, did: str) -> spg.Point:
    """``source`` reflected across a point (point symmetry) or a line, segment
    or ray (mirror). The one implementation behind ``point_reflect`` and
    ``image_of``."""
    if isinstance(across, spg.Point):
        # Point symmetry: 2*center - source
        return spg.Point(2 * across.x - source.x, 2 * across.y - source.y)
    if isinstance(across, spg.Line):
        return source.reflect(across)                  # Point.reflect(Line) — NOT Line.reflect(Point)
    if isinstance(across, (spg.Segment, spg.Ray)):
        return source.reflect(spg.Line(across.p1, across.p2))
    raise IRCompileError(did, f"point_reflect: 'across' must be a point or linear object, got {type(across).__name__}")


def dilate_point(source: spg.Point, center: spg.Point, k: Any) -> spg.Point:
    """``center + k*(source - center)``. The one implementation behind
    ``point_dilate`` and ``image_of``."""
    return spg.Point(
        center.x + k * (source.x - center.x),
        center.y + k * (source.y - center.y),
    )


def float_point_table(sym: dict) -> dict[str, tuple[float, float]]:
    """Every SymPy point of a compiled symbol table as id -> (x, y) floats: the table
    ``StructuredRunResult.sym_table`` holds and the evals' property checks read (hidden
    ``__`` helpers included)."""
    return {k: (float(v.x), float(v.y)) for k, v in sym.items() if isinstance(v, spg.Point)}


def compile_defs(
    diagram: ir.DiagramIR,
    *,
    rng: Random | None = None,
) -> SymTable:
    """
    Walk the effective definitions (diagram.define plus registry-synthesized
    ones, see derived.effective_defs) in topological order, compiling each
    DefStmt to a SymPy geometry object. Returns a symbol table mapping each
    definition's id to its resolved object. diagram itself is not modified.

    Args:
        diagram: The full DiagramIR.
        rng: RNG for PointFree / PointOnRandom. Defaults to Random(42).

    Raises:
        UndefinedRefError: A referenced id is not yet in the symbol table.
        IntersectionError: An intersection produced no usable points.
        PickError: A pick rule could not select a unique candidate.
        ExprEvalError: A string expression could not be evaluated.
    """
    if rng is None:
        rng = Random(42)

    canvas = diagram.canvas or ir.Canvas()
    params: dict[str, Any] = {}
    if diagram.params:
        for name, raw in diagram.params.assign.items():
            params[name] = _eval_expr(raw, {}, def_id="<params>")

    # Compile the effective view: authored definitions plus those registered
    # kinds synthesize (never written back into the authored IR).
    defs = effective_defs(diagram)
    all_ids = {stmt.id for stmt in defs}
    stmts_by_id = {stmt.id: stmt for stmt in defs}

    # Derived entities (polygon vertices, tangent-circle centers) are registered
    # in sym as a side effect of their owner, so any DefStmt that references one
    # needs to depend on the owner. The registry declares who owns what.
    derived_point_owner = DERIVED_REGISTRY.owner_map(defs)
    # Kinds whose derived names must be unique (prism corners) reject
    # collisions with authored ids or other constructions' derived ids here,
    # before any of them could silently shadow the other.
    DERIVED_REGISTRY.check_exclusive_ids(diagram.define)
    # Render operations that name such a kind's id where it cannot work (e.g.
    # filling a prism id) are rejected here too, before anything compiles.
    DERIVED_REGISTRY.check_render_refs(diagram)

    # Build dependency graph and sort topologically so forward references work.
    # Substitute derived point refs with their owning statement so the sort
    # correctly places that statement before any statement that uses them.
    # Predecessors are ordered by definition index (not set order) so the
    # compile order, and with it the shared RNG's consumption, is identical
    # across processes regardless of PYTHONHASHSEED.
    def_index: dict[str, int] = {}
    for i, stmt in enumerate(defs):
        def_index.setdefault(stmt.id, i)
    graph: dict[str, list[str]] = {}
    for stmt in defs:
        raw_refs = def_references(stmt)
        resolved = {derived_point_owner.get(r, r) for r in raw_refs} & all_ids
        graph[stmt.id] = sorted(resolved, key=lambda r: def_index[r])

    try:
        order = list(TopologicalSorter(graph).static_order())
    except CycleError as e:
        raise IRCompileError("<cycle>", f"Circular dependency in definitions: {e}") from e

    sym: SymTable = {}
    for sid in order:
        stmt = stmts_by_id[sid]
        obj = compile_one_attributed(stmt, sym, params, canvas, rng, all_def_ids=all_ids)
        sym[stmt.id] = obj
        DERIVED_REGISTRY.register_derived(stmt, obj, sym)

    return sym


def compile_one_attributed(
    stmt: ir.DefStmt,
    sym: SymTable,
    params: dict[str, Any],
    canvas: ir.Canvas,
    rng: Random,
    all_def_ids: set[str] | None = None,
) -> Any:
    """``_compile_one`` plus owner attribution: an IRCompileError raised for a
    synthesized definition (``_synthesized_by`` set) is re-raised as the same
    class with def_id = the owning authored statement, the detail kept in the
    message. Shared by ``compile_defs`` and the pydsl builder's incremental
    compile so both paths report identically."""
    try:
        return _compile_one(stmt, sym, params, canvas, rng, all_def_ids=all_def_ids)
    except IRCompileError as e:
        owner = getattr(stmt, "_synthesized_by", None)
        if owner is None or e.def_id == owner:
            raise
        detail = str(e)
        prefix = f"[{e.def_id}] "
        if detail.startswith(prefix):
            detail = detail[len(prefix):]
        raise type(e)(owner, f"derived '{stmt.id}' of '{owner}': {detail}") from e


def _trusted_polygon(vertices: list[spg.Point]) -> spg.Polygon:
    """A face of a ``trusted_faces`` kind (derived registry) as a SymPy
    Polygon WITHOUT ``Polygon.__new__``'s duplicate and collinearity pruning:
    on exact radical coordinates that pruning simplifies every vertex triple
    (seconds for a block stack's few hundred column tops). The kind
    guarantees its faces need no pruning, so the validating constructor would
    return the same vertices in the same order. The object is an ordinary
    ``Polygon`` (area, centroid, sides, containment all work)."""
    from sympy.geometry.entity import GeometryEntity

    return GeometryEntity.__new__(spg.Polygon, *vertices)


# ---------------------------------------------------------------------------
# Single-statement compiler
# ---------------------------------------------------------------------------

def _compile_one(
    stmt: ir.DefStmt,
    sym: SymTable,
    params: dict[str, Any],
    canvas: ir.Canvas,
    rng: Random,
    all_def_ids: set[str] | None = None,
) -> Any:
    did = stmt.id  # for error messages

    def ev(raw: int | float | str) -> sp.Basic:
        return _eval_expr(raw, params, def_id=did, sym=sym)

    def ref(obj_id: str) -> Any:
        return _resolve(sym, obj_id, def_id=did, all_def_ids=all_def_ids)

    entry = DERIVED_REGISTRY.get(stmt)
    if entry is not None and entry.compile is not None:
        # A registered kind that compiles itself (a solid: rectangular_prism,
        # block_stack), see derived.DerivedConstruction.compile.
        return entry.compile(stmt, ref, ev)

    for fname in _point_fields(type(stmt)):
        rid = getattr(stmt, fname)
        # An undefined id is left to the construction's own UndefinedRefError.
        if rid is not None and rid in sym and not isinstance(sym[rid], spg.Point):
            raise IRCompileError(
                did,
                f"{stmt.kind}: '{fname}' must be a point, got {type(sym[rid]).__name__} ({rid!r})",
            )

    match stmt:
        # --- Points ---
        case ir.PointFixed(x=x, y=y):
            return spg.Point(ev(x), ev(y))

        case ir.PointFree(hint_xy=hint):
            if hint is not None:
                return spg.Point(sp.S(hint[0]), sp.S(hint[1]))
            # Sample uniformly within canvas bounds
            x = rng.uniform(float(canvas.xmin), float(canvas.xmax))
            y = rng.uniform(float(canvas.ymin), float(canvas.ymax))
            return spg.Point(sp.Float(x), sp.Float(y))

        case ir.PointOn(on=on_id, how=how):
            obj = ref(on_id)
            return _point_on_object(obj, how, sym, rng, did, ev)

        case ir.PointMidpoint(p=p_id, q=q_id):
            p, q = ref(p_id), ref(q_id)
            if p == q:
                raise IRCompileError(
                    did,
                    f"point_midpoint: '{p_id}' and '{q_id}' resolved to the same point — "
                    f"check that they aren't both derived from the same construction"
                )
            return spg.Segment(p, q).midpoint

        case ir.PointBetween(a=a_id, b=b_id, ratio=ratio):
            a = ref(a_id)
            b = ref(b_id)
            t = sp.S(_parse_between_ratio(ratio))
            return spg.Point(a.x + t * (b.x - a.x), a.y + t * (b.y - a.y))

        case ir.PointFoot(source=source_id, onto=onto_id):
            source_pt = ref(source_id)
            onto_obj = ref(onto_id)
            # Project onto the underlying infinite line (works for Line/Segment/Ray)
            if isinstance(onto_obj, spg.Line):
                line = onto_obj
            elif isinstance(onto_obj, (spg.Segment, spg.Ray)):
                line = spg.Line(onto_obj.p1, onto_obj.p2)
            else:
                raise IRCompileError(did, f"point_foot: 'onto' must be a line/segment/ray, got {type(onto_obj).__name__}")
            perp = line.perpendicular_line(source_pt)
            candidates = line.intersection(perp)
            pts = [c for c in candidates if isinstance(c, spg.Point)]
            if not pts:
                raise IntersectionError(did, f"no foot from {source_id!r} onto {onto_id!r}")
            return pts[0]

        case ir.PointRotate(center=center_id, source=source_id, angle=angle):
            center = ref(center_id)
            if not isinstance(center, spg.Point):
                raise IRCompileError(
                    did, f"point_rotate: 'center' must be a point, got {type(center).__name__}"
                )
            return rotate_point(ref(source_id), center, ev(angle))

        case ir.PointReflect(source=source_id, across=across_id):
            return reflect_point(ref(source_id), ref(across_id), did)

        case ir.PointDilate(center=center_id, source=source_id, ratio=ratio):
            center = ref(center_id)
            source_pt = ref(source_id)
            if not isinstance(center, spg.Point):
                raise IRCompileError(
                    did, f"point_dilate: 'center' must be a point, got {type(center).__name__}"
                )
            return dilate_point(source_pt, center, ev(ratio))

        case ir.PointTriangleCenter(tri=tri_id, which=which):
            tri = ref(tri_id)
            if not hasattr(tri, which):
                raise IRCompileError(
                    did,
                    f"{which}: '{tri_id}' must be a triangle or polygon object (needs a "
                    f"'.{which}' property), got {type(tri).__name__}. Check that '{tri_id}' "
                    "was created by a triangle, polygon, or polygon_exterior op — not a "
                    "segment, line, or circle."
                )
            return getattr(tri, which)

        case ir.PointIntersection(obj1=obj1_id, obj2=obj2_id, pick=pick):
            if obj1_id == obj2_id:
                raise IRCompileError(did, f"cannot intersect '{obj1_id}' with itself — use two distinct objects")
            obj1, obj2 = ref(obj1_id), ref(obj2_id)
            operands = ((obj1_id, obj1), (obj2_id, obj2))
            # An arc/sector (circular or elliptical) intersects exactly where
            # its underlying full circle/ellipse does; the candidates are
            # narrowed to its sweep below.
            swept = [(oid, o) for oid, o in operands if isinstance(o, _ARC_LIKE)]
            obj1, obj2 = _underlying_conic(obj1), _underlying_conic(obj2)
            # Float gap check first: it is cheap, snaps near-tangent pairs, and names
            # disjoint/contained/concentric/identical cases without a SymPy solve.
            points = _tangent_candidates(obj1, obj2, [], did, obj1_id, obj2_id)
            if not points:
                points = _intersection_points(obj1, obj2, did, obj1_id, obj2_id)
            if not points:
                raise IntersectionError(did, f"no intersection points between {obj1_id!r} and {obj2_id!r}")
            if swept:
                within = [
                    p for p in points
                    if all(_point_in_arc_sweep(p, arc) for _, arc in swept)
                ]
                if not within:
                    which = " and ".join(repr(oid) for oid, _ in swept)
                    raise IntersectionError(
                        did,
                        f"{obj1_id!r} and {obj2_id!r} meet outside the sweep of {which}: "
                        f"the underlying circle(s) do intersect, but no intersection point "
                        f"lies on the drawn part of the arc/sector — widen the sweep, or "
                        f"intersect the full circle instead"
                    )
                points = within
            tangent_point = len(points) == 1 and any(isinstance(o, spg.Circle) for o in (obj1, obj2))
            return _apply_pick(points, pick, sym, did, canvas=canvas, lone_on_line_ok=tangent_point)

        case ir.PointAlias(ref=ref_id):
            return ref(ref_id)

        # --- Lines ---
        case ir.LineThrough(p=p_id, q=q_id):
            p, q = ref(p_id), ref(q_id)
            try:
                return spg.Line(p, q)
            except ValueError as exc:
                raise IRCompileError(
                    did,
                    f"line_through: '{p_id}' and '{q_id}' resolved to the same point — "
                    f"check that they aren't both derived from the same construction "
                    f"(e.g. two different objects' centers that happen to coincide) "
                    f"(underlying error: {exc})"
                ) from exc

        case ir.LineParallelThrough(through=through_id, to_line=line_id):
            line = ref(line_id)
            if not isinstance(line, (spg.Line, spg.Segment, spg.Ray)):
                raise IRCompileError(
                    did, f"line_parallel_through: 'to_line' must be a line/segment/ray, got {type(line).__name__}"
                )
            return line.parallel_line(ref(through_id))

        case ir.LinePerpendicularThrough(through=through_id, to_line=line_id):
            line = ref(line_id)
            if not isinstance(line, (spg.Line, spg.Segment, spg.Ray)):
                raise IRCompileError(
                    did, f"line_perpendicular_through: 'to_line' must be a line/segment/ray, got {type(line).__name__}"
                )
            return line.perpendicular_line(ref(through_id))

        case ir.LineAngleBisector(a=a_id, vertex=vertex_id, b=b_id):
            return _angle_bisector_line(ref(a_id), ref(vertex_id), ref(b_id), did)

        case ir.LineTangent(point=point_id, circle=circle_id, pick=pick):
            target = ref(circle_id)
            circle = _underlying_conic(target)
            if not isinstance(circle, FULL_ELLIPSE_TYPES):
                raise IRCompileError(
                    did, f"line_tangent: 'circle' must be a circle/ellipse/arc/sector, got {type(target).__name__}"
                )
            point = ref(point_id)
            if isinstance(circle, RotatedEllipse):
                tangents = _tilted_tangent_lines(circle, point)
            else:
                tangents = circle.tangent_lines(point)
            if not tangents:
                raise IntersectionError(did, f"no tangent lines from {point_id!r} to {circle_id!r}")
            if isinstance(target, _ARC_LIKE):
                # Tangent to the arc itself: its touch point must be on the
                # drawn sweep, not merely on the full circle/ellipse.
                tangents = [
                    t_line for t_line in tangents
                    if (tp := _tangent_touch_point(t_line, circle)) is not None
                    and _point_in_arc_sweep(tp, target)
                ]
                if not tangents:
                    raise IntersectionError(
                        did,
                        f"no tangent line from {point_id!r} touches {circle_id!r} within its sweep "
                        "(the tangents to the full curve touch outside the arc)",
                    )
            # Tangent lines are Line objects; apply pick treating them as Line candidates
            if pick is None:
                if len(tangents) == 1:
                    return tangents[0]
                raise PickError(did, f"ambiguous: {len(tangents)} tangent lines, no pick rule")
            # For tangents, PickIndex is the natural pick; spatial picks use touch point
            match pick:
                case ir.PickIndex(k=k):
                    if k >= len(tangents):
                        raise PickError(did, f"index {k} out of range for {len(tangents)} tangent lines")
                    return tangents[k]
                case ir.PickUpperOfLine(a=a_id, b=b_id) | ir.PickLowerOfLine(a=a_id, b=b_id):
                    a_pt = _resolve(sym, a_id, def_id=did)
                    b_pt = _resolve(sym, b_id, def_id=did)
                    sign_target = 1 if isinstance(pick, ir.PickUpperOfLine) else -1

                    def _touch_point(t_line):
                        return _tangent_touch_point(t_line, circle)

                    candidates = [
                        t for t in tangents
                        if (tp := _touch_point(t)) is not None
                        and float(_cross_sign(a_pt, b_pt, tp).evalf()) * sign_target > 0
                    ]
                    direction = "upper" if sign_target > 0 else "lower"
                    if not candidates:
                        raise PickError(did, f"no {direction} tangent relative to {a_id}→{b_id}")
                    return candidates[0]
                case ir.PickClosestTo(p=p_id):
                    ref_pt = _resolve(sym, p_id, def_id=did)

                    def _touch_point_2(t_line):
                        return _tangent_touch_point(t_line, circle)

                    scored = [
                        (tp.distance(ref_pt), t)
                        for t in tangents
                        if (tp := _touch_point_2(t)) is not None
                    ]
                    if not scored:
                        raise PickError(did, f"no tangent line has a resolvable touch point")
                    scored.sort(key=lambda pair: float(pair[0].evalf()))
                    return scored[0][1]
                case _:
                    return tangents[0]

        # --- Segments / Rays ---
        case ir.Segment(a=a_id, b=b_id):
            a, b = ref(a_id), ref(b_id)
            if a == b:
                raise IRCompileError(
                    did,
                    f"segment: '{a_id}' and '{b_id}' resolved to the same point — "
                    f"check that they aren't both derived from the same construction"
                )
            return spg.Segment(a, b)

        case ir.Ray(a=a_id, b=b_id):
            a, b = ref(a_id), ref(b_id)
            try:
                return spg.Ray(a, b)
            except ValueError as exc:
                raise IRCompileError(
                    did,
                    f"ray: '{a_id}' and '{b_id}' resolved to the same point — "
                    f"check that they aren't both derived from the same construction "
                    f"(underlying error: {exc})"
                ) from exc

        # --- Circles ---
        case ir.CircleCenterPoint(center=center_id, through=through_id):
            c, p = ref(center_id), ref(through_id)
            if c == p:
                raise IRCompileError(
                    did,
                    f"circle_center_point: center '{center_id}' and through-point '{through_id}' "
                    f"resolved to the same point (zero radius)"
                )
            return spg.Circle(c, c.distance(p))

        case ir.CircleCenterRadius(center=center_id, radius=radius):
            r = ev(radius)
            if float(r.evalf()) <= 0:
                raise IRCompileError(did, f"circle_center_radius: radius must be positive, got {r}")
            return spg.Circle(ref(center_id), r)

        case ir.CircleThrough3(a=a_id, b=b_id, c=c_id):
            a_pt, b_pt, c_pt = ref(a_id), ref(b_id), ref(c_id)
            if spg.Point.is_collinear(a_pt, b_pt, c_pt):
                raise IRCompileError(
                    did,
                    f"circle_through3: '{a_id}', '{b_id}', '{c_id}' are collinear (or coincident) — "
                    f"no circle passes through them"
                )
            return spg.Circle(a_pt, b_pt, c_pt)

        case ir.CircleTangentAt(circle=circle_id, point=point_id, radius=radius, tangency=tangency):
            ref_circle = ref(circle_id)
            if not isinstance(ref_circle, spg.Circle):
                raise IRCompileError(
                    did,
                    f"circle_tangent_at: '{circle_id}' must be a genuine circle, got "
                    f"{type(ref_circle).__name__} — an ellipse has no single radius to be tangent to"
                )
            r_new = ev(radius)
            r_new_f = float(r_new.evalf())
            if r_new_f <= 0:
                raise IRCompileError(did, f"circle_tangent_at: radius must be positive, got {r_new}")

            c_ref = ref_circle.center
            r_ref = ref_circle.radius
            r_ref_f = float(r_ref.evalf())
            touch = ref(point_id)
            reach = c_ref.distance(touch)
            reach_f = float(reach.evalf())
            if abs(reach_f - r_ref_f) > CIRCLE_TANGENT_TOL:
                raise IRCompileError(
                    did,
                    f"circle_tangent_at: point '{point_id}' is not on circle '{circle_id}' — "
                    f"it is {reach_f:.6g} from the center, but the radius is {r_ref_f:.6g}"
                )
            if tangency == "internal" and abs(r_new_f - r_ref_f) <= CIRCLE_TANGENT_TOL:
                raise IRCompileError(
                    did,
                    f"circle_tangent_at: internal tangency with radius {r_new_f:.6g} would be "
                    f"identical to circle '{circle_id}' — use a different radius"
                )
            # The center sits on the line through c_ref and the touch point, at
            # r_ref + r_new (external) or r_ref - r_new (internal) from c_ref.
            # A negative distance simply puts it on the far side of c_ref, which
            # is exactly the internal case where the new circle encloses the
            # reference one.
            signed = r_new if tangency == "external" else -r_new
            center = c_ref + (touch - c_ref) * ((r_ref + signed) / reach)
            return spg.Circle(center, r_new)

        # --- Arcs ---
        case ir.ArcCenterStartEnd(
            center=center_id, start=start_id, end=end_id, radius=radius, reflex=reflex, bulge_toward=bulge_id
        ):
            c, s, e = ref(center_id), ref(start_id), ref(end_id)
            if radius is None:
                r = c.distance(s)
                # `end` is only a direction: draw to the circle through `start`
                # (a start at the centre is a zero-radius arc, left as it was).
                if float(r.evalf()) > 0:
                    e = _snap_to_circle(c, e, r, did, "arc_center_start_end", "end")
            else:
                r = _explicit_arc_radius(ev(radius), did, "arc_center_start_end")
                s = _snap_to_circle(c, s, r, did, "arc_center_start_end", "start")
                e = _snap_to_circle(c, e, r, did, "arc_center_start_end", "end")
            if bulge_id is not None:
                r_f = float(r.evalf())
                reflex = _reflex_for_bulge_toward(c, s, e, r_f, r_f, ref(bulge_id), did, "arc_center_start_end")
            return Arc(center=c, start=s, end=e, radius=r, reflex=reflex)

        case ir.SectorCenterStartEnd(
            center=center_id, start=start_id, end=end_id, radius=radius, reflex=reflex, bulge_toward=bulge_id
        ):
            c, s, e = ref(center_id), ref(start_id), ref(end_id)
            if radius is None:
                r = c.distance(s)
                # `end` is only a direction: draw to the circle through `start`
                # (a start at the centre is a zero-radius arc, left as it was).
                if float(r.evalf()) > 0:
                    e = _snap_to_circle(c, e, r, did, "sector_center_start_end", "end")
            else:
                r = _explicit_arc_radius(ev(radius), did, "sector_center_start_end")
                s = _snap_to_circle(c, s, r, did, "sector_center_start_end", "start")
                e = _snap_to_circle(c, e, r, did, "sector_center_start_end", "end")
            if bulge_id is not None:
                r_f = float(r.evalf())
                reflex = _reflex_for_bulge_toward(c, s, e, r_f, r_f, ref(bulge_id), did, "sector_center_start_end")
            return Sector(center=c, start=s, end=e, radius=r, reflex=reflex)

        case ir.EllipticalArcCenterStartEnd(
            center=center_id, hradius=hradius, vradius=vradius, start=start_id, end=end_id,
            reflex=reflex, bulge_toward=bulge_id,
        ):
            c, s, e = ref(center_id), ref(start_id), ref(end_id)
            hr, vr = ev(hradius), ev(vradius)
            hr_f, vr_f = float(hr.evalf()), float(vr.evalf())
            if hr_f <= 0 or vr_f <= 0:
                raise IRCompileError(
                    did, f"elliptical_arc_center_start_end: hradius and vradius must be positive, got {hr}, {vr}"
                )
            s = _snap_to_ellipse(c, s, hr_f, vr_f, did, "elliptical_arc_center_start_end", "start")
            e = _snap_to_ellipse(c, e, hr_f, vr_f, did, "elliptical_arc_center_start_end", "end")
            if bulge_id is not None:
                reflex = _reflex_for_bulge_toward(
                    c, s, e, hr_f, vr_f, ref(bulge_id), did, "elliptical_arc_center_start_end"
                )
            return EllipticalArc(center=c, start=s, end=e, hradius=hr, vradius=vr, reflex=reflex)

        case ir.EllipticalSectorCenterStartEnd(
            center=center_id, hradius=hradius, vradius=vradius, start=start_id, end=end_id,
            reflex=reflex, bulge_toward=bulge_id,
        ):
            c, s, e = ref(center_id), ref(start_id), ref(end_id)
            hr, vr = ev(hradius), ev(vradius)
            hr_f, vr_f = float(hr.evalf()), float(vr.evalf())
            if hr_f <= 0 or vr_f <= 0:
                raise IRCompileError(
                    did, f"elliptical_sector_center_start_end: hradius and vradius must be positive, got {hr}, {vr}"
                )
            s = _snap_to_ellipse(c, s, hr_f, vr_f, did, "elliptical_sector_center_start_end", "start")
            e = _snap_to_ellipse(c, e, hr_f, vr_f, did, "elliptical_sector_center_start_end", "end")
            if bulge_id is not None:
                reflex = _reflex_for_bulge_toward(
                    c, s, e, hr_f, vr_f, ref(bulge_id), did, "elliptical_sector_center_start_end"
                )
            return EllipticalSector(center=c, start=s, end=e, hradius=hr, vradius=vr, reflex=reflex)

        # --- Ellipses ---
        case ir.EllipseCenterAxes(center=center_id, hradius=hradius, vradius=vradius, rotation_deg=rotation_deg):
            hr, vr = ev(hradius), ev(vradius)
            if float(hr.evalf()) <= 0 or float(vr.evalf()) <= 0:
                raise IRCompileError(
                    did, f"ellipse_center_axes: hradius and vradius must be positive, got {hr}, {vr}"
                )
            return _ellipse_or_tilted(ref(center_id), hr, vr, _rotation_rad(rotation_deg, ev, did))

        case ir.EllipseBBox(corner1=c1_id, corner2=c2_id):
            p1, p2 = ref(c1_id), ref(c2_id)
            center = spg.Point((p1.x + p2.x) / 2, (p1.y + p2.y) / 2)
            hr = sp.Abs(p2.x - p1.x) / 2
            vr = sp.Abs(p2.y - p1.y) / 2
            if float(hr.evalf()) < 1e-10 or float(vr.evalf()) < 1e-10:
                raise IRCompileError(did, "EllipseBBox: bounding box has zero width or height")
            return spg.Ellipse(center, hr, vr)

        case ir.EllipseFoci(focus1=f1_id, focus2=f2_id, major_axis=major_axis, through=through_id):
            f1, f2 = ref(f1_id), ref(f2_id)
            center = spg.Point((f1.x + f2.x) / 2, (f1.y + f2.y) / 2)
            c_dist = float(f1.distance(f2).evalf()) / 2  # focal distance c
            # Determine orientation
            dx = float((f2.x - f1.x).evalf())
            dy = float((f2.y - f1.y).evalf())
            if abs(dy) > 1e-9 and abs(dx) > 1e-9:
                raise IRCompileError(
                    did, f"EllipseFoci: foci must be axis-aligned (horizontal or vertical), "
                    f"got dx={dx:.4g}, dy={dy:.4g}"
                )
            horizontal = abs(dy) <= 1e-9  # foci on same horizontal line → major axis horizontal
            if major_axis is not None:
                a = float(ev(major_axis).evalf()) / 2
            else:
                p = ref(through_id)
                a = (float(f1.distance(p).evalf()) + float(f2.distance(p).evalf())) / 2
            b_sq = a ** 2 - c_dist ** 2
            if b_sq < 0:
                raise IRCompileError(did, "EllipseFoci: major axis too short (b² < 0)")
            b = b_sq ** 0.5
            if horizontal:
                return spg.Ellipse(center, sp.S(a), sp.S(b))
            else:
                return spg.Ellipse(center, sp.S(b), sp.S(a))

        case ir.EllipseCenterEccentricity(
            center=center_id, semi_major=semi_major, eccentricity=eccentricity, orientation=orientation,
            rotation_deg=rotation_deg,
        ):
            a = float(ev(semi_major).evalf())
            e = float(ev(eccentricity).evalf())
            if a <= 0:
                raise IRCompileError(did, f"EllipseCenterEccentricity: semi_major must be positive, got {a}")
            if not (0 <= e < 1):
                raise IRCompileError(did, f"EllipseCenterEccentricity: eccentricity must be in [0,1), got {e}")
            b = a * (1 - e ** 2) ** 0.5
            # A rotation turns today's figure (vertical keeps hradius = b).
            hr, vr = (sp.S(a), sp.S(b)) if orientation == "horizontal" else (sp.S(b), sp.S(a))
            return _ellipse_or_tilted(ref(center_id), hr, vr, _rotation_rad(rotation_deg, ev, did))

        # --- Higher-order shapes ---
        case ir.Triangle(a=a_id, b=b_id, c=c_id):
            a_pt, b_pt, c_pt = ref(a_id), ref(b_id), ref(c_id)
            result = spg.Triangle(a_pt, b_pt, c_pt)
            if not isinstance(result, spg.Polygon):
                raise IRCompileError(
                    did,
                    f"triangle: '{a_id}', '{b_id}', '{c_id}' are collinear or coincident — degenerate triangle"
                )
            return result

        case ir.Polygon(points=point_ids) if DERIVED_REGISTRY.is_trusted_face(stmt, sym):
            return _trusted_polygon([ref(pid) for pid in point_ids])

        case ir.Polygon(points=point_ids):
            pts = [ref(pid) for pid in point_ids]
            result = spg.Polygon(*pts)
            if not isinstance(result, spg.Polygon) or len(result.vertices) != len(pts):
                # Surface the local failure, including the last-first edge.
                # Opaque ids alone don't identify the corner in a Python script.
                detail = ""
                for i, pt in enumerate(pts):
                    before, after = pts[i - 1], pts[(i + 1) % len(pts)]
                    if spg.Point.is_collinear(before, pt, after):
                        detail = (
                            f". Check vertex {i + 1} at ({pt.x}, {pt.y}) and its neighbors "
                            f"({before.x}, {before.y}), ({after.x}, {after.y}). "
                            "Use distinct corners in perimeter order with a turn at each corner."
                        )
                        break
                raise IRCompileError(
                    did,
                    f"polygon: vertices {point_ids!r} are collinear or coincident — degenerate polygon{detail}"
                )
            return result

        case ir.PolylineOpen(points=point_ids):
            return [ref(pid) for pid in point_ids]

        case ir.PolygonExterior(a=a_id, b=b_id, ref=ref_id, sides=sides):
            a_pt = ref(a_id)
            b_pt = ref(b_id)
            ref_pt = ref(ref_id)
            if sides < 3:
                raise IRCompileError(did, f"polygon_exterior requires sides >= 3, got {sides}")
            cross = _cross_sign(a_pt, b_pt, ref_pt)
            cross_val = float(cross.evalf())
            if abs(cross_val) < 1e-10:
                raise IRCompileError(
                    did, f"ref point {ref_id!r} is on line {a_id!r}-{b_id!r}; cannot determine exterior side"
                )
            # We want the polygon on the OPPOSITE side from ref.
            # rot > 0 puts the polygon to the right of a→b; rot < 0 puts it to the left.
            # The rotation angle is the interior angle of a regular n-gon: (n-2)π/n.
            # Rotating prev2 around prev1 by this angle produces the correct next vertex.
            rot = sp.Rational(1, 1) if cross_val > 0 else sp.Rational(-1, 1)
            step = sp.Rational(sides - 2, sides) * sp.pi
            rot_angle = rot * step
            # Build vertices: start from a and b, then generate n-2 more
            # by rotating the last edge endpoint around the previous vertex
            vertices = [a_pt, b_pt]
            for _ in range(sides - 2):
                prev2 = vertices[-2]
                prev1 = vertices[-1]
                new_v = prev2.rotate(rot_angle, prev1)
                vertices.append(new_v)
            return spg.Polygon(*vertices)

        case ir.PolygonOnEdge(a=a_id, b=b_id, ref=ref_id):
            a_pt = ref(a_id)
            b_pt = ref(b_id)
            ref_pt = ref(ref_id)
            n = len(stmt.vertex_names)
            if len(stmt.side_lengths) != n - 1 or len(stmt.angles) != n:
                raise IRCompileError(
                    did,
                    f"polygon_on_edge: expected {n - 1} side_lengths and {n} angles for {n} vertices, "
                    f"got {len(stmt.side_lengths)}/{len(stmt.angles)}"
                )

            # Validate claimed base length if provided
            if stmt.claimed_base_length is not None:
                base_dist = float(a_pt.distance(b_pt).evalf())
                if abs(base_dist - stmt.claimed_base_length) > 1e-4:
                    raise IRCompileError(
                        did,
                        f"polygon_on_edge: claimed base length {stmt.claimed_base_length} "
                        f"does not match actual |{a_id}–{b_id}| = {base_dist:.6f}. "
                        f"Omit side_lengths[0] to let it be inferred automatically."
                    )

            # Determine orientation sign from ref_point
            cross = _cross_sign(a_pt, b_pt, ref_pt)
            cross_val = float(cross.evalf())
            if abs(cross_val) < 1e-10:
                raise IRCompileError(
                    did, f"ref_point {ref_id!r} lies on line {a_id!r}–{b_id!r}; cannot determine side"
                )
            # sign: +1 = CCW turns (polygon to LEFT of a→b)
            #       -1 = CW turns  (polygon to RIGHT of a→b)
            # We want polygon on OPPOSITE side from ref_point.
            # cross_val > 0 → ref is LEFT of a→b → polygon goes RIGHT → sign = -1
            # cross_val < 0 → ref is RIGHT of a→b → polygon goes LEFT → sign = +1
            sign = -1.0 if cross_val > 0 else 1.0

            # Numeric base coordinates
            ax = float(a_pt.x.evalf()); ay = float(a_pt.y.evalf())
            bx = float(b_pt.x.evalf()); by = float(b_pt.y.evalf())
            heading = math.degrees(math.atan2(by - ay, bx - ax))

            # Turtle walk from b, turning at each vertex and walking the non-base sides
            # vertices: [a, b, v2, v3, ..., v_{n-1}]
            # side_lengths: [b→v2, v2→v3, ..., v_{n-1}→a]  (N-1 values)
            vertices_pts = [a_pt, b_pt]
            x, y = bx, by
            for i in range(n - 1):
                # Turn at vertex i+1 (angles[i+1])
                exterior = sign * (180.0 - stmt.angles[i + 1])
                heading += exterior
                dx = stmt.side_lengths[i] * math.cos(math.radians(heading))
                dy = stmt.side_lengths[i] * math.sin(math.radians(heading))
                x += dx
                y += dy
                if i < n - 2:
                    vertices_pts.append(spg.Point(sp.Float(x), sp.Float(y)))

            result = spg.Polygon(*vertices_pts)
            if not isinstance(result, spg.Polygon) or len(result.vertices) != n:
                raise IRCompileError(
                    did,
                    f"polygon_on_edge: vertices collapsed — a 180° angle or repeated point made "
                    f"the {n}-vertex polygon degenerate"
                )
            return result

        case _:
            raise IRCompileError(did, f"unhandled definition kind: {stmt.kind!r}")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _rotation_rad(
    raw: int | float | str, ev: Callable[[int | float | str], sp.Basic], def_id: str = "?"
) -> float:
    """An ellipse's ``rotation_deg`` as float radians in [0, 2 pi). 0.0 (a
    literal 0, or a value that is 0 after ``% 360``, including a result that
    rounds up to 360) selects the exact axis-aligned path; nothing else is
    snapped to 0. A non-real or non-finite value is an ``IRCompileError``."""
    if isinstance(raw, (int, float)) and raw == 0:
        return 0.0
    value = sp.N(ev(raw))
    if not (value.is_real and value.is_finite):
        raise IRCompileError(def_id, f"ellipse rotation_deg must be a finite real number, got {raw!r}")
    degrees = float(value) % 360.0
    if degrees == 360.0:  # a tiny negative value: x % 360.0 rounds up to 360.0
        return 0.0
    return math.radians(degrees)


def _ellipse_or_tilted(center: spg.Point, hr: Any, vr: Any, rotation: float) -> Any:
    """Today's ``spg.Ellipse`` for rotation 0 (byte-identical output), else the
    tilted marker (which stays a marker for equal radii, keeping the start of
    its parametric angle)."""
    if rotation == 0.0:
        return spg.Ellipse(center, hr, vr)
    return RotatedEllipse(center, hr, vr, rotation)


def _eval_expr(
    raw: int | float | str,
    params: dict[str, Any],
    *,
    def_id: str,
    sym: "SymTable | None" = None,
) -> sp.Basic:
    """Evaluate a numeric or string expression to a SymPy value.

    Supports geometric functions length(A,B), radius(c), angle(A,B,C)
    when sym is provided. Raises ExprEvalError if a geometric function
    is called but sym is None. length()/radius() return exact values so
    distance-derived tangency stays exact; trig results that stay symbolic
    are converted to floats. Also supports sin/cos/tan/asin/acos/atan
    (radians in and out, no sym needed) alongside pi/sqrt/E. Note angle()
    returns DEGREES while PointRotate.angle and the trig functions use
    radians; convert with radians(...)/degrees(...).
    """
    if isinstance(raw, (int, float)):
        return sp.S(raw)

    import math as _math

    def _resolve_geo(arg: Any, label: str) -> Any:
        """Resolve a geo-function argument to an object in sym.

        sympify passes arguments as either SymPy Symbol objects (for
        unrecognised names) or as the value already bound in locals_map
        (for names that clash with SymPy builtins like Q or E).  We
        handle both cases: if arg is already a geometry object (i.e. it
        came through locals_map), return it directly; otherwise coerce
        to str and look it up in sym.
        """
        if sym is None:
            raise ExprEvalError(def_id, f"{label}() requires sym table (not available here)")
        # If arg is already a geometry object from sym, return it directly.
        if isinstance(arg, (spg.Point, spg.Circle, spg.Line, spg.Segment, spg.Ray,
                            spg.Triangle, spg.Polygon)):
            return arg
        key = str(arg)
        obj = sym.get(key)
        if obj is None:
            raise ExprEvalError(def_id, f"{label}(): unknown id {key!r}")
        return obj

    def _length(a_arg: Any, b_arg: Any) -> sp.Basic:
        if sym is None:
            raise ExprEvalError(def_id, "length() requires sym table (not available here)")
        a_pt = _resolve_geo(a_arg, "length")
        b_pt = _resolve_geo(b_arg, "length")
        return a_pt.distance(b_pt)

    def _radius(c_arg: Any) -> sp.Basic:
        if sym is None:
            raise ExprEvalError(def_id, "radius() requires sym table (not available here)")
        c_obj = _resolve_geo(c_arg, "radius")
        if not hasattr(c_obj, "radius"):
            raise ExprEvalError(def_id, f"radius(): {c_arg!r} is not a circle")
        return c_obj.radius

    def _angle(a_arg: Any, vertex_arg: Any, b_arg: Any) -> sp.Basic:
        """Non-reflex angle at vertex (degrees)."""
        if sym is None:
            raise ExprEvalError(def_id, "angle() requires sym table (not available here)")
        a_pt = _resolve_geo(a_arg, "angle")
        v_pt = _resolve_geo(vertex_arg, "angle")
        b_pt = _resolve_geo(b_arg, "angle")
        va_x = float((a_pt.x - v_pt.x).evalf())
        va_y = float((a_pt.y - v_pt.y).evalf())
        vb_x = float((b_pt.x - v_pt.x).evalf())
        vb_y = float((b_pt.y - v_pt.y).evalf())
        dot = va_x * vb_x + va_y * vb_y
        mag_a = _math.hypot(va_x, va_y)
        mag_b = _math.hypot(vb_x, vb_y)
        if mag_a < 1e-12 or mag_b < 1e-12:
            raise ExprEvalError(def_id, "angle(): degenerate angle — vertex coincides with a leg point")
        cos_theta = max(-1.0, min(1.0, dot / (mag_a * mag_b)))
        return sp.Float(_math.degrees(_math.acos(cos_theta)))

    locals_map: dict[str, Any] = {
        "pi": sp.pi,
        "sqrt": sp.sqrt,
        "E": sp.E,
        "sin": sp.sin,
        "cos": sp.cos,
        "tan": sp.tan,
        "asin": sp.asin,
        "acos": sp.acos,
        "atan": sp.atan,
        "radians": lambda x: sp.Float(_math.radians(float(sp.S(x).evalf()))),
        "degrees": lambda x: sp.Float(_math.degrees(float(sp.S(x).evalf()))),
        "length": _length,
        "radius": _radius,
        "angle": _angle,
        **params,
    }
    # Populate sym entries into locals so SymPy resolves identifier names
    # (including those that clash with SymPy builtins like Q, E, S) to the
    # geometry objects rather than SymPy internal objects.
    if sym is not None:
        locals_map.update(sym)
    try:
        tree = ast.parse(raw, mode="eval")
    except SyntaxError as exc:
        raise ExprEvalError(def_id, f"could not evaluate {raw!r}: {exc}") from exc
    try:
        result = sp.S(_safe_eval_node(tree.body, locals_map, def_id=def_id, raw=raw))
        # Non-algebraic results (sin(pi/7), asin(3/10)) would reach sympy's
        # intersection symbolically and can hang it, so make them numeric.
        if result.has(_TrigFunction, _InverseTrigFunction):
            result = sp.Float(result.evalf(17), 17)
        return result
    except ExprEvalError:
        raise
    except Exception as exc:
        raise ExprEvalError(def_id, f"could not evaluate {raw!r}: {exc}") from exc


from sympy.functions.elementary.trigonometric import (  # noqa: E402
    InverseTrigonometricFunction as _InverseTrigFunction,
    TrigonometricFunction as _TrigFunction,
)

# Expression-string evaluation is deliberately NOT done via sp.sympify(raw,
# locals=...): sympify compiles the string into a Python expression and
# eval()s it against a namespace that still exposes builtins (e.g.
# __import__), so an attacker-controlled string like
# "__import__('os').popen('...').read()" executes arbitrary code. Instead we
# walk a restricted AST ourselves, allowing only arithmetic, numeric
# literals, name lookups against locals_map, and calls to functions already
# present in locals_map (length/radius/angle/sqrt/trig/radians/degrees)
# — no attribute access, subscripting, or import machinery is reachable.
_SAFE_BINOPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Pow: operator.pow,
    ast.Mod: operator.mod,
}
_SAFE_UNARYOPS = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}


MAX_POW_EXPONENT = 1000


def _bounded_pow(base: Any, exponent: Any, *, def_id: str, raw: str) -> Any:
    """``base ** exponent`` with a numeric exponent capped at ``MAX_POW_EXPONENT``
    in magnitude (``9**9**9`` would otherwise never return) and a non-finite
    numeric result rejected."""
    if getattr(exponent, "is_number", False):
        try:
            too_big = abs(float(exponent)) > MAX_POW_EXPONENT
        except (TypeError, ValueError):
            too_big = False
        if too_big:
            raise ExprEvalError(
                def_id,
                f"could not evaluate {raw!r}: exponent larger than {MAX_POW_EXPONENT} in magnitude",
            )
    result = operator.pow(base, exponent)
    if getattr(result, "is_number", False):
        if result.has(sp.zoo, sp.oo, sp.nan, -sp.oo):
            finite = False
        else:
            try:
                finite = math.isfinite(float(result.evalf()))
            except TypeError:
                finite = True  # complex: not this guard's concern
            except (ValueError, OverflowError):
                finite = False
        if not finite:
            raise ExprEvalError(def_id, f"could not evaluate {raw!r}: result is not a finite number")
    return result


def _safe_eval_node(node: ast.AST, locals_map: dict[str, Any], *, def_id: str, raw: str) -> Any:
    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
            raise ExprEvalError(def_id, f"could not evaluate {raw!r}: unsupported literal {node.value!r}")
        return sp.S(node.value)
    if isinstance(node, ast.Name):
        if node.id in locals_map:
            return locals_map[node.id]
        raise ExprEvalError(def_id, f"could not evaluate {raw!r}: unknown identifier {node.id!r}")
    if isinstance(node, ast.BinOp) and type(node.op) in _SAFE_BINOPS:
        left = _safe_eval_node(node.left, locals_map, def_id=def_id, raw=raw)
        right = _safe_eval_node(node.right, locals_map, def_id=def_id, raw=raw)
        if isinstance(node.op, ast.Pow):
            return _bounded_pow(left, right, def_id=def_id, raw=raw)
        return _SAFE_BINOPS[type(node.op)](left, right)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _SAFE_UNARYOPS:
        operand = _safe_eval_node(node.operand, locals_map, def_id=def_id, raw=raw)
        return _SAFE_UNARYOPS[type(node.op)](operand)
    if isinstance(node, ast.Call):
        if not isinstance(node.func, ast.Name):
            raise ExprEvalError(def_id, f"could not evaluate {raw!r}: unsupported call target")
        if node.keywords:
            raise ExprEvalError(def_id, f"could not evaluate {raw!r}: keyword arguments not supported")
        func_name = node.func.id
        func = locals_map.get(func_name)
        if func is None or not callable(func):
            raise ExprEvalError(def_id, f"could not evaluate {raw!r}: unknown function {func_name!r}")
        args = [_safe_eval_node(a, locals_map, def_id=def_id, raw=raw) for a in node.args]
        return func(*args)
    raise ExprEvalError(
        def_id, f"could not evaluate {raw!r}: unsupported syntax ({type(node).__name__})"
    )


def _parse_between_ratio(ratio: float | str | None) -> float:
    """Convert a ratio spec to a float t in [0, 1]."""
    if ratio is None:
        return 0.5
    if isinstance(ratio, (int, float)):
        return float(ratio)
    # Parse "m:n" string
    parts = str(ratio).split(":")
    if len(parts) == 2:
        try:
            m, n = float(parts[0]), float(parts[1])
            return m / (m + n)
        except (ValueError, ZeroDivisionError):
            pass
    # Parse "a/b" fraction string
    parts = str(ratio).split("/")
    if len(parts) == 2:
        try:
            return float(parts[0]) / float(parts[1])
        except (ValueError, ZeroDivisionError):
            pass
    raise IRCompileError("<parse_ratio>", f"Cannot parse ratio {ratio!r}; expected float, 'M:N', or 'a/b'")


@functools.lru_cache(maxsize=None)
def _point_fields(stmt_cls: type) -> tuple[str, ...]:
    """Names of a definition class's fields declared as a bare ``PointId`` (or
    ``Optional[PointId]``): the slots that must resolve to a point. Read from
    the raw annotations, because ``PointId`` is a plain ``str`` alias and
    carries no type information once pydantic has resolved it."""
    names: list[str] = []
    for klass in reversed(stmt_cls.__mro__):
        for fname, ann in vars(klass).get("__annotations__", {}).items():
            if ann in ("PointId", "Optional[PointId]") and fname not in names:
                names.append(fname)
    return tuple(names)


def _resolve(sym: SymTable, ref_id: str, *, def_id: str, all_def_ids: set[str] | None = None) -> Any:
    """Look up ref_id in sym, raising UndefinedRefError if missing."""
    try:
        return sym[ref_id]
    except KeyError:
        if all_def_ids and ref_id in all_def_ids:
            raise UndefinedRefError(
                def_id,
                f"references '{ref_id}', which is defined later in the list — "
                f"move the definition of '{ref_id}' before '{def_id}'",
            )
        raise UndefinedRefError(def_id, f"references undefined id {ref_id!r}")


def _apply_pick(
    points: list[spg.Point2D],
    pick: ir.PickRule | None,
    sym: SymTable,
    def_id: str,
    canvas: ir.Canvas | None = None,
    lone_on_line_ok: bool = False,
) -> spg.Point2D:
    """Select one point from candidates using the pick rule.

    `lone_on_line_ok`: a side pick (upper/lower/same/opposite) accepts a single
    candidate lying on its line within tolerance. Set only for a tangent point from
    a circle intersection, which is on the line by definition."""
    if pick is None:
        if len(points) == 1:
            return points[0]
        # Auto-pick heuristic: prefer in-canvas, then closest to centroid of
        # previously-defined points. Known limitation: when both candidates are
        # in-bounds (e.g. two intersections of a vertical line with a circle),
        # the centroid tiebreaker picks the closest one to the current construction
        # center of mass — this is arbitrary and may not match the LLM's intent.
        # If the intended candidate matters, always provide an explicit pick rule.
        candidates = list(points)
        if canvas is not None:
            in_bounds = [
                p for p in points
                if float(canvas.xmin) <= float(p.x) <= float(canvas.xmax)
                and float(canvas.ymin) <= float(p.y) <= float(canvas.ymax)
            ]
            if len(in_bounds) == 1:
                return in_bounds[0]
            if in_bounds:
                candidates = in_bounds
        # Pick closest to centroid of previously-defined points
        existing_pts = [v for v in sym.values() if isinstance(v, spg.Point)]
        if existing_pts:
            cx = sum(float(p.x) for p in existing_pts) / len(existing_pts)
            cy = sum(float(p.y) for p in existing_pts) / len(existing_pts)
            centroid = spg.Point(sp.Float(cx), sp.Float(cy))
            return min(candidates, key=lambda p: float(p.distance(centroid).evalf()))
        return candidates[0]

    match pick:
        case ir.PickIndex(k=k):
            if k >= len(points):
                raise PickError(def_id, f"index {k} out of range for {len(points)} candidates")
            return points[k]

        case ir.PickClosestTo(p=ref_id):
            ref_pt = _resolve(sym, ref_id, def_id=def_id)
            return min(points, key=lambda pt: pt.distance(ref_pt))

        case ir.PickOnObject(obj=obj_id):
            obj = _resolve(sym, obj_id, def_id=def_id)
            if isinstance(obj, _ARC_LIKE):
                # Marker types have no .contains(); "on" an arc/sector means on
                # its curved edge, i.e. on its circle/ellipse and within its sweep.
                on = [p for p in points if point_on_arc(p, obj, PICK_ON_ARC_TOL)]
            else:
                on = [p for p in points if _on_object(obj, p)]
            if not on:
                raise PickError(def_id, f"no candidate lies on {obj_id!r}")
            return on[0]

        case ir.PickSameSide(line=(a_id, b_id), ref_point=ref_id):
            a = _resolve(sym, a_id, def_id=def_id)
            b = _resolve(sym, b_id, def_id=def_id)
            ref_pt = _resolve(sym, ref_id, def_id=def_id)
            ref_sign = _cross_sign(a, b, ref_pt)
            same = [p for p in points if (_cross_sign(a, b, p) * ref_sign) > 0] or (_lone_candidate_on_line(points, a, b) if lone_on_line_ok else [])
            if not same:
                raise PickError(def_id, f"no candidate on same side of ({a_id},{b_id}) as {ref_id!r}")
            return same[0]

        case ir.PickInsideTriangle(tri=tri_id):
            tri = _resolve(sym, tri_id, def_id=def_id)
            inside = [p for p in points if tri.encloses_point(p)]
            if not inside:
                raise PickError(def_id, f"no candidate inside triangle {tri_id!r}")
            return inside[0]

        case ir.PickBetween(a=a_id, b=b_id):
            a_pt = _resolve(sym, a_id, def_id=def_id)
            b_pt = _resolve(sym, b_id, def_id=def_id)
            if a_pt == b_pt:
                raise PickError(def_id, f"pick_between: '{a_id}' and '{b_id}' resolved to the same point")
            seg = spg.Segment(a_pt, b_pt)
            between = [p for p in points if _on_object(seg, p)]
            if not between:
                direction = b_pt - a_pt
                seg_len_sq = float((direction.x**2 + direction.y**2).evalf())
                def _param(p) -> float:
                    if seg_len_sq < 1e-12:
                        return 0.0
                    dp = p - a_pt
                    return float((dp.x * direction.x + dp.y * direction.y).evalf()) / seg_len_sq

                if points:
                    ts = [_param(p) for p in points]
                    nearest_t = min(ts, key=lambda t: min(abs(t), abs(t - 1)))
                    if nearest_t < 0:
                        extra = f" (nearest candidate is before {a_id!r}, t\u2248{nearest_t:.2f})"
                    else:
                        extra = f" (nearest candidate is beyond {b_id!r}, t\u2248{nearest_t:.2f})"
                else:
                    extra = " (no intersection candidates at all)"
                raise PickError(def_id, f"no candidate lies between {a_id!r} and {b_id!r}{extra}")
            return between[0]

        case ir.PickBeyond(from_point=from_id, past_point=past_id):
            from_pt = _resolve(sym, from_id, def_id=def_id)
            past_pt = _resolve(sym, past_id, def_id=def_id)
            def _is_beyond(p: spg.Point) -> bool:
                dx_dir = float((past_pt.x - from_pt.x).evalf())
                dy_dir = float((past_pt.y - from_pt.y).evalf())
                dx_p   = float((p.x - past_pt.x).evalf())
                dy_p   = float((p.y - past_pt.y).evalf())
                return dx_dir * dx_p + dy_dir * dy_p > 0
            beyond = [p for p in points if _is_beyond(p)]
            if not beyond:
                raise PickError(def_id, f"no candidate beyond {past_id!r} from {from_id!r}")
            return beyond[0]

        case ir.PickInterior(polygon=poly_id):
            poly = _resolve(sym, poly_id, def_id=def_id)
            inside = [p for p in points if poly.encloses_point(p)]
            if not inside:
                raise PickError(def_id, f"no candidate inside polygon {poly_id!r}")
            return inside[0]

        case ir.PickExterior(polygon=poly_id):
            poly = _resolve(sym, poly_id, def_id=def_id)
            outside = [p for p in points if not poly.encloses_point(p) and not poly.contains(p)]
            if not outside:
                raise PickError(def_id, f"no candidate outside polygon {poly_id!r}")
            return outside[0]

        case ir.PickOppositeSide() as pick_rule:
            a_id, b_id = pick_rule.line_through[0], pick_rule.line_through[1]
            ref_id = pick_rule.ref_point
            a_pt = _resolve(sym, a_id, def_id=def_id)
            b_pt = _resolve(sym, b_id, def_id=def_id)
            ref_pt = _resolve(sym, ref_id, def_id=def_id)
            ref_sign = float(_cross_sign(a_pt, b_pt, ref_pt).evalf())
            opposite = [p for p in points if float(_cross_sign(a_pt, b_pt, p).evalf()) * ref_sign < 0] or (_lone_candidate_on_line(points, a_pt, b_pt) if lone_on_line_ok else [])
            if not opposite:
                raise PickError(def_id, f"no candidate on opposite side of ({a_id},{b_id}) from {ref_id!r}")
            return opposite[0]

        case ir.PickUpperOfLine(a=a_id, b=b_id):
            a_pt = _resolve(sym, a_id, def_id=def_id)
            b_pt = _resolve(sym, b_id, def_id=def_id)
            upper = [p for p in points if float(_cross_sign(a_pt, b_pt, p).evalf()) > 0] or (_lone_candidate_on_line(points, a_pt, b_pt) if lone_on_line_ok else [])  # type: ignore[union-attr]
            if not upper:
                _dx: Any = b_pt.x - a_pt.x
                _dy: Any = b_pt.y - a_pt.y
                angle_deg = math.degrees(math.atan2(float(_dy.evalf()), float(_dx.evalf())))
                _rev = {id(v): k for k, v in sym.items() if isinstance(v, spg.Point)}
                dists = ", ".join(
                    f"{_rev.get(id(p), '?')}: {float(_cross_sign(a_pt, b_pt, p).evalf()):+.3f}"  # type: ignore[union-attr]
                    for p in points
                )
                raise PickError(
                    def_id,
                    f"no candidate on the 'above' side of directed line {a_id!r}→{b_id!r} "
                    f"(directed angle: {angle_deg:.1f}°). "
                    f"Candidates and their signed distances: {dists}"
                )
            return upper[0]

        case ir.PickLowerOfLine(a=a_id, b=b_id):
            a_pt = _resolve(sym, a_id, def_id=def_id)
            b_pt = _resolve(sym, b_id, def_id=def_id)
            lower = [p for p in points if float(_cross_sign(a_pt, b_pt, p).evalf()) < 0] or (_lone_candidate_on_line(points, a_pt, b_pt) if lone_on_line_ok else [])  # type: ignore[union-attr]
            if not lower:
                _dx: Any = b_pt.x - a_pt.x
                _dy: Any = b_pt.y - a_pt.y
                angle_deg = math.degrees(math.atan2(float(_dy.evalf()), float(_dx.evalf())))
                _rev = {id(v): k for k, v in sym.items() if isinstance(v, spg.Point)}
                dists = ", ".join(
                    f"{_rev.get(id(p), '?')}: {float(_cross_sign(a_pt, b_pt, p).evalf()):+.3f}"  # type: ignore[union-attr]
                    for p in points
                )
                raise PickError(
                    def_id,
                    f"no candidate on the 'below' side of directed line {a_id!r}→{b_id!r} "
                    f"(directed angle: {angle_deg:.1f}°). "
                    f"Candidates and their signed distances: {dists}"
                )
            return lower[0]

        case ir.PickChain(rules=rules):
            _FILTER_KINDS = frozenset({
                "between", "beyond", "interior", "exterior",
                "opposite_side", "upper_of_line", "lower_of_line",
                "same_side",
            })

            def _chain_apply(pts: list[spg.Point2D], rule: ir.PickRule) -> list[spg.Point2D]:
                if rule.kind in _FILTER_KINDS:
                    survivors = []
                    for p in pts:
                        try:
                            _apply_pick([p], rule, sym, def_id, canvas=canvas, lone_on_line_ok=lone_on_line_ok)
                            survivors.append(p)
                        except PickError:
                            pass
                    return survivors
                else:
                    return [_apply_pick(pts, rule, sym, def_id, canvas=canvas)]

            remaining = list(points)
            for rule in rules:
                if not remaining:
                    break
                remaining = _chain_apply(remaining, rule)
                if not remaining:
                    raise PickError(def_id, f"pick_chain: rule {rule.kind!r} eliminated all candidates")
            if not remaining:
                raise PickError(def_id, "pick_chain: all rules eliminated all candidates")
            return remaining[0]

        case _:
            raise PickError(def_id, f"unhandled pick kind: {pick.kind!r}")


def _point_on_object(
    obj: Any,
    how: ir.PointOnHow,
    sym: SymTable,
    rng: Random,
    def_id: str,
    ev: Callable[[int | float | str], sp.Basic] = lambda raw: sp.S(raw),
) -> spg.Point:
    """Compute a concrete point on obj using the PointOnHow method."""
    match how:
        case ir.PointOnParam(t=t):
            return _eval_param(obj, float(ev(t)), def_id)
        case ir.PointOnRandom():
            t = _sample_param(obj, rng)
            return _eval_param(obj, t, def_id)
        case ir.PointOnIntent(constraints=constraints):
            return _point_on_intent(obj, constraints, sym, rng, def_id)
        case _:
            raise IRCompileError(def_id, f"unhandled PointOnHow kind: {how.kind!r}")


def _sample_param(obj: Any, rng: Random) -> float:
    """Sample a parameter t appropriate for the object type."""
    if isinstance(obj, FULL_ELLIPSE_TYPES):  # covers Circle too (Circle subclasses Ellipse)
        return rng.uniform(0, 2 * math.pi)
    # Segment, Ray, Line: [0, 1) for segment; [0, 1) maps intuitively
    return rng.random()


_ARC_LIKE = (Arc, Sector, EllipticalArc, EllipticalSector)


def arc_frame(obj: Any) -> EllipseFrame:
    """The float frame of an arc-like object's ellipse (its circle for a circular
    one): the one place its parametric angle is read or placed. Arcs carry no
    tilt yet, so the rotation is 0."""
    cx, cy = float(obj.center.x.evalf()), float(obj.center.y.evalf())
    if isinstance(obj, (Arc, Sector)):
        hr = vr = float(obj.radius.evalf())
    else:
        hr, vr = float(obj.hradius.evalf()), float(obj.vradius.evalf())
    return EllipseFrame(cx, cy, hr, vr)


def arc_param_frame(obj: Any) -> tuple[float, float, float, float, float, float]:
    """(cx, cy, hr, vr, start_rad, end_rad) of an arc-like object's CCW sweep,
    in parametric angles (``end_rad > start_rad``).

    Uses the parametric angle atan2((y-cy)/vr, (x-cx)/hr) throughout, which is
    plain polar angle for a circular arc (hr == vr) and the correct angle for
    an elliptical one; the endpoint swap for `reflex` mirrors
    ``arc_sweep_degrees`` / ``render_util.elliptical_arc_params``.
    """
    frame = arc_frame(obj)
    cx, cy, hr, vr = frame.cx, frame.cy, frame.a, frame.b
    s = frame.param_of(float(obj.start.x.evalf()), float(obj.start.y.evalf()))
    e = frame.param_of(float(obj.end.x.evalf()), float(obj.end.y.evalf()))
    s, e = s % (2 * math.pi), e % (2 * math.pi)
    ccw = snap_semicircle_rad((e - s) % (2 * math.pi) or 2 * math.pi)
    if (ccw <= math.pi) == bool(obj.reflex):
        s, e = e, s
    if e <= s:
        e += 2 * math.pi
    return cx, cy, hr, vr, s, e


def _tilted_tangent_lines(ell: RotatedEllipse, point: spg.Point) -> list[spg.Line]:
    """Tangent lines from ``point`` to a tilted ellipse, in the kernel's order (the
    touch point at the larger parametric angle of the pair first); none for a point
    inside. A point on the curve (within INTERSECT_TANGENT_TOL times the scale) has
    exactly one tangent, the line through it along the curve."""
    px, py = _f(point.x), _f(point.y)
    fr = ell.frame
    scale = max(fr.a, fr.b, abs(fr.cx), abs(fr.cy), abs(px), abs(py))
    touches = tangent_touch_points(fr, px, py, tol=INTERSECT_TANGENT_TOL * scale)
    if len(touches) == 1:  # on the curve: the tangent runs along it
        (tx, ty), (dx, dy) = touches[0], fr.tangent_direction(fr.param_of(*touches[0]))
        return [spg.Line(_lift(tx, ty), _lift(tx + dx, ty + dy))]
    return [spg.Line(point, _lift(tx, ty)) for tx, ty in touches]


def _tangent_touch_point(t_line: Any, conic: Any) -> spg.Point | None:
    """Where a tangent line touches a circle/ellipse (through the kernel's frame).

    Computed from the line's normal rather than ``t_line.intersection(conic)``:
    with float radii SymPy sees a tangent line as just missing (or just
    crossing) its curve and returns no point or two. The touch point is the
    extreme point of the conic along the line's normal, taken on whichever
    side the line actually is.
    """
    a, b, c = (float(v.evalf()) for v in t_line.coefficients)
    if a == 0 and b == 0:
        return None
    return _lift(*touch_point_for_line(_frame_of(conic), a, b, c))


def _underlying_conic(obj: Any) -> Any:
    """The full circle/ellipse carrying a circular or elliptical arc/sector;
    any other object is returned unchanged."""
    if isinstance(obj, (EllipticalArc, EllipticalSector)):
        return spg.Ellipse(obj.center, obj.hradius, obj.vradius)
    return _underlying_circle(obj)


def _point_in_arc_sweep(point: spg.Point, obj: Any) -> bool:
    """Is `point` (assumed on the underlying conic) within the arc-like
    object's sweep? Measured in parametric angle, so it is right for elliptical
    arcs and reduces to the polar angle for circular ones."""
    _cx, _cy, _hr, _vr, s, e = arc_param_frame(obj)
    theta = arc_frame(obj).param_of(float(point.x.evalf()), float(point.y.evalf()))
    return angle_within_sweep(math.degrees(theta) % 360.0, math.degrees(s), math.degrees(e))


def _eval_param(obj: Any, t: float, def_id: str) -> spg.Point:
    """Evaluate the parametric point on obj at parameter t."""
    if isinstance(obj, _ARC_LIKE):
        # t is a fraction of the sweep; outside [0, 1] it runs on past the end
        # points along the full circle/ellipse, as a segment's t > 1 does.
        _cx, _cy, _hr, _vr, s, e = arc_param_frame(obj)
        return _lift(*arc_frame(obj).point_at(s + t * (e - s)))
    if isinstance(obj, spg.Segment):
        a, b = obj.p1, obj.p2
        return spg.Point(a.x + sp.S(t) * (b.x - a.x), a.y + sp.S(t) * (b.y - a.y))
    if isinstance(obj, RotatedEllipse):
        return _lift(*obj.point_at(t))
    if isinstance(obj, spg.Ellipse):  # covers Circle (Circle subclasses Ellipse)
        cx, cy = obj.center.x, obj.center.y
        a, b = obj.hradius, obj.vradius
        return spg.Point(cx + a * sp.cos(sp.S(t)), cy + b * sp.sin(sp.S(t)))
    if isinstance(obj, (spg.Line, spg.Ray)):
        # arbitrary_point uses a symbol; substitute t numerically
        sym_t = sp.Symbol("_t")
        apt = obj.arbitrary_point(sym_t)
        return spg.Point(apt.x.subs(sym_t, sp.S(t)), apt.y.subs(sym_t, sp.S(t)))
    raise IRCompileError(def_id, f"cannot place point on object of type {type(obj).__name__}")


def _invert_param(obj: Any, x: float, y: float, def_id: str) -> float:
    """Recover a parameter t such that _eval_param(obj, t, def_id) reproduces
    the concrete point (x, y) exactly -- the inverse of _eval_param, one
    branch per type it supports. Used to pin an already-sampled
    PointOnIntent result to a dependency-pure PointOnParam (see
    Builder._pin_point_on)."""
    if isinstance(obj, _ARC_LIKE):
        _cx, _cy, _hr, _vr, s, e = arc_param_frame(obj)
        theta = arc_frame(obj).param_of(x, y)
        span = e - s
        offset = (theta - s) % (2 * math.pi)
        # A point off the sweep is nearer one end than the other: express it
        # as t < 0 (past the start) or t > 1 (past the end).
        if offset > span + (2 * math.pi - span) / 2:
            offset -= 2 * math.pi
        return offset / (e - s)
    if isinstance(obj, RotatedEllipse):
        return obj.param_of(x, y)
    if isinstance(obj, spg.Ellipse):  # covers Circle (Circle subclasses Ellipse)
        frame = EllipseFrame(float(obj.center.x), float(obj.center.y), float(obj.hradius), float(obj.vradius))
        return frame.param_of(x, y)
    if isinstance(obj, (spg.Segment, spg.Line, spg.Ray)):
        # Segment/Line/Ray are all affine in t, so two reference evaluations
        # are enough to invert regardless of arbitrary_point's exact
        # parameterization -- avoids duplicating that logic here.
        p0 = _eval_param(obj, 0.0, def_id)
        p1 = _eval_param(obj, 1.0, def_id)
        dx, dy = float(p1.x - p0.x), float(p1.y - p0.y)
        if abs(dx) >= abs(dy):
            return (x - float(p0.x)) / dx
        return (y - float(p0.y)) / dy
    raise IRCompileError(def_id, f"cannot pin a sampled point on object of type {type(obj).__name__}")


def _point_on_intent(
    obj: Any,
    constraints: list[ir.SpatialConstraint],
    sym: SymTable,
    rng: Random,
    def_id: str,
    max_attempts: int = 200,
) -> spg.Point:
    """Sample points on obj until all constraints are satisfied."""
    constraint_failures: dict[str, int] = {}
    for _ in range(max_attempts):
        t = _sample_param(obj, rng)
        candidate = _eval_param(obj, t, def_id)
        ok = True
        for c in constraints:
            if not _check_spatial_constraint(c, candidate, sym, obj):
                constraint_failures[c.kind] = constraint_failures.get(c.kind, 0) + 1
                ok = False
                break
        if ok:
            return candidate
    most_failed = max(constraint_failures, key=lambda k: constraint_failures[k], default="unknown")
    raise IRCompileError(
        def_id,
        f"Could not satisfy all constraints after {max_attempts} attempts; "
        f"most blocking: {most_failed!r}"
    )


def _check_spatial_constraint(
    constraint: ir.SpatialConstraint,
    candidate: spg.Point,
    sym: SymTable,
    obj: Any,
) -> bool:
    """Does `candidate` satisfy `constraint`? `obj` is the object it was sampled
    on — ArcBetweenConstraint needs its center to measure angles from."""
    match constraint:
        case ir.SameSideConstraint(line=line_pts, ref=ref_id):
            a, b, ref = sym[line_pts[0]], sym[line_pts[1]], sym[ref_id]
            sign_ref = float((_cross_sign(a, b, ref)).evalf())
            sign_cand = float((_cross_sign(a, b, candidate)).evalf())
            return (sign_ref * sign_cand) > 0

        case ir.NotNearConstraint(point=pt_id, min_dist=min_d):
            ref_pt = sym[pt_id]
            return float(candidate.distance(ref_pt).evalf()) >= min_d

        case ir.ArcBetweenConstraint(from_point=from_id, to_point=to_id):
            center = getattr(obj, "center", None)
            if center is None:
                # On a line/segment/ray there is no center to measure angles
                # from, so the constraint restricts nothing. Any center-based
                # conic is accepted: for an ellipse the polar angle is a
                # strictly increasing function of the parametric angle (a tilt
                # only shifts it by a constant), so
                # "inside the CCW sweep from `from_point` to `to_point`" gives
                # the same answer measured either way.
                return True
            cx, cy = float(center.x.evalf()), float(center.y.evalf())
            start_deg = angle_about_deg(sym[from_id], cx, cy)
            end_deg = angle_about_deg(sym[to_id], cx, cy)
            if end_deg <= start_deg:
                end_deg += 360.0  # unwrap to a CCW sweep, as arc_sweep_degrees does
            return angle_within_sweep(angle_about_deg(candidate, cx, cy), start_deg, end_deg)

        case _:
            return True


def _angle_bisector_line(
    a: spg.Point2D,
    vertex: spg.Point2D,
    b: spg.Point2D,
    def_id: str,
) -> spg.Line:
    """
    Construct the interior angle bisector line of angle A-vertex-B.
    Uses the unit-vector sum method: normalize direction vecs from vertex to
    A and B, sum them to get bisector direction.
    """
    va = a - vertex
    vb = b - vertex
    ma = sp.sqrt(va.x**2 + va.y**2)
    mb = sp.sqrt(vb.x**2 + vb.y**2)
    if ma == 0 or mb == 0:
        raise IRCompileError(def_id, "degenerate angle: vertex coincides with a leg point")
    ua_x, ua_y = va.x / ma, va.y / ma
    ub_x, ub_y = vb.x / mb, vb.y / mb
    dir_x, dir_y = ua_x + ub_x, ua_y + ub_y
    if dir_x == 0 and dir_y == 0:
        # Supplementary angle: bisector is perpendicular to the line AB
        return spg.Line(vertex, vertex + spg.Point(-va.y / ma, va.x / ma))
    return spg.Line(vertex, vertex + spg.Point(dir_x, dir_y))


def _cross_sign(a: spg.Point2D, b: spg.Point2D, p: spg.Point2D) -> sp.Basic:
    """Signed cross product (B-A) × (P-A). Positive = P left of A→B."""
    ab_x, ab_y = b.x - a.x, b.y - a.y
    ap_x, ap_y = p.x - a.x, p.y - a.y
    return ab_x * ap_y - ab_y * ap_x


def _explicit_arc_radius(r: sp.Basic, did: str, kind: str) -> sp.Basic:
    """The evaluated explicit radius of a circular arc/sector, which must be positive."""
    if float(r.evalf()) <= 0:
        raise IRCompileError(did, f"{kind}: 'radius' must be positive, got {r}")
    return r


def _at_center(c: spg.Point, distance: float) -> bool:
    """Whether a point ``distance`` from center ``c`` is at it, within
    ``PICK_ON_ARC_TOL`` scaled by the center's coordinate magnitude (float
    noise, not a genuine direction)."""
    return distance <= PICK_ON_ARC_TOL * max(1.0, abs(_f(c.x)), abs(_f(c.y)))


def _snap_to_circle(c: spg.Point, p: spg.Point, r: sp.Basic, did: str, kind: str, role: str) -> spg.Point:
    """The point of the circle about ``c`` of radius ``r`` in the direction of
    ``p``: ``c + (p - c) * (r / |p - c|)``, exact when the inputs are. A ``p``
    already on the circle (within ``PICK_ON_ARC_TOL``) is returned as the very
    same object, so a redundant radius changes nothing."""
    d = c.distance(p)
    d_f = float(d.evalf())
    if _at_center(c, d_f):
        raise IRCompileError(
            did, f"{kind}: '{role}' coincides with the center, so it gives no direction for the arc"
        )
    if d == r or abs(d_f - float(r.evalf())) <= PICK_ON_ARC_TOL:
        return p
    return spg.Point(c.x + (p.x - c.x) * (r / d), c.y + (p.y - c.y) * (r / d))


def _snap_to_ellipse(
    c: spg.Point, p: spg.Point, hr: float, vr: float, did: str, kind: str, role: str,
) -> spg.Point:
    """The point of the axis-aligned ellipse about ``c`` at ``p``'s parametric
    angle (the convention ``elliptical_arc_params`` reads the sweep in), so an
    off-curve start/end is only a direction. A ``p`` already on the curve
    (within ``PICK_ON_ARC_TOL``) is returned unchanged; one at the center has no
    direction and is an ``IRCompileError``."""
    frame = EllipseFrame(_f(c.x), _f(c.y), hr, vr)
    px, py = _f(p.x), _f(p.y)
    if _at_center(c, math.hypot(px - frame.cx, py - frame.cy)):
        raise IRCompileError(
            did, f"{kind}: '{role}' coincides with the center, so it gives no direction for the arc"
        )
    if abs(frame.boundary_gap(px, py)) <= PICK_ON_ARC_TOL:
        return p
    return _lift(*frame.point_at(frame.param_of(px, py)))


def _reflex_for_bulge_toward(
    center: spg.Point2D,
    start: spg.Point2D,
    end: spg.Point2D,
    hr: float,
    vr: float,
    bulge_toward: spg.Point2D,
    did: str,
    kind: str,
) -> bool:
    """Resolve a `bulge_toward` point to the `reflex` value that makes the
    arc/sector bulge toward it, phrased purely as "which side of the
    start-end chord does the arc's own midpoint land on" — the same test
    for the ordinary case (chord not a diameter, where reflex alone
    already disambiguates unambiguously) and the degenerate antipodal case
    (chord IS a diameter, both candidate arcs are 180° and reflex alone
    can't tell them apart). hr/vr are the radii used to place the two
    candidate midpoints on the real curve (equal for a circular Arc/Sector,
    independent for an EllipticalArc/EllipticalSector) — using the actual
    curve's radii, not an arbitrary placeholder, matters because a point at
    the right angle but the wrong distance from center can land on the
    wrong side of the chord for angles where the ray from center isn't
    parallel to it.
    """
    cx, cy = float(center.x.evalf()), float(center.y.evalf())
    sx, sy = float(start.x.evalf()), float(start.y.evalf())
    ex, ey = float(end.x.evalf()), float(end.y.evalf())

    # Same parametric-angle recovery as elliptical_arc_params() in
    # render_util.py (reduces to plain atan2 when hr == vr).
    frame = EllipseFrame(cx, cy, hr, vr)
    theta_s = frame.param_of(sx, sy)
    theta_e = frame.param_of(ex, ey)
    ccw = (theta_e - theta_s) % (2 * math.pi)
    if ccw == 0:
        ccw = 2 * math.pi
    ccw = snap_semicircle_rad(ccw)
    if ccw <= math.pi:
        minor_mid = theta_s + ccw / 2
    else:
        minor_mid = theta_e + (2 * math.pi - ccw) / 2

    target_side = float(_cross_sign(start, end, bulge_toward).evalf())
    if abs(target_side) < 1e-9:
        raise IRCompileError(
            did,
            f"{kind}: bulge_toward is (nearly) collinear with the start-end "
            "chord — can't tell which side of the arc it should bulge toward",
        )

    minor_midpoint = spg.Point2D(*frame.point_at(minor_mid))
    minor_side = float(_cross_sign(start, end, minor_midpoint).evalf())
    return not (minor_side * target_side > 0)
