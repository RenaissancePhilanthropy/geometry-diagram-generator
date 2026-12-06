# geometry_diagrams/ir/angle_pairs.py
"""Post-compile resolver for mark_angle_pair annotations.

lower.py cannot compute which specific rays realize a mark_angle_pair
relation (e.g. "alternate interior") because it has no SymPy access and the
vertices involved are often intersection points with no closed-form
coordinates until compile_defs runs. This module resolves each
PendingAnglePair against the compiled SymTable, using the same
signed-cross-product side test already used elsewhere in this codebase
(see to_sympy.py's _cross_sign, and the SameSide/OppositeSide checks).

Call this after compile_defs and before run_checks/rendering.

The arm points it synthesizes (``__pair{i}_{V}_line`` / ``_trans``) are written into the SymTable for
this render AND appended to the returned IR as hidden ``point_dilate`` definitions, so a recompile of
the stored IR (eval structural checks, regrade, re-render, the facade's query/verify) defines them
too instead of silently dropping the marks that use them.
"""
from __future__ import annotations

import math
import re

import sympy as sp
import sympy.geometry as spg

from .errors import IRCompileError
from .ir import DiagramIR, MarkAngles, AnglePoints, PointDilate
from .to_sympy import SymTable, _cross_sign


_SAME_VERTICES_MSG = "vertices must be two distinct points"


def _ray_on_vertex_msg(ray_id: str) -> str:
    return (
        f"rays_along point {ray_id!r} coincides with its vertex — "
        f"name a DIFFERENT point on the other line through that vertex"
    )


def _side(v1: spg.Point2D, v2: spg.Point2D, p: spg.Point2D) -> int:
    """Which side of line v1->v2 point p is on. Raises if p is on the line."""
    cross_val = float(_cross_sign(v1, v2, p).evalf())
    # Compare the point's distance from the line, relative to the larger of
    # |v1 v2| and |v1 p|, so the test does not depend on the diagram's scale.
    line_len = math.hypot(float(v2.x - v1.x), float(v2.y - v1.y))
    reach = max(line_len, math.hypot(float(p.x - v1.x), float(p.y - v1.y)))
    if line_len == 0.0 or abs(cross_val) < 1e-9 * line_len * reach:
        raise ValueError(f"point {p} is collinear with the reference line — cannot determine side")
    return 1 if cross_val > 0 else -1


def _mirror(vertex: spg.Point2D, p: spg.Point2D) -> spg.Point2D:
    """Point symmetric to p through vertex (same idiom as PointReflect in to_sympy.py)."""
    return spg.Point(2 * vertex.x - p.x, 2 * vertex.y - p.y)


def _unit_from_vertex(vertex: spg.Point2D, mirror_point: spg.Point2D) -> spg.Point2D:
    """Point at unit distance from vertex, in the direction of mirror_point.

    Only the ray DIRECTION matters for an angle mark; placing synthesized
    points at unit distance (rather than full mirror distance) keeps them
    from inflating the auto-computed TikZ canvas bounds.
    """
    dx = mirror_point.x - vertex.x
    dy = mirror_point.y - vertex.y
    length = sp.sqrt(dx ** 2 + dy ** 2)
    ux, uy = dx / length, dy / length
    return spg.Point(vertex.x + ux, vertex.y + uy)


def _angle_rad(vertex: spg.Point2D, a: spg.Point2D, b: spg.Point2D) -> float:
    """Unsigned angle at vertex between rays vertex->a and vertex->b, in radians."""
    v1x, v1y = float(a.x - vertex.x), float(a.y - vertex.y)
    v2x, v2y = float(b.x - vertex.x), float(b.y - vertex.y)
    dot = v1x * v2x + v1y * v2y
    cross = abs(v1x * v2y - v1y * v2x)
    return math.atan2(cross, dot)


def _dist(p: spg.Point2D, q: spg.Point2D) -> float:
    return float(sp.sqrt((p.x - q.x) ** 2 + (p.y - q.y) ** 2).evalf())


def resolve_angle_pairs(diagram_ir: DiagramIR, sym: SymTable) -> DiagramIR:
    """Replace every PendingAnglePair with concrete MarkAngles render ops.

    Mutates `sym` in place to register any synthesized implicit points, so
    the caller's existing `sym` reference remains valid for rendering.
    Returns a new DiagramIR (render extended, pending_angle_pairs cleared);
    returns `diagram_ir` unchanged (same object) if there's nothing to do.
    """
    if not diagram_ir.pending_angle_pairs:
        return diagram_ir

    new_render = list(diagram_ir.render)
    new_defs: list[PointDilate] = []

    def _synth(pid: str, vertex_id: str, from_id: str) -> None:
        """The unit point from ``vertex_id`` pointing AWAY from ``from_id``: in ``sym`` for this
        render, and as a hidden definition (V + (-1/|V R|)(R - V) is that point) for a recompile."""
        v, r = sym[vertex_id], sym[from_id]
        sym[pid] = _unit_from_vertex(v, _mirror(v, r))
        new_defs.append(PointDilate(id=pid, center=vertex_id, source=from_id, ratio=-1.0 / _dist(v, r)))


    for i, pending in enumerate(diagram_ir.pending_angle_pairs):
        def_id = f"mark_angle_pair {pending.v1}-{pending.v2}"

        def _lookup(point_id: str) -> spg.Point2D:
            try:
                obj = sym[point_id]
            except KeyError as exc:
                raise IRCompileError(
                    def_id,
                    f"unknown point id {point_id!r} in mark_angle_pair",
                ) from exc
            if not isinstance(obj, spg.Point2D):
                raise IRCompileError(
                    def_id,
                    f"{point_id!r} is not a point ({type(obj).__name__}) — vertices "
                    f"and rays_along must name point ids, not line/segment ids",
                )
            return obj

        v1, v2 = _lookup(pending.v1), _lookup(pending.v2)
        r1, r2 = _lookup(pending.ray_ref_v1), _lookup(pending.ray_ref_v2)

        # Id-equality checks first, then the same questions by coordinates
        # (distinct ids can still be the same point).
        if pending.v1 == pending.v2:
            raise IRCompileError(def_id, _SAME_VERTICES_MSG)
        for ray_id, vertex_id in ((pending.ray_ref_v1, pending.v1), (pending.ray_ref_v2, pending.v2)):
            if ray_id == vertex_id:
                raise IRCompileError(def_id, _ray_on_vertex_msg(ray_id))
        if _dist(v1, v2) < 1e-9:
            raise IRCompileError(def_id, _SAME_VERTICES_MSG)
        for ray_id, ray_pt, vertex_pt in (
            (pending.ray_ref_v1, r1, v1),
            (pending.ray_ref_v2, r2, v2),
        ):
            if _dist(ray_pt, vertex_pt) < 1e-9:
                raise IRCompileError(def_id, _ray_on_vertex_msg(ray_id))

        try:
            s1 = _side(v1, v2, r1)
        except ValueError as exc:
            raise IRCompileError(
                def_id,
                f"rays_along point {pending.ray_ref_v1!r} lies on the line through "
                f"{pending.v1!r} and {pending.v2!r} (the transversal) — it cannot pick "
                f"a side. Choose a point on the OTHER line through that vertex instead "
                f"(any point on that line works)."
            ) from exc
        try:
            s2_natural = _side(v1, v2, r2)
        except ValueError as exc:
            raise IRCompileError(
                def_id,
                f"rays_along point {pending.ray_ref_v2!r} lies on the line through "
                f"{pending.v1!r} and {pending.v2!r} (the transversal) — it cannot pick "
                f"a side. Choose a point on the OTHER line through that vertex instead "
                f"(any point on that line works)."
            ) from exc

        want_s2 = s1 if pending.relation == "corresponding" else -s1

        if s2_natural == want_s2:
            line_ray_v2_id = pending.ray_ref_v2
        else:
            line_ray_v2_id = f"__pair{i}_{pending.v2}_line"
            _synth(line_ray_v2_id, pending.v2, pending.ray_ref_v2)

        if pending.relation == "corresponding":
            trans_ray_v1_id = pending.v2  # toward the other vertex — always a real named point
            trans_ray_v2_id = f"__pair{i}_{pending.v2}_trans"
            _synth(trans_ray_v2_id, pending.v2, pending.v1)  # away from the other vertex
        elif pending.relation == "alternate_interior":
            trans_ray_v1_id = pending.v2
            trans_ray_v2_id = pending.v1
        else:  # alternate_exterior
            trans_ray_v1_id = f"__pair{i}_{pending.v1}_trans"
            _synth(trans_ray_v1_id, pending.v1, pending.v2)
            trans_ray_v2_id = f"__pair{i}_{pending.v2}_trans"
            _synth(trans_ray_v2_id, pending.v2, pending.v1)

        # The two lines through v1 and v2 (other than the transversal) are
        # assumed parallel by construction — verify that numerically, since a
        # wrongly-placed "parallel" line would otherwise silently get
        # equal-looking tick marks on unequal angles (the old recipes'
        # pairwise AngleEqual checks used to catch this; the DSL rewrite
        # dropped that guardrail).
        angle1 = _angle_rad(v1, sym[pending.ray_ref_v1], sym[trans_ray_v1_id])
        angle2 = _angle_rad(v2, sym[line_ray_v2_id], sym[trans_ray_v2_id])
        if abs(angle1 - angle2) > 5e-3:
            deg1, deg2 = math.degrees(angle1), math.degrees(angle2)
            raise IRCompileError(
                f"mark_angle_pair {pending.v1}-{pending.v2}",
                f"resolved angles differ: {deg1:.1f}° at {pending.v1} vs {deg2:.1f}° "
                f"at {pending.v2} — a {pending.relation} pair requires the two lines "
                f"through the vertices to be PARALLEL; check that both rays_along "
                f"points lie on lines that are actually parallel to each other",
            )

        new_render.append(MarkAngles(
            angles=[AnglePoints(a=pending.ray_ref_v1, o=pending.v1, b=trans_ray_v1_id)],
            group=pending.group,
        ))
        new_render.append(MarkAngles(
            angles=[AnglePoints(a=line_ray_v2_id, o=pending.v2, b=trans_ray_v2_id)],
            group=pending.group,
        ))

    new_ids = {d.id for d in new_defs}
    define = [d for d in diagram_ir.define if d.id not in new_ids] + new_defs  # a stale copy is replaced
    return diagram_ir.model_copy(update={"define": define, "render": new_render, "pending_angle_pairs": []})


_PAIR_ID = re.compile(r"^__pair(\d+)_(.+)_(line|trans)$")


def restore_pair_points(diagram_ir: DiagramIR) -> DiagramIR:
    """Define the arm points of an IR stored before ``resolve_angle_pairs`` kept them.

    Older stored figures have ``MarkAngles`` ops pointing at ``__pair{i}_{V}_trans`` / ``_line`` ids
    that no definition owns, so a recompile drops those marks. The two marks of one pair are
    consecutive ops, and the relation is readable from which ids exist: a ``_trans`` at both vertices
    is alternate exterior, only at the second corresponding, neither alternate interior. Each point is
    rebuilt as the resolver made it (a unit point from V away from the other vertex; for ``_line``,
    along the first arm's direction from the second vertex, or against it unless the pair is
    corresponding) and added as a hidden ``point_fixed``. Returns ``diagram_ir`` itself when no mark
    has a dangling pair id.
    """
    from .ir import LineThrough, PointFixed
    from .to_sympy import compile_defs, float_point_table

    defined = {d.id for d in diagram_ir.define}
    ops = diagram_ir.render
    dangling: dict[int, dict[str, tuple[int, str]]] = {}   # pair index -> id -> (op index, vertex)
    for j, op in enumerate(ops):
        if isinstance(op, MarkAngles):
            for ang in op.angles:
                for pid in (ang.a, ang.b):
                    m = _PAIR_ID.match(pid)
                    if m and pid not in defined:
                        dangling.setdefault(int(m[1]), {})[pid] = (j, ang.o)
    if not dangling:
        return diagram_ir
    try:
        pts = float_point_table(compile_defs(diagram_ir))
    except Exception:
        return diagram_ir

    def unit(frm, to):
        d = math.hypot(to[0] - frm[0], to[1] - frm[1])
        return ((to[0] - frm[0]) / d, (to[1] - frm[1]) / d) if d > 1e-12 else None

    added: dict[str, tuple[float, float]] = {}
    vertex_of: dict[str, str] = {pid: vertex for found in dangling.values() for pid, (_, vertex) in found.items()}
    for idx, found in dangling.items():
        marks = sorted({j for j, _ in found.values()})
        if len(marks) == 2:                       # alternate exterior: both marks carry a synthesized id
            first, second = marks
        else:                                     # the pair's first mark is the one before
            second, first = marks[0], marks[0] - 1
            if first < 0:
                continue
        m1, m2 = ops[first], ops[second]
        if not (isinstance(m1, MarkAngles) and isinstance(m2, MarkAngles)):
            continue
        v1, v2 = m1.angles[0].o, m2.angles[0].o
        if v1 not in pts or v2 not in pts:
            continue
        trans = {pid: vertex for pid, (_, vertex) in found.items() if pid.endswith("_trans")}
        for pid, vertex in trans.items():
            other = v2 if vertex == v1 else v1
            u = unit(pts[other], pts[vertex])     # away from the other vertex
            if u:
                added[pid] = (pts[vertex][0] + u[0], pts[vertex][1] + u[1])
        for pid, (_, vertex) in found.items():
            if not pid.endswith("_line"):
                continue
            ref = next((p for p in (m1.angles[0].a, m1.angles[0].b) if p in pts and p != v2), None)
            u = unit(pts[v1], pts[ref]) if ref else None
            if not u:
                continue
            corresponding = (len(trans) == 1 and next(iter(trans)).startswith(f"__pair{idx}_{v2}_"))
            sign = 1.0 if corresponding else -1.0
            added[pid] = (pts[vertex][0] + sign * u[0], pts[vertex][1] + sign * u[1])
    if not added:
        return diagram_ir
    # a hidden line from the vertex through each point: the angle-mark arm check wants a defined
    # line through the vertex that holds the arm point (point_dilate gives it one in a fresh run)
    new_defs: list = []
    for pid, (x, y) in added.items():
        new_defs.append(PointFixed(id=pid, x=x, y=y))
        new_defs.append(LineThrough(id=f"{pid}_arm", p=vertex_of[pid], q=pid))
    return diagram_ir.model_copy(update={"define": list(diagram_ir.define) + new_defs})
