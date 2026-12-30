from __future__ import annotations

import logging
import math
from collections.abc import Iterator
from typing import Any

import sympy.geometry as spg
from pydantic import BaseModel

from . import ir
from .curve_measures import CurveMeasureError, curve_length, radii_equal
from .conic_kernel import EllipseFrame
from .derived import REGISTRY as DERIVED_REGISTRY, effective_defs, effective_diagram, lower_render
from .to_sympy import (
    Arc,
    EllipticalArc,
    EllipticalSector,
    FULL_ELLIPSE_TYPES,
    RotatedEllipse,
    Sector,
    SymTable,
    arc_param_frame,
    ellipse_boundary_gap,
    _point_in_arc_sweep,
    _tangent_touch_point,
    _underlying_conic,
    arc_sweep_degrees,
    dilate_point,
    point_on_arc,
    reflect_point,
    rotate_point,
)


logger = logging.getLogger(__name__)

DEFAULT_TOL = 5e-3
# Default relative tolerance of the solid measure checks (prism volume_equals
# and true_length_equals, evaluated by the prism's registry hooks through
# _near_exact). Prism dimensions are exact, so an off-by-one answer must fail
# (DEFAULT_TOL would pass 299 against 300). A check's own ``tol`` overrides
# it; the run-wide default passed to run_checks does not apply to these two
# kinds, and every other kind keeps DEFAULT_TOL.
EXACT_MEASURE_TOL = 1e-9


class UnsupportedOperand(TypeError):
    """An operand a check deliberately does not support (e.g. an elliptical
    arc/sector where only circular ones work).

    A `TypeError` subclass so any caller already catching `TypeError` keeps
    working. `_check_one` reports it as a clean, direct failure message —
    the same shape `_check_congruent_arcs` returns for the same kind of
    rejection — rather than wrapping it in the generic ``Error in <kind>:``
    prefix reserved for unexpected exceptions.
    """


class CheckResult(BaseModel):
    check: ir.CheckBase
    passed: bool
    message: str  # empty string on pass; human-readable explanation on failure


def run_checks(
    checks: list[ir.Check],
    sym: SymTable,
    tol: float = DEFAULT_TOL,
    warnings: list[str] | None = None,
) -> list[CheckResult]:
    """Evaluate each Check against the compiled symbol table.

    ``warnings``: optional collector (the pipeline passes its warnings list).
    Check-stage warnings are appended to it; they never change a result. They
    come from the registered kinds' ``check_warnings`` hooks (today the
    prism's projection warning: a generic 2D length check measured a prism
    segment's drawn projection, not its true length).
    """
    results = [_check_one(c, sym, tol, warnings) for c in checks]
    if warnings is not None:
        for check in checks:
            warnings.extend(DERIVED_REGISTRY.check_warnings(check, sym))
    return results


# ---------------------------------------------------------------------------
# Internal dispatcher
# ---------------------------------------------------------------------------

def _check_one(
    check: Any, sym: SymTable, default_tol: float, warnings: list[str] | None = None
) -> CheckResult:
    t = check.tol if check.tol is not None else default_tol
    try:
        match check:
            case ir.DistinctPoints(a=a, b=b) | ir.CoincidentPoints(a=a, b=b):
                if not isinstance(sym[a], spg.Point2D) or not isinstance(sym[b], spg.Point2D):
                    raise TypeError(f"{check.kind} requires two points")
                d = float(sym[a].distance(sym[b]).evalf())
                # A pair alone can span only roundoff. Floor the scale, not
                # the threshold, so tol=0 still requires exact coincidence.
                limit = t * max(_figure_extent(sym), 1e-10)
                coincident = d <= limit
                ok = coincident == isinstance(check, ir.CoincidentPoints)
                relation = "coincide" if coincident else "do not coincide"
                msg = "" if ok else (
                    f"Points {a!r} and {b!r} {relation} (distance={d:.2e}, limit={limit:.2e})"
                )

            case ir.DistinctObjects(a=a, b=b):
                ok = not _to_bool(sym[a] == sym[b])
                msg = "" if ok else f"Objects {a!r} and {b!r} are geometrically identical"

            case ir.NonCollinear(a=a, b=b, c=c):
                ok = not _to_bool(spg.Point.is_collinear(sym[a], sym[b], sym[c]))
                msg = "" if ok else f"Points {a!r}, {b!r}, {c!r} are collinear"

            case ir.Collinear(points=points):
                pts = [sym[p] for p in points]
                ok = _to_bool(spg.Point.is_collinear(*pts)) or _numerically_collinear(pts, t)
                ids = ", ".join(repr(p) for p in points)
                msg = "" if ok else f"Points {ids} are not collinear"

            case ir.Contains(p=p, obj=obj):
                ok = _contains(sym[obj], sym[p], t)
                msg = "" if ok else f"Object {obj!r} does not contain point {p!r}"

            case ir.NotContains(p=p, obj=obj):
                ok = not _contains(sym[obj], sym[p], t, linear_tol=_EXACT_LINEAR_TOL)
                msg = "" if ok else f"Object {obj!r} unexpectedly contains point {p!r}"

            case ir.Parallel(l1=l1, l2=l2):
                ok = _is_parallel(_as_linear(sym[l1]), _as_linear(sym[l2]), t)
                msg = "" if ok else f"Objects {l1!r} and {l2!r} are not parallel"

            case ir.NotParallel(l1=l1, l2=l2):
                ok = not _is_parallel(_as_linear(sym[l1]), _as_linear(sym[l2]))
                msg = "" if ok else f"Objects {l1!r} and {l2!r} are unexpectedly parallel"

            case ir.Perpendicular(l1=l1, l2=l2):
                ok = _is_perpendicular(_as_linear(sym[l1]), _as_linear(sym[l2]), t)
                msg = "" if ok else f"Objects {l1!r} and {l2!r} are not perpendicular"

            case ir.RightAngle(angle=angle):
                av = _angle_at(sym[angle.a], sym[angle.o], sym[angle.b])
                ok = abs(av - math.pi / 2) < t
                if ok:
                    msg = ""
                else:
                    msg = f"Angle {angle.a}-{angle.o}-{angle.b} is {math.degrees(av):.3f}°, not 90°"
                    cands = _candidate_angles_at(angle.o, sym, 90.0, t)
                    if cands:
                        msg += f" | right angles at {angle.o}: {', '.join(cands)}"

            case ir.AngleEqual(a1=a1, a2=a2):
                v1 = _angle_at(sym[a1.a], sym[a1.o], sym[a1.b])
                v2 = _angle_at(sym[a2.a], sym[a2.o], sym[a2.b])
                ok = abs(v1 - v2) < t
                if ok:
                    msg = ""
                else:
                    d1, d2 = math.degrees(v1), math.degrees(v2)
                    msg = (
                        f"Angle {a1.a}-{a1.o}-{a1.b} = {d1:.1f}° "
                        f"but {a2.a}-{a2.o}-{a2.b} = {d2:.1f}°"
                    )
                    # Suggest matching alternatives at each vertex
                    hints = []
                    cands1 = _candidate_angles_at(a1.o, sym, d2, t)
                    if cands1:
                        hints.append(f"at {a1.o} try: {', '.join(cands1)}")
                    cands2 = _candidate_angles_at(a2.o, sym, d1, t)
                    if cands2:
                        hints.append(f"at {a2.o} try: {', '.join(cands2)}")
                    if hints:
                        msg += " | " + "; ".join(hints)

            case ir.EqualLength(segs=segs):
                lengths = [_length_of(sym[s], s) for s in segs]
                ok = all(_rel_close(l, lengths[0], t) for l in lengths[1:])
                if ok:
                    msg = ""
                else:
                    pairs = ", ".join(f"{s}={l}" for s, l in zip(segs, _format_lengths(*lengths)))
                    msg = f"Lengths not equal: {pairs}"

            case ir.DistanceEquals(seg=seg, expected=expected):
                length = _length_of(sym[seg], seg)
                ok = _rel_close(length, expected, t)
                msg = ""
                if not ok:
                    actual, target = _format_lengths(length, expected)
                    msg = f"{seg!r} length {actual} ≠ expected {target}"
                    if expected == 0 and isinstance(sym[seg], spg.Segment):
                        msg += (
                            ". Check the endpoints directly with coincident_points "
                            "(Python: assert_coincident_points(p, q))."
                        )

            case ir.RatioEqual(s1=s1, s2=s2, s3=s3, s4=s4):
                l1 = _length_of(sym[s1], s1)
                l2 = _length_of(sym[s2], s2)
                l3 = _length_of(sym[s3], s3)
                l4 = _length_of(sym[s4], s4)
                # Cross-multiply to avoid division: l1*l4 == l2*l3
                lhs, rhs = l1 * l4, l2 * l3
                ok = _rel_close(lhs, rhs, t)
                msg = "" if ok else (
                    f"Ratios not equal: {l1:.4f}/{l2:.4f}≠{l3:.4f}/{l4:.4f}"
                )

            case ir.SimilarTriangles(t1=t1, t2=t2):
                tri1, tri2 = sym[t1], sym[t2]
                angles1 = sorted(float(a.evalf()) for a in tri1.angles.values())
                angles2 = sorted(float(a.evalf()) for a in tri2.angles.values())
                ok = all(abs(a - b) < t for a, b in zip(angles1, angles2))
                deg1 = [f"{math.degrees(a):.1f}°" for a in angles1]
                deg2 = [f"{math.degrees(a):.1f}°" for a in angles2]
                msg = "" if ok else f"Triangles not similar: {deg1} vs {deg2}"

            case ir.Tangent(line=line, circle=circle):
                obj = sym[circle]
                lin = _as_line(sym[line])
                cx, cy, hr, vr = _conic_frame(obj, "tangent", circle)
                a, b, c0 = (float(v.evalf()) for v in lin.coefficients)
                if isinstance(obj, RotatedEllipse):
                    # The support function below is for an axis-aligned conic: rewrite
                    # the line in the ellipse's own frame (origin at its center).
                    a, b, c0 = obj.frame.line_to_local(a, b, c0)
                    cx = cy = 0.0
                norm = math.hypot(a, b)
                # Distance from the center at which a line of this direction is
                # tangent: the conic's support function along the line's normal
                # (the radius, for a circle).
                d = abs(a * cx + b * cy + c0) / norm
                r = math.hypot(hr * a, vr * b) / norm
                ok = _rel_close(d, r, t)
                msg = "" if ok else (
                    f"Line {line!r} not tangent to {circle!r}: dist={d:.4f}, r={r:.4f}"
                )
                if ok and isinstance(obj, _ARC_LIKE):
                    # Tangent to the full curve is not enough: the touch point
                    # must be on the drawn sweep.
                    touch = _tangent_touch_point(lin, _underlying_conic(obj))
                    if touch is None or not _point_in_arc_sweep(touch, obj):
                        ok = False
                        msg = (
                            f"Line {line!r} is tangent to the full curve of {circle!r} but "
                            "touches it outside the arc's sweep"
                        )

            case ir.OppositeSide(p=p, q=q, line_a=line_a, line_b=line_b):
                pa = sym[p]
                qa = sym[q]
                la = sym[line_a]
                lb = sym[line_b]
                # cross product sign: (lb - la) x (pt - la)
                cross_p, cross_q = _side_ratios(pa, qa, la, lb)
                ok = cross_p * cross_q < -t
                msg = "" if ok else (
                    f"Points {p!r} and {q!r} are not on opposite sides of line {line_a!r}-{line_b!r}"
                )

            case ir.SameSide(p=p, q=q, line_a=line_a, line_b=line_b):
                pa = sym[p]
                qa = sym[q]
                la = sym[line_a]
                lb = sym[line_b]
                cross_p, cross_q = _side_ratios(pa, qa, la, lb)
                ok = cross_p * cross_q > t
                msg = "" if ok else (
                    f"Points {p!r} and {q!r} are not on the same side of line {line_a!r}-{line_b!r}"
                )

            case ir.Centroid(g=g, a=a, b=b, c=c):
                ga = sym[g]
                aa = sym[a]
                ba = sym[b]
                ca = sym[c]
                cx = (float(aa.x.evalf()) + float(ba.x.evalf()) + float(ca.x.evalf())) / 3.0
                cy = (float(aa.y.evalf()) + float(ba.y.evalf()) + float(ca.y.evalf())) / 3.0
                dx = float(ga.x.evalf()) - cx
                dy = float(ga.y.evalf()) - cy
                # Relative to the triangle's size (its longest side), so the
                # verdict does not depend on the diagram's scale.
                size = max(
                    math.hypot(float(p.x.evalf()) - float(q.x.evalf()),
                               float(p.y.evalf()) - float(q.y.evalf()))
                    for p, q in ((aa, ba), (ba, ca), (ca, aa))
                )
                ok = max(abs(dx), abs(dy)) <= t * size
                msg = "" if ok else (
                    f"Point {g!r} is not the centroid of triangle "
                    f"{a!r}{b!r}{c!r}: expected ({cx:.4f}, {cy:.4f}), "
                    f"got ({float(ga.x.evalf()):.4f}, {float(ga.y.evalf()):.4f})"
                )

            case ir.Convex(polygon=polygon):
                poly = sym[polygon]
                ok = _to_bool(poly.is_convex())
                msg = "" if ok else f"Polygon {polygon!r} is not convex"

            case ir.CCW(polygon=polygon):
                poly = sym[polygon]
                area = float(poly.area.evalf())
                ok = area > 0
                msg = "" if ok else (
                    f"Polygon {polygon!r} is not wound counter-clockwise "
                    f"(signed area={area:.4f})"
                )

            case ir.MinDistance(a=a, b=b, min_dist=min_dist):
                d = float(sym[a].distance(sym[b]).evalf())
                ok = d >= min_dist
                msg = "" if ok else (
                    f"Points {a!r} and {b!r} are too close: distance={d:.4f}, "
                    f"expected at least {min_dist:.4f}"
                )

            case ir.CongruentTriangles(t1=t1, t2=t2):
                tri1, tri2 = sym[t1], sym[t2]
                lengths1 = sorted(float(s.length.evalf()) for s in tri1.sides)
                lengths2 = sorted(float(s.length.evalf()) for s in tri2.sides)
                ok = all(_rel_close(a, b, t) for a, b in zip(lengths1, lengths2))
                len1 = [f"{l:.4f}" for l in lengths1]
                len2 = [f"{l:.4f}" for l in lengths2]
                msg = "" if ok else f"Triangles not congruent: {len1} vs {len2}"

            case ir.EqualRadius(circles=circles):
                # A circle's radius, or an ellipse's (hradius, vradius) pair; a
                # circle and a genuine ellipse are simply unequal.
                radii = [_conic_frame(sym[c], "equal_radius", c)[2:] for c in circles]
                ok = all(
                    _rel_close(hr, radii[0][0], t) and _rel_close(vr, radii[0][1], t)
                    for hr, vr in radii[1:]
                )
                if ok:
                    msg = ""
                else:
                    pairs = ", ".join(
                        f"{c}={hr:.4f}" if abs(hr - vr) < 1e-12 else f"{c}={hr:.4f}x{vr:.4f}"
                        for c, (hr, vr) in zip(circles, radii)
                    )
                    msg = f"Circle radii not equal: {pairs}"

            case ir.RadiusEquals(circle=circle, expected=expected):
                radius = _circular_radius(sym[circle], "radius_equals", circle)
                ok = _rel_close(radius, expected, t)
                msg = "" if ok else (
                    f"Circle {circle!r} radius {radius:.4f} ≠ expected {expected:.4f}"
                )

            case ir.Midpoint(m=m, a=a, b=b):
                (mx, my), (ax, ay), (bx, by) = _xy(sym[m]), _xy(sym[a]), _xy(sym[b])
                ex, ey = (ax + bx) / 2.0, (ay + by) / 2.0
                # Relative to |ab|; coincident endpoints have no scale, so the
                # comparison is then exact-only (0 <= 0 holds only on equality).
                ok = math.hypot(mx - ex, my - ey) <= t * math.hypot(bx - ax, by - ay)
                msg = "" if ok else (
                    f"Point {m!r} is not the midpoint of {a!r}{b!r}: expected "
                    f"({ex:.4f}, {ey:.4f}), got ({mx:.4f}, {my:.4f})"
                )

            case ir.ProportionalLengths(segs=segs, values=values):
                lengths = [_length_of(sym[sid], sid) for sid in segs]
                if lengths[0] <= 0:
                    ok, msg = False, f"{segs[0]!r} has zero length; cannot compare length ratios to it"
                else:
                    got = [l / lengths[0] for l in lengths]
                    want = [v / values[0] for v in values]
                    ok = all(abs(g - w) <= t * w for g, w in zip(got[1:], want[1:]))
                    msg = "" if ok else (
                        "Lengths are not proportional: measured length ratios "
                        + ":".join(f"{g:.4f}" for g in got)
                        + " vs claimed value ratios "
                        + ":".join(f"{w:.4f}" for w in want)
                        + f" for {', '.join(repr(sid) for sid in segs)}"
                    )

            case ir.Between(p=p, a=a, b=b):
                (px, py), (ax, ay), (bx, by) = _xy(sym[p]), _xy(sym[a]), _xy(sym[b])
                dx, dy = bx - ax, by - ay
                seg_len = math.hypot(dx, dy)
                if seg_len == 0:
                    ok, msg = False, f"{a!r} and {b!r} coincide, so there is no segment for {p!r} to lie between"
                else:
                    eps = t * seg_len
                    u = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / (seg_len * seg_len)))
                    off_seg = math.hypot(px - (ax + u * dx), py - (ay + u * dy))
                    d_a, d_b = math.hypot(px - ax, py - ay), math.hypot(px - bx, py - by)
                    ok = off_seg <= eps and d_a > eps and d_b > eps
                    if ok:
                        msg = ""
                    elif off_seg > eps:
                        msg = (f"Point {p!r} is not on segment {a!r}{b!r}: it is {off_seg:.4f} from it "
                               f"(allowed {eps:.4f})")
                    else:
                        end = a if d_a <= eps else b
                        msg = (f"Point {p!r} is at an end of segment {a!r}{b!r}: it is "
                               f"{min(d_a, d_b):.4f} from {end!r} (must be farther than {eps:.4f})")

            case ir.LengthMultiple(s1=s1, s2=s2, factor=factor):
                l1, l2 = _length_of(sym[s1], s1), _length_of(sym[s2], s2)
                ok = _rel_close(l1, factor * l2, t)
                msg = "" if ok else (
                    f"Length of {s1!r} is {l1:.4f} but {factor:g} x length of {s2!r} "
                    f"is {factor * l2:.4f} ({l2:.4f} x {factor:g})"
                )

            case ir.AngleMultiple(a1=a1, a2=a2, factor=factor):
                v1 = _angle_at(sym[a1.a], sym[a1.o], sym[a1.b])
                v2 = _angle_at(sym[a2.a], sym[a2.o], sym[a2.b])
                ok = abs(v1 - factor * v2) < t
                msg = "" if ok else (
                    f"Angle {a1.a}-{a1.o}-{a1.b} = {math.degrees(v1):.1f}° but {factor:g} x angle "
                    f"{a2.a}-{a2.o}-{a2.b} = {factor:g} x {math.degrees(v2):.1f}° = {math.degrees(factor * v2):.1f}°"
                )

            case ir.PointAt(p=p, x=ex, y=ey):
                px, py = _xy(sym[p])
                scale = max(abs(ex), abs(ey), abs(px), abs(py))
                ok = (px, py) == (ex, ey) or max(abs(px - ex), abs(py - ey)) <= t * scale
                msg = "" if ok else (
                    f"Point {p!r} is at ({px:.4f}, {py:.4f}), expected ({ex:.4f}, {ey:.4f})"
                )

            case ir.ImageOf(q=q, p=p, transform=tf):
                ex, ey, anchor, how = _image_expected(tf, sym[p], sym)
                qx, qy = _xy(sym[q])
                ok = (qx, qy) == (ex, ey) or math.hypot(qx - ex, qy - ey) <= t * anchor
                msg = "" if ok else (
                    f"Point {q!r} is at ({qx:.4f}, {qy:.4f}), but the image of {p!r} under "
                    f"{how} should be at ({ex:.4f}, {ey:.4f})"
                )

            # NEW CHECK KINDS: add one `case ir.<Kind>(...)` arm above this
            # line (before the registry/unknown fallbacks below).
            case ir.CongruentArcs(arcs=arcs):
                ok, msg = _check_congruent_arcs(arcs, sym, t)

            case ir.AngleValue(angle=angle, expected_deg=expected_deg):
                av = _angle_at(sym[angle.a], sym[angle.o], sym[angle.b])
                expected_rad = math.radians(expected_deg)
                ok = abs(av - expected_rad) < t
                if ok:
                    msg = ""
                else:
                    msg = (
                        f"Angle {angle.a}-{angle.o}-{angle.b} is "
                        f"{math.degrees(av):.3f}°, not {expected_deg:.3f}°"
                    )
                    cands = _candidate_angles_at(angle.o, sym, expected_deg, t)
                    if cands:
                        msg += f" | angles={expected_deg:.1f}° at {angle.o}: {', '.join(cands)}"

            case ir.CirclesTangent(c1=c1, c2=c2):
                circ1, circ2 = sym[c1], sym[c2]
                d = float(circ1.center.distance(circ2.center).evalf())
                r1 = _circular_radius(circ1, "circles_tangent", c1)
                r2 = _circular_radius(circ2, "circles_tangent", c2)
                # Relative to the figure's own scale (the larger radius or the
                # center distance), not an absolute length.
                scale = t * max(r1, r2, d)
                identical = d < scale and abs(r1 - r2) < scale
                externally_tangent = abs(d - (r1 + r2)) < scale
                internally_tangent = abs(d - abs(r1 - r2)) < scale
                ok = (externally_tangent or internally_tangent) and not identical
                msg = "" if ok else (
                    f"Circles {c1!r} and {c2!r} are not tangent: "
                    f"center distance={d:.4f}, r1={r1:.4f}, r2={r2:.4f}"
                )

            case _ if (evaluate := DERIVED_REGISTRY.check_evaluator(check.kind)) is not None:
                # A check kind owned by a registered kind (volume_equals,
                # true_length_equals, cube_count_equals: see the registry's
                # ``evaluate_checks`` hook).
                ok, msg = evaluate(check, sym, default_tol)

            case _:
                # Unknown check kind — pass through (forward-compatible)
                ok = True
                msg = f"(unrecognized check kind {check.kind!r}, skipped)"
                if warnings is not None:
                    warnings.append(f"unrecognized check kind {check.kind!r} was not evaluated")

        if not ok and check.source:
            msg = f"[{check.source}] {msg}"
        return CheckResult(check=check, passed=ok, message=msg)

    except UnsupportedOperand as exc:
        # A deliberate rejection, not a surprise — report it as directly as a
        # check that returns its own failure message would.
        msg = str(exc)
        if check.source:
            msg = f"[{check.source}] {msg}"
        return CheckResult(check=check, passed=False, message=msg)

    except KeyError as exc:
        # An id the check names is not in the compiled symbol table.
        missing = exc.args[0] if exc.args else "?"
        return CheckResult(
            check=check,
            passed=False,
            message=f"Error in {check.kind!r}: unknown id {missing!r} (not defined in this diagram)",
        )

    except Exception as exc:
        # An internal failure, not a verdict: keep it visible in the logs while
        # still reporting the check as failed.
        logger.warning("check %r raised %s", check.kind, type(exc).__name__, exc_info=True)
        return CheckResult(
            check=check,
            passed=False,
            message=f"Error in {check.kind!r}: {type(exc).__name__}: {exc}",
        )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _format_lengths(*values: float) -> list[str]:
    """Keep four decimals unless they hide a nonzero length or a difference."""
    labels = [f"{v:.4f}" for v in values]
    distinct = len(set(values))
    hides_nonzero = any(v != 0 and float(label) == 0 for v, label in zip(values, labels))
    if len(set(labels)) == distinct and not hides_nonzero:
        return labels
    labels = [f"{v:.4e}" if v else "0" for v in values]
    if len(set(labels)) < distinct:
        return [f"{v:.16e}" if v else "0" for v in values]
    return labels


def _rel_close(a: float, b: float, tol: float) -> bool:
    """``a`` and ``b`` agree to within ``tol`` of the larger magnitude (equal
    values, including two zeros, always agree), so the verdict does not depend
    on the diagram's scale."""
    return a == b or abs(a - b) < tol * max(abs(a), abs(b))


def _side_ratios(p: Any, q: Any, la: Any, lb: Any) -> tuple[float, float]:
    """Signed offsets of ``p`` and ``q`` from the line la->lb, each as a
    fraction of |la lb| (the cross product divided by |la lb|^2), so the
    product of the two is dimensionless and scale-free."""
    (ax, ay), (bx, by) = _xy(la), _xy(lb)
    dx, dy = bx - ax, by - ay
    norm2 = dx * dx + dy * dy
    if norm2 == 0.0:
        return 0.0, 0.0
    out = []
    for pt in (p, q):
        x, y = _xy(pt)
        out.append((dx * (y - ay) - dy * (x - ax)) / norm2)
    return out[0], out[1]


def _near_exact(actual: float, expected: float, tol: float | None) -> bool:
    """Relative comparison for the prism measure checks: ``tol`` (the check's
    own) or EXACT_MEASURE_TOL, scaled by the larger magnitude (no absolute
    floor; an expected or measured 0 is exact-only)."""
    t = EXACT_MEASURE_TOL if tol is None else tol
    return actual == expected or abs(actual - expected) <= t * max(abs(actual), abs(expected))


_EXACT_LINEAR_TOL = 1e-9


def _image_expected(tf: Any, src: Any, sym: SymTable) -> tuple[float, float, float, str]:
    """Where the image of ``src`` under transform ``tf`` should be, as
    ``(x, y, anchor_distance, description)``. The anchor distance is from the
    transformation's anchor (centre, mirror, or the translation vector's
    length) to ``src``: the scale the check's tolerance is relative to. The
    point maths is shared with the point definitions (``to_sympy``)."""
    def point(pid: str, role: str) -> spg.Point:
        obj = sym[pid]
        if not isinstance(obj, spg.Point):
            raise UnsupportedOperand(f"image_of: {role} {pid!r} must be a point, got {type(obj).__name__}")
        return obj

    if not isinstance(src, spg.Point):
        raise UnsupportedOperand(f"image_of: the source must be a point, got {type(src).__name__}")
    sx, sy = _xy(src)
    match tf:
        case ir.TranslationTransform(from_point=a, to_point=b):
            pa, pb = point(a, "translation from_point"), point(b, "translation to_point")
            dx, dy = _xy(pb)[0] - _xy(pa)[0], _xy(pb)[1] - _xy(pa)[1]
            return sx + dx, sy + dy, math.hypot(dx, dy), f"translation by the vector {a!r} to {b!r}"
        case ir.DilationTransform(center=c, factor=k):
            ctr = point(c, "dilation center")
            img = dilate_point(src, ctr, k)
            return (*_xy(img), math.hypot(sx - _xy(ctr)[0], sy - _xy(ctr)[1]),
                    f"dilation about {c!r} by factor {k:g}")
        case ir.RotationTransform(center=c, angle=ang):
            ctr = point(c, "rotation center")
            img = rotate_point(src, ctr, ang)
            return (*_xy(img), math.hypot(sx - _xy(ctr)[0], sy - _xy(ctr)[1]),
                    f"rotation about {c!r} by {ang:g} rad ({math.degrees(ang):.1f}°)")
        case ir.ReflectionTransform(across=a):
            obj = sym[a]
            if not isinstance(obj, spg.Point):
                try:
                    _as_linear(obj)
                except TypeError:
                    raise UnsupportedOperand(
                        f"image_of: reflection 'across' {a!r} must be a point or a line, segment or ray, "
                        f"got {type(obj).__name__}"
                    ) from None
            img = reflect_point(src, obj, "image_of")
            if isinstance(obj, spg.Point):
                anchor = math.hypot(sx - _xy(obj)[0], sy - _xy(obj)[1])
            else:
                line = obj if isinstance(obj, spg.Line) else spg.Line(obj.p1, obj.p2)
                anchor = float(line.distance(src).evalf())
            return *_xy(img), anchor, f"reflection across {a!r}"
    raise ValueError(f"image_of: unknown transform {type(tf).__name__}")


def _xy(p: Any) -> tuple[float, float]:
    return float(p.x.evalf()), float(p.y.evalf())


def _numerically_collinear(pts: list, tol: float) -> bool:
    """Float-coordinate fallback for ``collinear``: every point lies within
    ``tol`` times the set's extent of the line through its two farthest-apart
    points (SymPy's exact test rejects float coordinates that are collinear
    only up to rounding, however large ``tol`` is)."""
    try:
        xy = [_xy(p) for p in pts]
    except (TypeError, ValueError, AttributeError):
        return False
    best = max(
        ((math.dist(a, b), a, b) for i, a in enumerate(xy) for b in xy[i + 1:]),
        default=(0.0, None, None),
    )
    extent, a, b = best
    if extent == 0.0:
        return True
    dx, dy = b[0] - a[0], b[1] - a[1]
    return all(abs(dx * (y - a[1]) - dy * (x - a[0])) / extent <= tol * extent for x, y in xy)


def _linear_contains(obj: Any, point: spg.Point, tol: float) -> bool:
    """Float-coordinate fallback for ``contains`` on a line, ray or segment:
    the point is within ``tol`` times max(|p1p2|, |p1 point|) of the object
    (clamped to the ray / segment extent)."""
    try:
        (x1, y1), (x2, y2), (px, py) = _xy(obj.p1), _xy(obj.p2), _xy(point)
    except (TypeError, ValueError, AttributeError):
        return False
    dx, dy = x2 - x1, y2 - y1
    length = math.hypot(dx, dy)
    if length == 0.0:
        return False
    u = ((px - x1) * dx + (py - y1) * dy) / (length * length)
    if isinstance(obj, spg.Segment):
        u = min(max(u, 0.0), 1.0)
    elif isinstance(obj, spg.Ray):
        u = max(u, 0.0)
    gap = math.hypot(px - (x1 + u * dx), py - (y1 + u * dy))
    return gap <= tol * max(length, math.hypot(px - x1, py - y1))


def _is_perpendicular(obj1, obj2, tol: float) -> bool:
    """Exact SymPy test, then a numeric fallback: the unit directions' dot
    product is below ``tol`` (the cosine of the angle, so scale-free)."""
    if _to_bool(obj1.is_perpendicular(obj2)):
        return True
    try:
        (a1, b1), (a2, b2) = (_xy(obj1.p1), _xy(obj1.p2)), (_xy(obj2.p1), _xy(obj2.p2))
        d1 = (b1[0] - a1[0], b1[1] - a1[1])
        d2 = (b2[0] - a2[0], b2[1] - a2[1])
        n = math.hypot(*d1) * math.hypot(*d2)
        return n > 0 and abs(d1[0] * d2[0] + d1[1] * d2[1]) <= tol * n
    except (TypeError, ValueError, AttributeError):
        return False


def _is_parallel(obj1, obj2, tol: float = _EXACT_LINEAR_TOL) -> bool:
    """Check parallelism symbolically, falling back to numerical cross-product for float coords."""
    try:
        result = _to_bool(obj1.is_parallel(obj2))
        if result:
            return True
    except Exception:
        pass
    # Numerical fallback: cross product of direction vectors
    try:
        d1 = obj1.direction
        d2 = obj2.direction
        cross = float(d1.x * d2.y - d1.y * d2.x)
        norm = (float(abs(d1.x) + abs(d1.y))) * (float(abs(d2.x) + abs(d2.y)))
        return abs(cross) < tol * norm if norm > 0 else True
    except Exception:
        return False


def _to_bool(expr: Any) -> bool:
    if isinstance(expr, bool):
        return expr
    try:
        return bool(expr)
    except Exception:
        return False


def _contains(
    obj: Any, point: spg.Point, tol: float, linear_tol: float | None = None
) -> bool:
    """Check whether obj contains point.

    A circle, ellipse, arc or sector (any curved object) is tested to within
    ``tol`` times its radius (the smaller semi-axis, for an ellipse, so a long
    thin ellipse keeps a meaningful tolerance), so the
    verdict does not depend on scale. A line, ray or segment is tested exactly
    first, then numerically within ``linear_tol`` (default ``tol``, relative
    to the object's size)."""
    if isinstance(obj, _ARC_LIKE):
        # On the curved edge only — see point_on_arc(), which the pick_on_object
        # rule in to_sympy.py shares, so the two can't drift apart. The check
        # passes its own radius-scaled tolerance; pick keeps its tight one.
        _cx, _cy, hr, vr = _conic_frame(obj, "contains", "object")
        return point_on_arc(point, obj, tol * min(hr, vr))
    if isinstance(obj, spg.Circle):
        d = float(point.distance(obj.center).evalf())
        r = float(obj.radius.evalf())
        return abs(d - r) < tol * r
    if isinstance(obj, RotatedEllipse):
        # A length-based gap (the tilted marker has no SymPy containment).
        gap = ellipse_boundary_gap(obj.frame, float(point.x.evalf()), float(point.y.evalf()))
        return abs(gap) < tol * min(obj.frame.a, obj.frame.b)
    if isinstance(obj, spg.Ellipse):
        # The same length-based gap as a tilted ellipse (rotation 0).
        hr, vr = float(obj.hradius.evalf()), float(obj.vradius.evalf())
        frame = EllipseFrame(
            float(obj.center.x.evalf()), float(obj.center.y.evalf()), hr, vr,
        )
        gap = ellipse_boundary_gap(frame, float(point.x.evalf()), float(point.y.evalf()))
        return abs(gap) < tol * min(hr, vr)
    exact = _to_bool(obj.contains(point))
    if exact or not isinstance(obj, _LINEAR_TYPES):
        return exact
    return _linear_contains(obj, point, tol if linear_tol is None else linear_tol)


_LINEAR_TYPES = (spg.Line, spg.Segment, spg.Ray)


def _as_linear(obj: Any):
    """Return obj if it is a linear geometry object, raising TypeError otherwise."""
    if isinstance(obj, _LINEAR_TYPES):
        return obj
    raise TypeError(f"Expected a linear object, got {type(obj).__name__}")


def _as_line(obj: Any) -> spg.Line:
    """Convert a LinearEntity to an infinite Line (for distance computation)."""
    if isinstance(obj, spg.Line):
        return obj
    if isinstance(obj, (spg.Segment, spg.Ray)):
        return spg.Line(obj.p1, obj.p2)
    raise TypeError(f"Cannot convert {type(obj).__name__} to Line")


_ARC_LIKE = (Arc, Sector, EllipticalArc, EllipticalSector)


def _conic_frame(obj: Any, kind: str, obj_id: str) -> tuple[float, float, float, float]:
    """(cx, cy, hradius, vradius) of a circle, ellipse (tilted or not), arc,
    sector, elliptical arc or elliptical sector; a circular object has
    hradius == vradius. The tilt is not part of the return: a caller that needs
    the curve's direction (the tangent check) reads the ellipse's frame.
    Anything else is an UnsupportedOperand naming `kind` and `obj_id`."""
    if isinstance(obj, (Arc, Sector)):
        r = float(obj.radius.evalf())
        hr = vr = r
    elif isinstance(obj, (EllipticalArc, EllipticalSector) + FULL_ELLIPSE_TYPES):
        hr, vr = float(obj.hradius.evalf()), float(obj.vradius.evalf())
    else:
        raise UnsupportedOperand(
            f"{kind}: {obj_id!r} must be a circle, ellipse, arc or sector, got {type(obj).__name__}"
        )
    return float(obj.center.x.evalf()), float(obj.center.y.evalf()), hr, vr


def _circular_radius(obj: Any, kind: str, obj_id: str) -> float:
    """The single radius of a circular object. An ellipse has two radii, so a
    check that compares one radius cannot evaluate it: UnsupportedOperand."""
    _cx, _cy, hr, vr = _conic_frame(obj, kind, obj_id)
    if not radii_equal(hr, vr):
        raise UnsupportedOperand(
            f"{kind}: {obj_id!r} is an ellipse with two radii (hradius={hr:.4f}, "
            f"vradius={vr:.4f}), not a circle"
        )
    return hr


def _wrap_pi(x: float) -> float:
    """`x` (radians) wrapped to [-pi, pi)."""
    return (x + math.pi) % (2 * math.pi) - math.pi


def _ellipse_arcs_congruent(a: tuple, b: tuple, tol: float) -> bool:
    """Are two elliptical arcs congruent, i.e. is one a rigid motion of the
    other? Each is (hradius, vradius, start, end) in parametric angle, CCW.

    An ellipse's curvature varies along it, so equal span is not enough: the
    arcs must have equal axes (or axes swapped, a 90-degree turn) and their
    positions must be related by a symmetry of the ellipse. For an
    axis-aligned ellipse those are the reflections across either axis, the
    half turn and arc reversal: parametric angle t -> t + k*pi (k = 0, 1) or
    t -> -t + k*pi, the arc reversing under the reflections so it stays CCW.
    With swapped axes the same set is shifted by a quarter turn (pi/2).
    """
    a_hr, a_vr, a_s, a_e = a
    b_hr, b_vr, b_s, b_e = b
    # Radii compare relatively (tol is a fraction of the radius); the span and
    # positions below are angles in radians, so tol stays absolute for them.
    same = _rel_close(a_hr, b_hr, tol) and _rel_close(a_vr, b_vr, tol)
    swapped = _rel_close(a_hr, b_vr, tol) and _rel_close(a_vr, b_hr, tol)
    if not (same or swapped) or abs((a_e - a_s) - (b_e - b_s)) >= tol:
        return False
    base = 0.0 if same else math.pi / 2
    for k in (0, 1):
        shift = base + k * math.pi
        for image_start in (a_s + shift, -a_e + shift):
            if abs(_wrap_pi(b_s - image_start)) < tol:
                return True
    return False


def _check_congruent_arcs(arcs: list[str], sym: SymTable, tol: float) -> tuple[bool, str]:
    """Compare a list of arcs/sectors for congruence.

    Circular ones are congruent when they have equal radius and equal
    (reflex-aware) central-angle sweep. Elliptical ones need the symmetry
    condition in `_ellipse_arcs_congruent`; a circle and a genuine ellipse are
    never congruent, and an elliptical arc whose two radii are equal is just a
    circular arc.

    Sweep math comes from `to_sympy.arc_param_frame()` (parametric angle,
    which is the polar angle for a circular arc) — not from `render_util`,
    which owns arc math for *rendering* only.
    """
    frames: list[tuple[float, float, float, float]] = []
    for arc_id in arcs:
        obj = sym[arc_id]
        if not isinstance(obj, _ARC_LIKE):
            return False, f"Object {arc_id!r} is not an arc or sector (got {type(obj).__name__})"
        _cx, _cy, hr, vr, start, end = arc_param_frame(obj)
        frames.append((hr, vr, start, end))

    def circular(f: tuple[float, float, float, float]) -> bool:
        return radii_equal(f[0], f[1])

    def congruent(f: tuple[float, float, float, float], g: tuple[float, float, float, float]) -> bool:
        if circular(f) != circular(g):
            return False
        if circular(f):
            return _rel_close(f[0], g[0], tol) and abs((f[3] - f[2]) - (g[3] - g[2])) < tol
        return _ellipse_arcs_congruent(f, g, tol)

    if all(congruent(frames[0], f) for f in frames[1:]):
        return True, ""

    def describe(arc_id: str, f: tuple[float, float, float, float]) -> str:
        if circular(f):
            return f"{arc_id}=(r={f[0]:.4f}, sweep={math.degrees(f[3] - f[2]):.2f}°)"
        return (
            f"{arc_id}=(hradius={f[0]:.4f}, vradius={f[1]:.4f}, "
            f"t={math.degrees(f[2]):.1f}°→{math.degrees(f[3]):.1f}°)"
        )

    msg = "Arcs not congruent: " + ", ".join(describe(i, f) for i, f in zip(arcs, frames))
    if len({circular(f) for f in frames}) > 1:
        msg += " (a circle and an ellipse are never congruent)"
    return False, msg


def _length_of(obj: Any, obj_id: str) -> float:
    """Length of a segment-like object or of an arc/sector's curved edge.

    A sector counts its curved edge only. A full circle has no single
    "length" for these checks: UnsupportedOperand pointing at the radius
    checks (an ellipse at equal_radius, which compares both radii). A
    degenerate arc or an object of another type is also an UnsupportedOperand
    naming the id."""
    if isinstance(obj, spg.Segment):
        return float(obj.length.evalf())
    if isinstance(obj, _LINEAR_TYPES):
        return float(obj.p1.distance(obj.p2).evalf())
    if isinstance(obj, _ARC_LIKE):
        try:
            return curve_length(obj)
        except CurveMeasureError as exc:
            raise UnsupportedOperand(f"length: {obj_id!r}: {exc}") from exc
    if isinstance(obj, spg.Circle) or (
        isinstance(obj, FULL_ELLIPSE_TYPES) and radii_equal(float(obj.hradius.evalf()), float(obj.vradius.evalf()))
    ):
        raise UnsupportedOperand(
            f"length: {obj_id!r} is a full circle, which has no single length here; "
            f"use a radius check (radius_equals / equal_radius)"
        )
    if isinstance(obj, FULL_ELLIPSE_TYPES):
        raise UnsupportedOperand(
            f"length: {obj_id!r} is a full ellipse, which has no single length here "
            f"(its two radii differ); compare it with equal_radius (it compares both radii)"
        )
    raise UnsupportedOperand(f"length: {obj_id!r} is a {type(obj).__name__}, which has no length")


# ---------------------------------------------------------------------------
# Render-op angle validation
# ---------------------------------------------------------------------------

def check_render_angles(
    diagram: ir.DiagramIR,
    sym: SymTable | None = None,
    *,
    require_drawn_arms: bool = False,
) -> list[str]:
    """Check mark arms against drawn strokes when requested with compiled geometry.

    Standalone labels and definition-only checks accept implicit construction
    lines too. Avoid building the expensive structural pairs unless needed.
    """
    marks = [
        (op.kind, angle)
        for op in diagram.render if isinstance(op, (ir.MarkAngles, ir.MarkRightAngles))
        for angle in op.angles
    ]
    structural = [(op.kind, op.angle) for op in diagram.render if isinstance(op, ir.LabelAngle)]
    errors: list[str] = []
    if (marks or structural) and require_drawn_arms and sym is not None:
        strokes = list(_drawn_strokes(diagram, sym))
        tol = ANGLE_ARM_REL_TOL * _figure_extent(sym)
        names = {op.p: op.text for op in diagram.render if isinstance(op, ir.LabelPoint) and op.text}
        for kind, angle in marks:
            for arm in (angle.a, angle.b):
                if not _arm_drawn(strokes, sym.get(angle.o), sym.get(arm), tol):
                    vertex, end = names.get(angle.o, angle.o), names.get(arm, arm)
                    if sym.get(angle.o) is not None and sym.get(angle.o) == sym.get(arm):
                        errors.append(
                            f"{kind}: {vertex!r} and {end!r} coincide. Choose a different point "
                            "along the intended arm to define its direction."
                        )
                        continue
                    errors.append(
                        f"{kind}: missing drawn arm from {vertex!r} toward {end!r}. "
                        f"Draw the segment from {vertex!r} to {end!r} or a line covering it."
                    )
        # Like a mark, a label can use a direction point beyond the end
        # of a visible segment. Keep the implicit-line fallback for labels.
        implicit = None
        for kind, angle in structural:
            for arm in (angle.a, angle.b):
                if _arm_drawn(strokes, sym.get(angle.o), sym.get(arm), tol):
                    continue
                if implicit is None:
                    implicit = _build_linear_pairs(diagram, sym)
                _validate_arm(arm, angle.o, kind, implicit, errors)
        return errors
    structural.extend(marks)
    if structural:
        pairs = _build_linear_pairs(diagram, sym)
        for kind, angle in structural:
            for arm in (angle.a, angle.b):
                _validate_arm(arm, angle.o, kind, pairs, errors)
    return errors


_LinearFrame = tuple[str, float, float, float, float]


def _drawn_strokes(diagram: ir.DiagramIR, sym: SymTable) -> Iterator[_LinearFrame]:
    """Straight parts of the same lowered drawing both renderers consume."""
    view = lower_render(effective_diagram(diagram), sym)
    for op in view.render:
        if isinstance(op, ir.OrderedPolygon):
            points = [sym[p] for p in op.points]
            points.append(points[0])
        elif isinstance(op, ir.Draw):
            obj = sym.get(op.obj)
            if isinstance(obj, (spg.Line, spg.Ray, spg.Segment)):
                frame = _linear_frame(obj)
                if frame:
                    if view.styles.get(op.style, {}).get("clip") == "own_extent":
                        frame = ("segment", *frame[1:])
                    yield frame
                continue
            if isinstance(obj, spg.Polygon):
                points = [*obj.vertices, obj.vertices[0]]
            elif isinstance(obj, list):  # Open polyline
                points = obj
            elif isinstance(obj, (Sector, EllipticalSector)):
                points = [obj.start, obj.center, obj.end]
            else:
                continue
        else:
            continue
        for p, q in zip(points, points[1:]):
            start, end = (float(p.x), float(p.y)), (float(q.x), float(q.y))
            if start != end:
                yield ("segment", *start, *end)


def _arm_drawn(strokes: list[_LinearFrame], vertex: Any, arm: Any, tol: float) -> bool:
    """The stroke must reach the vertex and continue in the marked direction.

    A helper point can lie beyond the end of a visible edge. Conversely a
    collinear segment ending at the vertex from the wrong side is no arm.
    """
    if not isinstance(vertex, spg.Point2D) or not isinstance(arm, spg.Point2D):
        return False
    vx, vy = float(vertex.x), float(vertex.y)
    dx, dy = float(arm.x) - vx, float(arm.y) - vy
    length = math.hypot(dx, dy)
    if length == 0:
        return False
    for frame in strokes:
        kind, x, y, u, v = frame
        if not _near_linear(frame, vertex, tol):
            continue
        if abs(dx * (v - y) - dy * (u - x)) > tol * math.hypot(u - x, v - y):
            continue
        if kind == "line" or (kind == "ray" and dx * (u - x) + dy * (v - y) > 0):
            return True
        # Finite edge, or a ray pointing back toward the vertex. At least
        # one endpoint must project onto the positive side of the arm.
        if max(dx * (x - vx) + dy * (y - vy), dx * (u - vx) + dy * (v - vy)) > tol * length:
            return True
    return False


def _build_linear_pairs(
    diagram: ir.DiagramIR,
    sym: SymTable | None = None,
) -> set[frozenset]:
    """Return the set of {p, q} pairs that share a linear object in the diagram
    (effective view: synthesized segments/polygons count, see derived.py)."""
    defs = effective_defs(diagram)
    pts_on: dict[str, set[str]] = {}  # obj_id -> set of point ids on that obj

    for stmt in defs:
        match stmt:
            case ir.LineThrough(id=oid, p=p, q=q):
                pts_on.setdefault(oid, set()).update([p, q])
            case ir.Segment(id=oid, a=a, b=b):
                pts_on.setdefault(oid, set()).update([a, b])
            case ir.Ray(id=oid, a=a, b=b):
                pts_on.setdefault(oid, set()).update([a, b])
            case ir.PointIntersection(id=pid, obj1=o1, obj2=o2):
                pts_on.setdefault(o1, set()).add(pid)
                pts_on.setdefault(o2, set()).add(pid)
            case ir.PointOn(id=pid, on=obj):
                pts_on.setdefault(obj, set()).add(pid)
            case ir.PointMidpoint(id=pid, p=p, q=q):
                pts_on.setdefault(f"__mid_{pid}", set()).update([pid, p, q])
            case ir.PointFoot(id=pid, onto=obj):
                pts_on.setdefault(obj, set()).add(pid)
            case ir.PointBetween(id=pid, a=a, b=b):
                # PointBetween lies on the virtual segment a-b
                pts_on.setdefault(f"__between_{pid}", set()).update([pid, a, b])
            case ir.Triangle(id=oid, a=a, b=b, c=c):
                pts_on[f"{oid}__ab"] = {a, b}
                pts_on[f"{oid}__bc"] = {b, c}
                pts_on[f"{oid}__ac"] = {a, c}
            case ir.Polygon(id=oid, points=pts):
                for i, pt in enumerate(pts):
                    nxt = pts[(i + 1) % len(pts)]
                    pts_on[f"{oid}__{i}"] = {pt, nxt}
            case ir.LinePerpendicularThrough(id=oid, through=p):
                pts_on.setdefault(oid, set()).add(p)
            case ir.LineParallelThrough(id=oid, through=p):
                pts_on.setdefault(oid, set()).add(p)
            case ir.LineAngleBisector(id=oid, vertex=v):
                pts_on.setdefault(oid, set()).add(v)
            case ir.LineTangent(id=oid, point=p):
                pts_on.setdefault(oid, set()).add(p)

    # When sym is available, check if any point geometrically lies on a
    # line/segment/ray it isn't structurally connected to.
    if sym is not None:
        linear_objs: dict[str, Any] = {
            oid: obj for oid, obj in sym.items()
            if isinstance(obj, (spg.Line, spg.Segment, spg.Ray))
        }
        # Polygon/Triangle sides are also valid places for a point to lie for
        # angle-mark purposes (e.g. a point_on() point placed on a polygon's
        # side without being one of its named vertices) — sympy exposes
        # these as .sides (a list of Segment objects) on both Polygon and
        # its Triangle subclass. The structural pass above already handles a
        # polygon's own named vertices via its own pts_on entries; this
        # geometric fallback is specifically for points NOT already known to
        # be on that side structurally, so it needs its own synthetic ids —
        # reusing the polygon's oid would silently merge into (and be
        # shadowed by) the structural entry already keyed on that oid.
        # The faces of a ``trusted_faces`` kind (derived registry) are
        # skipped: a block stack's up to 400 column top faces, each side an
        # exact radical segment, would make this pass test every point
        # against 1600 segments (about a minute); they are faces of a drawn
        # solid, not lines a point is placed on.
        solid_faces = {stmt.id for stmt in defs if DERIVED_REGISTRY.is_trusted_face(stmt, sym)}
        for oid, obj in sym.items():
            if isinstance(obj, spg.Polygon) and oid not in solid_faces:
                for i, side in enumerate(obj.sides):
                    linear_objs[f"{oid}__contains_side{i}"] = side
        # A Sector/EllipticalSector's two straight radii (center-start and
        # center-end) are also valid angle-mark legs — e.g. marking the
        # sector's own subtended angle at its center. Sector/EllipticalSector
        # are lightweight marker types (to_sympy.py), not sympy geometry
        # objects, so their radii must be synthesized as Segments here rather
        # than read off an existing .sides-style attribute.
        for oid, obj in sym.items():
            if isinstance(obj, (Sector, EllipticalSector)):
                linear_objs[f"{oid}__radius_start"] = spg.Segment(obj.center, obj.start)
                linear_objs[f"{oid}__radius_end"] = spg.Segment(obj.center, obj.end)
        # point_reflect (point-symmetry mode) and point_dilate are always
        # collinear with their own defining points by construction — source,
        # across/center, and the result all lie on one line — but that fact
        # is only visible here, not to whichever strategy produced the IR
        # (the recipe DSL's ReflectionOp, or structured/pydsl building
        # PointReflect/PointDilate directly, none of which carry a distinct
        # "this result is collinear with X, Y" marker once lowered), so
        # fixing this once here — shared by every strategy — is more direct
        # than teaching each producing pathway to separately emit a
        # synthetic linear def. Mirror-mode point_reflect (across a line/
        # segment/ray) is NOT collinear with source in general, so it's
        # deliberately excluded — only checked when `across` resolves to a
        # point. Guarded against degenerate (coincident) inputs, which would
        # otherwise raise constructing spg.Line — lower.py already rejects
        # these for the recipe DSL's own ops, but this path is shared with
        # strategies that build the IR directly and may not pre-validate it.
        for stmt in defs:
            match stmt:
                case ir.PointReflect(id=oid, source=source_id, across=across_id):
                    across_obj = sym.get(across_id)
                    source_obj = sym.get(source_id)
                    if (
                        isinstance(across_obj, spg.Point2D)
                        and isinstance(source_obj, spg.Point2D)
                        and across_obj != source_obj
                    ):
                        linear_objs[f"{oid}__reflect_axis"] = spg.Line(source_obj, across_obj)
                case ir.PointDilate(id=oid, center=center_id, source=source_id):
                    center_obj = sym.get(center_id)
                    source_obj = sym.get(source_id)
                    if (
                        isinstance(center_obj, spg.Point2D)
                        and isinstance(source_obj, spg.Point2D)
                        and center_obj != source_obj
                    ):
                        linear_objs[f"{oid}__dilate_line"] = spg.Line(center_obj, source_obj)
        # Points referenced by angle triples in render ops must be eligible for
        # geometric validation even when implicit (__-prefixed) — the resolver
        # in angle_pairs.py synthesizes such points on real lines by construction.
        referenced_by_angle_ops: set[str] = set()
        for op in diagram.render:
            match op:
                case ir.MarkAngles(angles=angles) | ir.MarkRightAngles(angles=angles):
                    for ang in angles:
                        referenced_by_angle_ops.update((ang.a, ang.o, ang.b))
                case ir.LabelAngle(angle=ang):
                    referenced_by_angle_ops.update((ang.a, ang.o, ang.b))
        point_ids = [
            pid for pid, obj in sym.items()
            if isinstance(obj, spg.Point2D)
            and (not pid.startswith("__") or pid in referenced_by_angle_ops)
        ]
        # SymPy's containment is exact (a float coordinate off a line by 1e-10 is "not on it"),
        # so a figure built with floats is also accepted within a hair of the line: a fraction of
        # the figure's size (ANGLE_ARM_REL_TOL), far below anything visible.
        extent = _figure_extent(sym)
        for oid, line_obj in linear_objs.items():
            existing = pts_on.get(oid, set())
            frame = _linear_frame(line_obj)
            for pid in point_ids:
                if pid in existing:
                    continue
                pt_obj = sym[pid]
                try:
                    if line_obj.contains(pt_obj) or _near_linear(frame, pt_obj, ANGLE_ARM_REL_TOL * extent):
                        pts_on.setdefault(oid, set()).add(pid)
                except (TypeError, ValueError):
                    continue

    pairs: set[frozenset] = set()
    for obj_pts in pts_on.values():
        pts_list = list(obj_pts)
        for i in range(len(pts_list)):
            for j in range(i + 1, len(pts_list)):
                pairs.add(frozenset([pts_list[i], pts_list[j]]))
    return pairs


# How close (as a fraction of the figure's size) a point must be to a drawn line, segment or
# ray to count as on it when marking an angle: float rounding, not a visible miss.
ANGLE_ARM_REL_TOL = 1e-6


def _figure_extent(sym: SymTable) -> float:
    """Bounding-box diagonal of the compiled points (1.0 when there are none to measure)."""
    xs, ys = [], []
    for obj in sym.values():
        if isinstance(obj, spg.Point2D):
            try:
                xs.append(float(obj.x))
                ys.append(float(obj.y))
            except (TypeError, ValueError):
                continue
    return math.hypot(max(xs) - min(xs), max(ys) - min(ys)) or 1.0 if xs else 1.0


def _linear_frame(obj: Any) -> _LinearFrame | None:
    """(kind, x1, y1, x2, y2) of a line/segment/ray as floats, or None when it has no numeric
    form (symbolic) or is degenerate."""
    try:
        (p, q) = obj.points
        x1, y1, x2, y2 = float(p.x), float(p.y), float(q.x), float(q.y)
    except (TypeError, ValueError, AttributeError):
        return None
    if math.hypot(x2 - x1, y2 - y1) == 0.0:
        return None
    kind = "segment" if isinstance(obj, spg.Segment) else "ray" if isinstance(obj, spg.Ray) else "line"
    return kind, x1, y1, x2, y2


def _near_linear(frame: _LinearFrame | None, pt: Any, tol: float) -> bool:
    """Is ``pt`` within ``tol`` of the line (a segment or ray: of the part of it that is drawn)?"""
    if frame is None:
        return False
    try:
        px, py = float(pt.x), float(pt.y)
    except (TypeError, ValueError):
        return False
    kind, x1, y1, x2, y2 = frame
    length = math.hypot(x2 - x1, y2 - y1)
    along = ((px - x1) * (x2 - x1) + (py - y1) * (y2 - y1)) / length
    across = abs((px - x1) * (y2 - y1) - (py - y1) * (x2 - x1)) / length
    if across > tol:
        return False
    if kind == "segment":
        return -tol <= along <= length + tol
    if kind == "ray":
        return along >= -tol
    return True


def _validate_arm(
    arm: str,
    o: str,
    kind: str,
    pairs: set[frozenset],
    errors: list[str],
) -> None:
    if frozenset([arm, o]) in pairs:
        return
    hint = (
        " (choose a point on each intended arm, e.g. an existing endpoint on the correct side)"
        if kind == "label_angle"
        else f" (to mark an angle at {o}, draw a segment from {o} to each leg point)"
    )
    errors.append(
        f"{kind}: point {arm!r} does not lie on any line/segment/ray through vertex {o!r}{hint}"
    )


def _angle_at(a: spg.Point2D, vertex: spg.Point2D, b: spg.Point2D) -> float:
    """Unsigned angle at vertex in configuration a-vertex-b (radians, [0, π])."""
    vax = float((a.x - vertex.x).evalf())
    vay = float((a.y - vertex.y).evalf())
    vbx = float((b.x - vertex.x).evalf())
    vby = float((b.y - vertex.y).evalf())
    dot = vax * vbx + vay * vby
    mag_a = math.sqrt(vax ** 2 + vay ** 2)
    mag_b = math.sqrt(vbx ** 2 + vby ** 2)
    if mag_a < 1e-15 or mag_b < 1e-15:
        raise ValueError("Degenerate angle: vertex coincides with a leg point")
    cos_val = max(-1.0, min(1.0, dot / (mag_a * mag_b)))
    return math.acos(cos_val)


def _candidate_angles_at(
    vertex_id: str,
    sym: "SymTable",
    target_deg: float,
    tol: float,
) -> list[str]:
    """Find all non-implicit point pairs at vertex whose angle matches target_deg."""
    if vertex_id not in sym or not isinstance(sym[vertex_id], spg.Point2D):
        return []
    vertex = sym[vertex_id]
    pts = [
        (k, v) for k, v in sym.items()
        if isinstance(v, spg.Point2D) and k != vertex_id and not k.startswith("__")
    ]
    matches = []
    for i in range(len(pts)):
        for j in range(i + 1, len(pts)):
            a_id, a_pt = pts[i]
            b_id, b_pt = pts[j]
            try:
                deg = math.degrees(_angle_at(a_pt, vertex, b_pt))
                if abs(deg - target_deg) < tol:
                    matches.append(f"{a_id}-{vertex_id}-{b_id}={deg:.1f}°")
            except (ValueError, ZeroDivisionError):
                continue
    return matches
