"""Composable "drawn line" structural checks: ``drawn_lines``, ``lines_parallel``,
``lines_perpendicular``, ``lines_crossed_by``, ``line_direction``, ``lines_marked`` and
``right_angle_marked``.

They read the straight lines a figure DRAWS and say nothing about how its points are
labelled, so a figure that names its transversal's crossings ``P`` and ``Q`` and one that
names them ``A`` and ``B`` are judged alike.

Vocabulary
----------
run: one distinct drawn line: a maximal set of drawn straight spans (``DrawingView.straights``)
    that are pairwise collinear within ``RUN_DIRECTION_TOLERANCE_DEG``, laterally within
    ``view.tolerance`` and overlap or touch (the union-find rule ``object_count`` uses), so a
    line drawn twice is one run and a detached collinear segment is another.
through X: X lies within ``view.tolerance`` of the DRAWN part of a span of the run.
not_through X: X lies farther than ``view.tolerance`` from the run's INFINITE line.
cross: the runs' directions differ by more than ``ANGLE_TOLERANCE_DEG``, the meet of their
    infinite lines is on the drawn part of both, and both extend at least twice the tolerance
    past it on both sides (a line that merely ends on the other is a T-junction, not a cut).

Line selector (one argument form for every ``lines`` entry): a string ``"m"`` or
``{name: m}`` (the name written on a drawn line: a ``label_segment`` on a drawn linear
object along the run, else a point label on a point of the run, else a free text within
``LINE_NAME_REACH_FRACTION`` of the run), ``{through: P}``, ``{through: [P, Q]}``,
``{through: P, not_through: Q}`` and ``{direction: horizontal|vertical}``, in any
combination. Point names in ``through``/``not_through`` go through ``NameResolver`` (with the
record's ``variable_ids``).

Known limits (accepted): a run is read from the drawn spans alone, so the same infinite line drawn
twice from DISJOINT defining points (two segments that neither overlap nor touch) counts as two
runs, as it does for ``object_count``; and there is no minimum span length, so a tiny stray
segment is a run of its own (it only matters to ``exact``).

Binding: all the selectors of ONE check bind jointly to distinct runs (identical selectors
are interchangeable). No candidate fails the check with ``resolution`` ``unresolved``; more
than one consistent reading fails it with ``ambiguous`` (never a guessed pass), mirroring the
point-name convention and the gate entries ``structural:<name>:unresolved``/``:ambiguous``.
"""
from __future__ import annotations

import contextvars
import functools
import json
import math
import re
from dataclasses import dataclass
from typing import Any

from evals.check_types import register_structural_type
from evals.property_names import NameResolutionError, NameResolver
from evals.structural_drawing import (
    ANGLE_TOLERANCE_DEG,
    LINE_NAME_REACH_FRACTION,
    RUN_DIRECTION_TOLERANCE_DEG,
    DrawingView,
    _bare,
    _dist_to_span,
    _distance_to_line,
    _group_spans,
    _span_is_drawn,
    _Straight,
    read_drawing,
)
from geometry_diagrams.ir.point_labels import labeled_point_ids

Point = tuple[float, float]
DIRECTION_TOLERANCE_DEG = ANGLE_TOLERANCE_DEG  # a `direction` selector and `line_direction`'s default tilt
DEFAULT_MAX_TILT_DEG = DIRECTION_TOLERANCE_DEG
FREE_TEXT_MARGIN = 2.0  # a free text names the nearest line when it is this much nearer than the next
SELECTOR_KEYS = frozenset({"name", "through", "not_through", "direction"})
DIRECTIONS = ("horizontal", "vertical")


class SelectorError(ValueError):
    """A line selector that does not identify exactly one drawn line (``kind``: ``unresolved``
    or ``ambiguous``)."""

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind


# ---------------------------------------------------------------------------
# Geometry
# ---------------------------------------------------------------------------

def _unit(a: Point, b: Point) -> Point | None:
    dx, dy = b[0] - a[0], b[1] - a[1]
    n = math.hypot(dx, dy)
    return None if n == 0 else (dx / n, dy / n)


def _cross(u: Point, v: Point) -> float:
    return u[0] * v[1] - u[1] * v[0]


def _dot(u: Point, v: Point) -> float:
    return u[0] * v[0] + u[1] * v[1]


def _dir_angle(u: Point, v: Point) -> float:
    """The undirected angle between two directions, 0 to 90 degrees."""
    return math.degrees(math.acos(max(-1.0, min(1.0, abs(_dot(u, v))))))


def _meet(p: Point, u: Point, q: Point, v: Point) -> Point | None:
    den = _cross(u, v)
    if abs(den) < 1e-12:
        return None
    t = _cross((q[0] - p[0], q[1] - p[1]), v) / den
    return (p[0] + t * u[0], p[1] + t * u[1])


@dataclass(eq=False)
class Run:
    """One distinct drawn line: the spans that make it up."""
    spans: list[_Straight]
    index: int = 0

    @property
    def longest(self) -> _Straight:
        return max(self.spans, key=lambda s: math.dist(s.a, s.b))

    @property
    def direction(self) -> Point:
        s = self.longest
        return _unit(s.a, s.b) or (1.0, 0.0)

    @property
    def anchor(self) -> Point:
        return self.longest.a

    def dist_drawn(self, p: Point) -> float:
        return min(_dist_to_span(p, s) for s in self.spans)

    def dist_line(self, p: Point) -> float:
        s = self.longest
        return _distance_to_line(p, s.a, s.b)

    def through(self, p: Point, tol: float) -> bool:
        return self.dist_drawn(p) <= tol

    def on_line(self, p: Point, tol: float) -> bool:
        return self.dist_line(p) <= tol

    def describe(self) -> str:
        s = self.longest
        return f"({s.a[0]:.2f},{s.a[1]:.2f})-({s.b[0]:.2f},{s.b[1]:.2f})"


def drawn_runs(view: DrawingView) -> list[Run]:
    """The distinct drawn lines of a view (cached on the view)."""
    cached = getattr(view, "_drawn_runs", None)
    if cached is not None:
        return cached
    groups = [[s for s in g if math.dist(s.a, s.b) > 0] for g in _group_spans(view)]
    groups = [g for g in groups if g]
    runs = [Run(g, k) for k, g in enumerate(groups)]
    view._drawn_runs = runs  # type: ignore[attr-defined]
    return runs


def crossing(view: DrawingView, a: Run, b: Run) -> Point | None:
    """Where runs ``a`` and ``b`` cross on their drawn parts, else None."""
    if _dir_angle(a.direction, b.direction) <= ANGLE_TOLERANCE_DEG:
        return None
    x = _meet(a.anchor, a.direction, b.anchor, b.direction)
    if x is None or not (a.through(x, view.tolerance) and b.through(x, view.tolerance)):
        return None
    for r in (a, b):
        d, s = r.direction, 2 * view.tolerance
        if not (r.through((x[0] + s * d[0], x[1] + s * d[1]), view.tolerance)
                and r.through((x[0] - s * d[0], x[1] - s * d[1]), view.tolerance)):
            return None
    return x


# ---------------------------------------------------------------------------
# Selectors
# ---------------------------------------------------------------------------

def _sel_dict(sel: Any) -> dict:
    if isinstance(sel, str):
        return {"name": sel}
    if isinstance(sel, dict):
        return sel
    raise SelectorError("unresolved", f"bad line selector {sel!r}")


def _through_names(d: dict) -> list[str]:
    t = d.get("through")
    return [] if t is None else (list(t) if isinstance(t, list) else [t])


_SHOWN: contextvars.ContextVar[dict] = contextvars.ContextVar("line_selector_names", default={})


def _sel_text(sel: Any) -> str:
    """The selector in words, with the scenario's own point names (not the resolved ids)."""
    d = _sel_dict(sel)
    shown = _SHOWN.get()
    show = lambda n: shown.get(n, n)  # noqa: E731
    bits = []
    if "name" in d:
        bits.append(f"named {d['name']!r}")
    if "through" in d:
        bits.append("through " + ", ".join(show(n) for n in _through_names(d)))
    if "not_through" in d:
        bits.append(f"not through {show(d['not_through'])}")
    if "direction" in d:
        bits.append(d["direction"])
    return "the line " + " ".join(bits)


_LINE_PREFIX = re.compile(r"^line\s+(\S+)$", re.IGNORECASE)


def _line_key(text: str) -> str:
    """A written line name as compared: no math delimiters or spaces, ``\\ell`` and the script
    letter as ``l``, and a plain ``line m`` as ``m``."""
    text = str(text).replace("$", " ").strip()
    m = _LINE_PREFIX.match(text)
    if m:
        text = m.group(1)
    return _bare(text.replace("\\ell", "l").replace("\u2113", "l"))


def _name_runs(view: DrawingView, runs: list[Run], name: str) -> tuple[list[Run], str]:
    """Every run the line name can be read on: a ``label_segment`` of that text on a linear
    object that is drawn (itself, or an undrawn helper segment lying on drawn lines) along the
    run; failing that a point label of that text on a point of the run; failing that a free text
    within ``LINE_NAME_REACH_FRACTION`` of the run's drawn part (when one run is at least
    ``FREE_TEXT_MARGIN`` times nearer than the next, only that one)."""
    tol, want = view.tolerance, _line_key(name)
    hits: list[Run] = []
    for text, seg in view.segment_labels:
        found = view.linear.get(seg)
        if found is None or _line_key(text) != want:
            continue
        p1, p2, kind = found
        if not (seg in view.drawn or (kind == "segment" and _span_is_drawn(view, p1, p2))):
            continue
        hits += [r for r in runs if r.on_line(p1, tol) and r.on_line(p2, tol) and r not in hits]
    if hits:
        return hits, "segment label"
    for text, ids in labeled_point_ids(view.diagram, untexted_show_id=True).items():
        if _line_key(text) != want:
            continue
        for pid in ids:
            p = view.points.get(pid)
            if p is not None:
                hits += [r for r in runs if r.through(p, tol) and r not in hits]
    if hits:
        return hits, "point label"
    reach = LINE_NAME_REACH_FRACTION * view.scale
    for text, at in view.free_texts:
        if _line_key(text) != want:
            continue
        near = sorted(((r.dist_drawn(at), r.index, r) for r in runs if r.dist_drawn(at) <= reach))
        if len(near) > 1 and near[0][0] * FREE_TEXT_MARGIN <= near[1][0]:
            near = near[:1]
        hits += [r for _, _, r in near if r not in hits]
    return hits, ("free text" if hits else "not written")


def _point(view: DrawingView, name: str) -> Point:
    p = view.point(name)
    if p is None:
        raise SelectorError("unresolved", f"no point named {name!r}")
    return p


def candidates(view: DrawingView, sel: Any) -> tuple[list[Run], str]:
    """The runs a selector may bind to, and how it was read (for the message)."""
    runs, tol = drawn_runs(view), view.tolerance
    d = _sel_dict(sel)
    cands, how = list(runs), []
    names = _through_names(d)
    for n in names:
        p = _point(view, n)
        cands = [r for r in cands if r.through(p, tol)]
    if names:
        how.append("through " + ",".join(names))
    if "not_through" in d:
        p = _point(view, d["not_through"])
        cands = [r for r in cands if not r.on_line(p, tol)]
    if "name" in d:
        named, route = _name_runs(view, runs, d["name"])
        cands = [r for r in cands if r in named]
        how.append(f"{d['name']}: {route}")
    if "direction" in d:
        axis = (1.0, 0.0) if d["direction"] == "horizontal" else (0.0, 1.0)
        cands = [r for r in cands if _dir_angle(r.direction, axis) <= DIRECTION_TOLERANCE_DEG]
        how.append(d["direction"])
    return cands, "; ".join(how)


def bind(view: DrawingView, sels: list[Any]) -> list[Run]:
    """Bind each selector to one run, jointly: distinct selectors take distinct runs and
    identical ones are interchangeable. Raises ``SelectorError``."""
    cl = []
    for s in sels:
        c, how = candidates(view, s)
        if not c:
            raise SelectorError("unresolved", f"{_sel_text(s)} is not drawn ({how})")
        cl.append(c)
    order = sorted(range(len(sels)), key=lambda i: len(cl[i]))

    def canon(sol: dict[int, Run]) -> frozenset:
        return frozenset((json.dumps(_sel_dict(sels[i]), sort_keys=True), id(r)) for i, r in sol.items())

    found: dict = {}

    def solve(k: int, used: set[int], acc: dict[int, Run]) -> None:
        if len(found) > 1:
            return
        if k == len(order):
            found.setdefault(canon(acc), acc)
            return
        i = order[k]
        for r in cl[i]:
            if id(r) not in used:
                solve(k + 1, used | {id(r)}, {**acc, i: r})

    solve(0, set(), {})
    sols = list(found.values())
    if not sols:
        raise SelectorError("unresolved", "the line selectors cannot be read on distinct drawn lines")
    if len(sols) > 1:
        amb = next(i for i in range(len(sels)) if sols[0][i] is not sols[1][i])
        raise SelectorError("ambiguous", f"{_sel_text(sels[amb])} could be any of {len(cl[amb])} drawn lines")
    return [sols[0][i] for i in range(len(sels))]


# ---------------------------------------------------------------------------
# Evaluators
# ---------------------------------------------------------------------------

def _fail(message: str, kind: str | None = None) -> dict:
    out: dict = {"passed": False, "message": message}
    if kind:
        out["resolution"] = kind
    return out


def _ok(message: str = "") -> dict:
    return {"passed": True, "message": message}


def _evaluator(fn):
    """``fn(args, view)`` as an ``(args, diagram_ir, tikz_code)`` evaluator: no authored IR is a
    skip, a selector that is unresolved or ambiguous a failure with ``resolution`` set, any other
    compile or lowering error a failed check."""
    @functools.wraps(fn)
    def wrapper(args: dict, diagram_ir: dict | None, tikz_code: str | None) -> dict:
        if diagram_ir is None:
            return {"passed": None, "skipped": True, "message": "needs the authored IR"}
        token = _SHOWN.set(args.get("_shown") or {})
        try:
            return fn(args, read_drawing(diagram_ir))
        except SelectorError as exc:
            return _fail(str(exc), exc.kind)
        except Exception as exc:
            return _fail(f"Error: {exc}")
        finally:
            _SHOWN.reset(token)
    return wrapper


def _eval_drawn_lines(args: dict, view: DrawingView) -> dict:
    runs = bind(view, args["lines"])
    msg = "; ".join(f"{_sel_text(s)} = {r.describe()}" for s, r in zip(args["lines"], runs))
    total = len(drawn_runs(view))
    if args.get("exact") and total != len(runs):
        return _fail(f"{total} straight lines are drawn, expected exactly {len(runs)}; " + msg)
    return _ok(msg)


def _eval_lines_parallel(args: dict, view: DrawingView) -> dict:
    runs = bind(view, args["lines"])
    for i in range(len(runs)):
        for j in range(i + 1, len(runs)):
            a = _dir_angle(runs[i].direction, runs[j].direction)
            if a > ANGLE_TOLERANCE_DEG:
                return _fail(f"{_sel_text(args['lines'][i])} and {_sel_text(args['lines'][j])} meet at {a:.1f} deg")
    return _ok("parallel")


def _eval_lines_perpendicular(args: dict, view: DrawingView) -> dict:
    a, b = bind(view, args["lines"])
    ang = _dir_angle(a.direction, b.direction)
    if abs(ang - 90) > ANGLE_TOLERANCE_DEG:
        return _fail(f"the lines meet at {ang:.1f} deg, not 90")
    return _ok("perpendicular")


def _eval_lines_crossed_by(args: dict, view: DrawingView) -> dict:
    sels = [args["line"]] + list(args["crosses"])
    t, *ls = bind(view, sels)
    along = []
    for s, other in zip(args["crosses"], ls):
        x = crossing(view, t, other)
        if x is None:
            why = ("is parallel to it" if _dir_angle(t.direction, other.direction) <= ANGLE_TOLERANCE_DEG
                   else "does not cut it on the drawn parts")
            return _fail(f"{_sel_text(args['line'])} does not cross {_sel_text(s)}: it {why}")
        along.append(_dot(t.direction, (x[0] - t.anchor[0], x[1] - t.anchor[1])))
    if args.get("in_order") and len(along) > 1:
        inc = all(along[i] < along[i + 1] for i in range(len(along) - 1))
        dec = all(along[i] > along[i + 1] for i in range(len(along) - 1))
        if not (inc or dec):
            return _fail("the lines are not met in the listed order along the transversal")
    return _ok(f"crosses {len(ls)} line(s)")


def _eval_line_direction(args: dict, view: DrawingView) -> dict:
    (r,) = bind(view, [args["line"]])
    axis = (1.0, 0.0) if args["direction"] == "horizontal" else (0.0, 1.0)
    tilt = _dir_angle(r.direction, axis)
    if tilt > args.get("max_tilt_deg", DEFAULT_MAX_TILT_DEG):
        return _fail(f"{_sel_text(args['line'])} is {tilt:.1f} deg off {args['direction']}")
    return _ok(args["direction"])


MARK_KINDS = ("parallel", "tick", "any")


def _marks_on(view: DrawingView, run: Run) -> list[tuple[tuple[str, Any], Point]]:
    """The drawn segment marks lying along ``run`` (both ends and the middle on its drawn part):
    ``((family, key), midpoint)`` each."""
    tol, out = view.tolerance, []
    for m in view.segment_marks:
        mid = ((m.a[0] + m.b[0]) / 2, (m.a[1] + m.b[1]) / 2)
        if run.through(m.a, tol) and run.through(m.b, tol) and run.through(mid, tol):
            out.append(((m.family, m.key), mid))
    return out


def _hiding_run(view: DrawingView, run: Run, mid: Point, runs: list[Run]) -> Run | None:
    """Another drawn run that crosses ``run`` at ``mid``: a chevron there is covered by it."""
    for o in runs:
        if (o is not run and o.through(mid, view.tolerance)
                and _dir_angle(o.direction, run.direction) > ANGLE_TOLERANCE_DEG):
            return o
    return None


def _eval_lines_marked(args: dict, view: DrawingView) -> dict:
    sels = args["lines"]
    runs = bind(view, sels)
    mark, count = args["mark"], args.get("count")
    families = ("parallel", "tick") if mark == "any" else (mark,)
    noun = "mark" if mark == "any" else f"{mark} mark"
    found = [[x for x in _marks_on(view, r) if x[0][0] in families] for r in runs]
    for s, f in zip(sels, found):
        if not f:
            return _fail(f"{_sel_text(s)} carries no {noun}")
    common = set.intersection(*({k for k, _ in f} for f in found))
    if not common:
        return _fail(f"the lines do not carry a common {noun} (they carry "
                     f"{[sorted({str(k[1]) for k, _ in f}) for f in found]})")
    if count is not None:
        def drawn_count(k: tuple[str, Any]) -> Any:
            return view.parallel_chevrons.get(k[1], 1) if k[0] == "parallel" else k[1]
        carried = sorted({drawn_count(k) for k in common}, key=str)
        common = {k for k in common if drawn_count(k) == count}
        unit = "chevron" if mark == "parallel" else "tick"
        if not common:
            return _fail(f"the lines carry {carried} {unit}(s) in common, expected {count}")
    hidden: list[str] = []
    for k in sorted(common, key=str):
        if k[0] != "parallel":
            continue
        for r, f in zip(runs, found):
            cover = next((c for kk, mid in f if kk == k
                          for c in [_hiding_run(view, r, mid, drawn_runs(view))] if c), None)
            if cover is not None:
                hidden.append(f"the chevron on {r.describe()} is hidden by line {cover.describe()}")
                common.discard(k)
                break
    if not common:
        return _fail("; ".join(hidden))
    if args.get("only"):
        for o in drawn_runs(view):
            if o not in runs and common & {k for k, _ in _marks_on(view, o)}:
                return _fail(f"another drawn line {o.describe()} carries the same {noun}")
    return _ok(f"common {noun} " + ", ".join(sorted(str(k[1]) for k in common)))


def _eval_right_angle_marked(args: dict, view: DrawingView) -> dict:
    a, b = bind(view, args["lines"])
    x = crossing(view, a, b)
    if x is None:
        return _fail(f"{_sel_text(args['lines'][0])} and {_sel_text(args['lines'][1])} do not cross on the drawn parts")
    tol = view.tolerance

    def along(u: Point, run: Run) -> bool:
        return _dir_angle(u, run.direction) <= ANGLE_TOLERANCE_DEG

    found = False
    for m in view.right_marks:
        if math.dist(m.vertex, x) > tol:
            continue
        ua, ub = _unit(m.vertex, m.arms[0]), _unit(m.vertex, m.arms[1])
        if ua is not None and ub is not None and (
                (along(ua, a) and along(ub, b)) or (along(ua, b) and along(ub, a))):
            found = True
            break
    if args.get("absent"):
        return _fail("a right-angle mark sits at the crossing but must not") if found else _ok("no right-angle mark")
    return _ok("right-angle mark") if found else _fail("no right-angle mark at the crossing with its arms along the two lines")


# ---------------------------------------------------------------------------
# Name resolution (point names inside selectors only; line names stay as written)
# ---------------------------------------------------------------------------

def resolve_line_args(
    args: dict, diagram_ir: dict, variable_ids: dict | None = None,
) -> tuple[dict, dict]:
    """``args`` with the point names in every selector's ``through``/``not_through`` resolved to
    figure ids (a line name or direction is kept), and the names that needed resolving. Raises
    ``NameResolutionError`` for an unresolved or ambiguous name, or two names of one selector
    that are the same point."""
    view = read_drawing(diagram_ir)
    resolver = NameResolver(view.points, view.diagram, variable_ids)
    resolved: dict[str, str] = {}
    shown: dict[str, str] = {}

    def one(sel: Any) -> Any:
        if not isinstance(sel, dict):
            return sel
        out = dict(sel)
        names = _through_names(sel) + ([sel["not_through"]] if "not_through" in sel else [])
        if not names:
            return out
        resolver.resolved = {}
        ids = resolver.resolve_args(names)
        resolved.update(resolver.resolved)
        shown.update({i: n for i, n in zip(ids, names)})
        k = len(_through_names(sel))
        if "through" in sel:
            out["through"] = ids[:k] if isinstance(sel["through"], list) else ids[0]
        if "not_through" in sel:
            out["not_through"] = ids[k]
        return out

    out = dict(args)
    if "lines" in out:
        out["lines"] = [one(s) for s in out["lines"]]
    for key in ("line", "transversal"):
        if key in out:
            out[key] = one(out[key])
    if "crosses" in out:
        out["crosses"] = [one(s) for s in out["crosses"]]
    out["_shown"] = shown
    return out, resolved


# ---------------------------------------------------------------------------
# Validators (run when a scenario file loads)
# ---------------------------------------------------------------------------

def _is_name(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _validate_selector(sel: Any, where: str) -> None:
    if isinstance(sel, str):
        if not sel.strip():
            raise ValueError(f"{where}: a line selector name must be a non-empty string")
        return
    if not isinstance(sel, dict) or not sel:
        raise ValueError(f"{where}: a line selector is a name or a non-empty mapping, got {sel!r}")
    unknown = sorted(set(sel) - SELECTOR_KEYS)
    if unknown:
        raise ValueError(f"{where}: unknown line selector key(s) {unknown}; allowed: {sorted(SELECTOR_KEYS)}")
    if "name" in sel and not _is_name(sel["name"]):
        raise ValueError(f"{where}: selector 'name' must be a non-empty string")
    names: list = []
    if "through" in sel:
        t = sel["through"]
        names = t if isinstance(t, list) else [t]
        if not 1 <= len(names) <= 2 or not all(_is_name(n) for n in names) or len(set(names)) != len(names):
            raise ValueError(f"{where}: selector 'through' is one point name or a list of 1-2 different names")
    if "not_through" in sel:
        if not _is_name(sel["not_through"]):
            raise ValueError(f"{where}: selector 'not_through' must be a point name")
        if sel["not_through"] in names:
            raise ValueError(f"{where}: selector 'not_through' repeats a 'through' point")
    if "direction" in sel and sel["direction"] not in DIRECTIONS:
        raise ValueError(f"{where}: selector 'direction' must be one of {list(DIRECTIONS)}")


def _selector_list(args: dict, key: str, where: str, kind: str, least: int,
                   exactly: int | None = None) -> list:
    value = args.get(key)
    if not isinstance(value, list) or len(value) < least:
        raise ValueError(f"{where}: {kind} '{key}' must be a list of at least {least} line selector(s)")
    if exactly is not None and len(value) != exactly:
        raise ValueError(f"{where}: {kind} '{key}' must hold exactly {exactly} line selectors")
    for sel in value:
        _validate_selector(sel, where)
    return value


def _reject_identical_named(sels: list, where: str, kind: str) -> None:
    """Two identical selectors that carry a name or point can only read one and the same
    line, so the check could never be what its author means."""
    seen: set[str] = set()
    for sel in sels:
        d = _sel_dict(sel)
        if set(d) == {"direction"}:
            continue
        key = json.dumps(d, sort_keys=True)
        if key in seen:
            raise ValueError(f"{where}: {kind} lists the line selector {sel!r} twice")
        seen.add(key)


def _flag(args: dict, key: str, where: str, kind: str) -> None:
    if key in args and not isinstance(args[key], bool):
        raise ValueError(f"{where}: {kind} '{key}' must be true or false")


def _validate_drawn_lines(args: dict, where: str) -> None:
    unknown = sorted(set(args) - {"lines", "exact"})
    if unknown:
        raise ValueError(f"{where}: unknown drawn_lines arg(s) {unknown}")
    _reject_identical_named(_selector_list(args, "lines", where, "drawn_lines", 1), where, "drawn_lines")
    _flag(args, "exact", where, "drawn_lines")


def _validate_lines_parallel(args: dict, where: str) -> None:
    unknown = sorted(set(args) - {"lines"})
    if unknown:
        raise ValueError(f"{where}: unknown lines_parallel arg(s) {unknown}")
    _reject_identical_named(_selector_list(args, "lines", where, "lines_parallel", 2), where, "lines_parallel")


def _validate_lines_perpendicular(args: dict, where: str) -> None:
    unknown = sorted(set(args) - {"lines"})
    if unknown:
        raise ValueError(f"{where}: unknown lines_perpendicular arg(s) {unknown}")
    sels = _selector_list(args, "lines", where, "lines_perpendicular", 2, exactly=2)
    if json.dumps(_sel_dict(sels[0]), sort_keys=True) == json.dumps(_sel_dict(sels[1]), sort_keys=True):
        raise ValueError(f"{where}: lines_perpendicular lists the same line selector twice")


def _validate_lines_crossed_by(args: dict, where: str) -> None:
    unknown = sorted(set(args) - {"line", "crosses", "in_order"})
    if unknown:
        raise ValueError(f"{where}: unknown lines_crossed_by arg(s) {unknown}")
    if "line" not in args:
        raise ValueError(f"{where}: lines_crossed_by needs 'line' (the transversal selector)")
    _validate_selector(args["line"], where)
    crosses = _selector_list(args, "crosses", where, "lines_crossed_by", 1)
    t = json.dumps(_sel_dict(args["line"]), sort_keys=True)
    if any(json.dumps(_sel_dict(c), sort_keys=True) == t for c in crosses):
        raise ValueError(f"{where}: lines_crossed_by lists the transversal among the lines it crosses")
    _reject_identical_named(crosses, where, "lines_crossed_by")
    _flag(args, "in_order", where, "lines_crossed_by")


def _validate_line_direction(args: dict, where: str) -> None:
    unknown = sorted(set(args) - {"line", "direction", "max_tilt_deg"})
    if unknown:
        raise ValueError(f"{where}: unknown line_direction arg(s) {unknown}")
    if "line" not in args:
        raise ValueError(f"{where}: line_direction needs 'line'")
    _validate_selector(args["line"], where)
    if args.get("direction") not in DIRECTIONS:
        raise ValueError(f"{where}: line_direction 'direction' must be one of {list(DIRECTIONS)}")
    tilt = args.get("max_tilt_deg")
    if "max_tilt_deg" in args and (isinstance(tilt, bool) or not isinstance(tilt, (int, float))
                                   or not 0 < tilt <= 45):
        raise ValueError(f"{where}: line_direction 'max_tilt_deg' must be a number in (0, 45]")


def _plain_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _validate_lines_marked(args: dict, where: str) -> None:
    unknown = sorted(set(args) - {"lines", "mark", "count", "only"})
    if unknown:
        raise ValueError(f"{where}: unknown lines_marked arg(s) {unknown}")
    _reject_identical_named(_selector_list(args, "lines", where, "lines_marked", 1), where, "lines_marked")
    if args.get("mark") not in MARK_KINDS:
        raise ValueError(f"{where}: lines_marked 'mark' must be one of {list(MARK_KINDS)}")
    if "count" in args:
        if not _plain_int(args["count"]) or args["count"] < 1:
            raise ValueError(f"{where}: lines_marked 'count' is a chevron or tick count (an integer >= 1)")
        if args["mark"] == "any":
            raise ValueError(f"{where}: lines_marked 'count' needs mark 'parallel' or 'tick', not 'any'")
    _flag(args, "only", where, "lines_marked")


def _validate_right_angle_marked(args: dict, where: str) -> None:
    unknown = sorted(set(args) - {"lines", "absent"})
    if unknown:
        raise ValueError(f"{where}: unknown right_angle_marked arg(s) {unknown}")
    sels = _selector_list(args, "lines", where, "right_angle_marked", 2, exactly=2)
    if json.dumps(_sel_dict(sels[0]), sort_keys=True) == json.dumps(_sel_dict(sels[1]), sort_keys=True):
        raise ValueError(f"{where}: right_angle_marked lists the same line selector twice")
    _flag(args, "absent", where, "right_angle_marked")


for _name, _eval, _validate in (
    ("drawn_lines", _eval_drawn_lines, _validate_drawn_lines),
    ("lines_parallel", _eval_lines_parallel, _validate_lines_parallel),
    ("lines_perpendicular", _eval_lines_perpendicular, _validate_lines_perpendicular),
    ("lines_crossed_by", _eval_lines_crossed_by, _validate_lines_crossed_by),
    ("line_direction", _eval_line_direction, _validate_line_direction),
    ("lines_marked", _eval_lines_marked, _validate_lines_marked),
    ("right_angle_marked", _eval_right_angle_marked, _validate_right_angle_marked),
):
    register_structural_type(
        _name, _evaluator(_eval), validate_args=_validate, resolve_names=resolve_line_args,
    )


# The angle-label checks build on everything above, so they are imported last.
import evals.structural_angles  # noqa: E402,F401
