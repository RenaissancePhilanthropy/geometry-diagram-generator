"""Angle labels read by POSITION: ``angle_label_in_wedge`` tests the direction
of a label inside a named minor angle, even at a segment endpoint.
The crossing-based checks below are ``angle_label_position``, ``angle_labels_related``,
``angle_labels_marked`` and ``angle_label_measure``.

They build on the drawn-line vocabulary of ``structural_lines`` (runs, crossings, selectors)
and read where each angle label sits relative to the drawn lines, not which points the figure
names, so they catch a number put in the wrong wedge (on an exterior angle, on the wrong side of
the transversal, an arc on the other pair of alternate interior angles).

Vocabulary
----------
angle label: a ``label_angle`` op (read at its vertex plus the bisector of the interior wedge, or
    of the reflex one when ``which`` says so) or a ``label_free_text`` (read at its anchor). A
    label is found by its normalised text (``$``, spaces, parentheses, degree signs, ``\\angle`` /
    the angle sign, LaTeX spacing and braces dropped, case folded), so ``(4x + 15)°`` and
    ``$4x+15$`` are one text and no value is needed.
vertex: a ``label_angle``'s own vertex (it must be a crossing of two drawn runs); a free text's
    nearest crossing within ``LABEL_REACH_FRACTION`` of the figure's extent.
sector: the wedge between consecutive run directions at a vertex (general for k runs).
unjudged: a free text anchored on a run through its vertex has no readable wedge; the check is
    skipped (``passed`` None), never failed. A ``label_angle`` whose arm is degenerate, or whose
    label point lies on a line, is a failure (a degenerate authored angle). "On a line" is
    ANGULAR for a ``label_angle`` (and for an arc's probe): its direction from the vertex is within
    ``ANGLE_TOLERANCE_DEG`` of a run, whatever the scale of the figure; a free text is also
    unjudged when it is within the figure's distance tolerance of a run.
    Only ``label_angle`` and ``label_free_text`` with an ``at`` are read (not ``centroid_of``).

Known limit: nothing here says WHICH crossing is the upper one, so a scenario that numbers the
angles "at the upper intersection (M)" is not pinned to M being above N (that needs a layout
check, which these position checks deliberately are not).
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from typing import Any

from evals.check_types import register_structural_type
from evals.structural_drawing import (
    ANGLE_TOLERANCE_DEG, DrawingView, _arc_count, _non_empty_names, _unknown,
)
from evals.structural_lines import (
    Run,
    _cross,
    _dir_angle,
    _dot,
    _evaluator,
    _fail,
    _ok,
    _plain_int,
    _sel_text,
    _sel_dict,
    _selector_list,
    _unit,
    _validate_selector,
    bind,
    crossing,
    drawn_runs,
    resolve_line_args,
)

Point = tuple[float, float]
LABEL_REACH_FRACTION = 0.25  # a free text is an angle label of a crossing within this of the extent
MEASURE_TOLERANCE_DEG = 5.0  # an angle label's wedge may be this far (degrees) from its stated value
SIDES = ("above", "below", "left", "right")
VERTICAL_SIDES, HORIZONTAL_SIDES = ("above", "below"), ("left", "right")
RELATIONS = ("corresponding", "alternate_interior", "alternate_exterior",
             "same_side_interior", "same_side_exterior", "vertical", "linear_pair")


# ---------------------------------------------------------------------------
# Label text
# ---------------------------------------------------------------------------

_STRIP = re.compile(
    r"m\\angle|m\u2220|\\angle|\u2220|angle|\^\{\\circ\}|\^\\circ|\\circ|\\degree|\\textdegree"
    r"|\u00b0|\\[,;:! ()]|~|[\$\s\(\)\{\}]"
)


def norm_label(text: str) -> str:
    """A written angle label as compared: no math delimiters (``$``, ``\\(``), spaces,
    parentheses, degree signs, ``\\angle``/``m\\angle``/the angle sign or LaTeX spacing; lower
    case; a unicode minus is ``-``."""
    return _STRIP.sub("", str(text).replace("\u2212", "-")).lower()


# ---------------------------------------------------------------------------
# What the figure draws
# ---------------------------------------------------------------------------

@dataclass
class Label:
    text: str
    pos: Point
    vertex: Point | None  # a label_angle's vertex; None for a free text
    source: str  # "label_angle" | "free_text"
    degenerate: bool = False


@dataclass
class ArcMark:
    vertex: Point
    arms: tuple[Point, Point]
    count: int
    which: str


@dataclass
class Angles:
    view: DrawingView
    runs: list[Run]
    labels: list[Label] = field(default_factory=list)
    marks: list[ArcMark] = field(default_factory=list)


def _read_labels(view: DrawingView) -> list[Label]:
    out: list[Label] = []
    for lab in view.angle_labels:
        o = lab.vertex
        ua, ub = _unit(o, lab.arms[0]), _unit(o, lab.arms[1])
        bis = None if ua is None or ub is None else (ua[0] + ub[0], ua[1] + ub[1])
        if bis is None or math.hypot(*bis) < 1e-9:
            out.append(Label(lab.text, o, o, "label_angle", True))
            continue
        sign = 1.0 if lab.which == "interior" else -1.0
        out.append(Label(lab.text, (o[0] + sign * bis[0], o[1] + sign * bis[1]), o, "label_angle"))
    out += [Label(text, at, None, "free_text") for text, at in view.free_texts]
    return out


def _read_marks(view: DrawingView) -> list[ArcMark]:
    """``view.angle_marks`` (``read_drawing`` loads the stored IR through ``stored_ir``, which
    restores the arm points a ``mark_angle_pair`` resolved to)."""
    return [ArcMark(m.vertex, m.arms, m.count, m.which) for m in view.angle_marks]


def angles(view: DrawingView) -> Angles:
    """The labels and angle marks of a view (cached on the view)."""
    cached = getattr(view, "_angles", None)
    if cached is not None:
        return cached
    runs = drawn_runs(view)
    fig = Angles(view, runs, _read_labels(view), _read_marks(view))
    view._angles = fig  # type: ignore[attr-defined]
    return fig


# ---------------------------------------------------------------------------
# Geometry
# ---------------------------------------------------------------------------

def _crossings(fig: Angles) -> list[Point]:
    out = []
    for i in range(len(fig.runs)):
        for j in range(i + 1, len(fig.runs)):
            x = crossing(fig.view, fig.runs[i], fig.runs[j])
            if x is not None:
                out.append(x)
    return out


def _runs_through(fig: Angles, v: Point) -> list[Run]:
    return [r for r in fig.runs if r.through(v, fig.view.tolerance)]


def _sector(fig: Angles, v: Point, pos: Point, probe: bool = False) -> tuple[int, float, float] | None:
    """The angular sector about ``v`` (between consecutive directions of the runs through it)
    that ``pos`` is in, as ``(index, lo, hi)`` with ``lo < hi`` the bounding directions in radians;
    None when ``pos`` is on one of those runs or at ``v``. The test is ANGULAR (the direction from
    ``v`` within ``ANGLE_TOLERANCE_DEG`` of a run), so it does not depend on the figure's scale;
    only a ``pos`` that is a real anchor (a free text, ``probe`` False) is also on a run when it
    is within the figure's distance tolerance of it, and near ``v`` when within that tolerance."""
    runs = _runs_through(fig, v)
    if len(runs) < 2:
        return None
    d = (pos[0] - v[0], pos[1] - v[1])
    n = math.hypot(*d)
    if n <= (1e-9 if probe else fig.view.tolerance):
        return None
    u = (d[0] / n, d[1] / n)
    for r in runs:
        if _dir_angle(u, r.direction) <= ANGLE_TOLERANCE_DEG:
            return None
        if not probe and abs(_cross(r.direction, d)) <= fig.view.tolerance:
            return None
    dirs = sorted(math.atan2(s * r.direction[1], s * r.direction[0]) % (2 * math.pi)
                  for r in runs for s in (1, -1))
    theta = math.atan2(d[1], d[0]) % (2 * math.pi)
    k = sum(1 for a in dirs if a <= theta)
    if k == 0:
        return 0, dirs[-1] - 2 * math.pi, dirs[0]
    if k == len(dirs):
        return 0, dirs[-1], dirs[0] + 2 * math.pi
    return k, dirs[k - 1], dirs[k]


def sector_of(fig: Angles, v: Point, pos: Point, probe: bool = False) -> int | None:
    """The index of the sector ``_sector`` finds, or None."""
    found = _sector(fig, v, pos, probe)
    return None if found is None else found[0]


def _lab_sector(fig: Angles, v: Point, lab: Label) -> tuple[int, float, float] | None:
    return _sector(fig, v, lab.pos, probe=lab.source == "label_angle")


def side_sign(direction: Point, v: Point, pos: Point) -> int:
    return 1 if _cross(direction, (pos[0] - v[0], pos[1] - v[1])) > 0 else -1


def screen_side(run: Run, v: Point, pos: Point, which: str) -> tuple[bool | None, str]:
    """Whether ``pos`` is ``which`` (above/below/left/right on screen) of the run through ``v``;
    None and a reason when the word has no meaning for that run (above/below of a vertical line,
    left/right of a horizontal one)."""
    d = run.direction
    limit = math.sin(math.radians(ANGLE_TOLERANCE_DEG))
    if which in VERTICAL_SIDES:
        if abs(d[0]) <= limit:
            return None, "the line is vertical, so above/below is undefined"
        oriented = d if d[0] > 0 else (-d[0], -d[1])  # towards screen right: positive cross = above
        return (side_sign(oriented, v, pos) > 0) == (which == "above"), ""
    if abs(d[1]) <= limit:
        return None, "the line is horizontal, so left/right is undefined"
    oriented = d if d[1] > 0 else (-d[0], -d[1])  # towards screen up: positive cross = left
    return (side_sign(oriented, v, pos) > 0) == (which == "left"), ""


# ---------------------------------------------------------------------------
# Finding a label and its vertex
# ---------------------------------------------------------------------------

def _find_label(fig: Angles, text: str) -> tuple[Label | None, dict | None]:
    want = norm_label(text)
    hits = [lab for lab in fig.labels if norm_label(lab.text) == want]
    if not hits:
        return None, _fail(f"no angle label reading {text!r} is drawn", "missing")
    if len(hits) > 1:
        return None, _fail(f"{len(hits)} labels read {text!r}", "ambiguous")
    return hits[0], None


def _label_vertex(fig: Angles, lab: Label, want: Point | None = None) -> tuple[Point | None, str]:
    """The crossing a label belongs to (see the module docstring); with ``want``, it must be that one."""
    tol = fig.view.tolerance
    if lab.degenerate:
        return None, f"the angle label {lab.text!r} is a degenerate angle (a zero-length or straight arm)"
    xs = _crossings(fig)
    if not xs:
        return None, "no two drawn lines cross"
    if lab.vertex is not None:
        v = lab.vertex
        if not any(math.dist(v, x) <= tol for x in xs):
            return None, f"the vertex of the angle label {lab.text!r} is not where two drawn lines cross"
    else:
        v = min(xs, key=lambda x: math.dist(x, lab.pos))
        if math.dist(v, lab.pos) > LABEL_REACH_FRACTION * fig.view.scale:
            return None, f"the text {lab.text!r} is far from every crossing"
    if want is not None and math.dist(v, want) > tol:
        return None, f"the label {lab.text!r} is at another crossing"
    return v, ""


def _unjudged(lab: Label) -> dict:
    return {"passed": None, "skipped": True,
            "message": f"the text {lab.text!r} is anchored on a line through its crossing: its angle cannot be read"}


def _on_a_line(fig: Angles, lab: Label, v: Point) -> dict | None:
    """The result for a label whose point sits on a line (a skip for a free text, a failure for
    a ``label_angle``), None when it sits in a wedge."""
    if _lab_sector(fig, v, lab) is not None:
        return None
    return _unjudged(lab) if lab.source == "free_text" else _fail(f"the angle label {lab.text!r} sits on a line")


# ---------------------------------------------------------------------------
# Evaluators
# ---------------------------------------------------------------------------

def _validate_wedge(args: dict, where: str) -> None:
    _label_text(args.get("label"), where, "angle_label_in_wedge")
    _non_empty_names(args, where, "angle_label_in_wedge", 3)
    if set(args) != {"label", "points"} or len(args["points"]) != 3 or len(set(args["points"])) != 3:
        raise ValueError(f"{where}: angle_label_in_wedge needs a label and three distinct points [A, O, B]")


@register_structural_type("angle_label_in_wedge", validate_args=_validate_wedge, name_keys=("points",))
@_evaluator
def _eval_wedge(args: dict, view: DrawingView) -> dict:
    """Test a label's direction inside the minor angle AOB, including at segment ends."""
    points = [view.point(name) for name in args["points"]]
    if None in points:
        return _unknown(args["points"], points)
    a, o, b = points
    lab, err = _find_label(angles(view), args["label"])
    if err:
        return err
    if lab.vertex is not None:
        if lab.degenerate or math.dist(lab.vertex, o) > view.tolerance:
            return _fail(f"angle label {lab.text!r} has a degenerate angle or the wrong vertex")
    elif math.dist(lab.pos, o) > LABEL_REACH_FRACTION * view.scale:
        return _fail(f"label {lab.text!r} is too far from the vertex")
    u, v, probe = _unit(o, a), _unit(o, b), _unit(o, lab.pos)
    if None in (u, v, probe) or abs(_cross(u, v)) < 1e-9:
        return _fail("degenerate wedge or label at vertex")
    # Both turns must have the same orientation as the turn from OA to OB.
    turn = _cross(u, v)
    if turn * _cross(u, probe) > 0 and turn * _cross(probe, v) > 0:
        return _ok()
    return _fail(f"label {lab.text!r} is outside the requested angle")


def _eval_position(args: dict, view: DrawingView) -> dict:
    fig = angles(view)
    line, trans = bind(view, args["lines"])
    x = crossing(view, line, trans)
    if x is None:
        return _fail("the two lines do not cross on the drawn parts")
    lab, err = _find_label(fig, args["label"])
    if err:
        return err
    v, why = _label_vertex(fig, lab, x)
    if v is None:
        return _fail(why)
    blocked = _on_a_line(fig, lab, v)
    if blocked is not None:
        return blocked
    by = args.get("by", "lines")
    sector = _lab_sector(fig, v, lab)
    verdicts: list[tuple[str, bool | None, str]] = []
    if by == "wedge":
        lo, hi = sector[1], sector[2]
        bx, by_ = math.cos((lo + hi) / 2), math.sin((lo + hi) / 2)
        limit = math.sin(math.radians(ANGLE_TOLERANCE_DEG))
        for side in args["sides"]:
            comp = by_ if side in VERTICAL_SIDES else bx
            if abs(comp) <= limit:
                verdicts.append((side, None, f"the wedge of the label points along the {'horizontal' if side in VERTICAL_SIDES else 'vertical'}"))
            else:
                verdicts.append((side, (comp > 0) == (side in ("above", "right")),
                                 f"the wedge of the label {lab.text!r} is not {side} the crossing"))
    else:
        for side in args["sides"]:
            run, sel = (line, args["lines"][0]) if side in VERTICAL_SIDES else (trans, args["lines"][1])
            ok, why = screen_side(run, v, lab.pos, side)
            verdicts.append((side, ok, why or f"the label {lab.text!r} is not {side}{'' if side in VERTICAL_SIDES else ' of'} {_sel_text(sel)}"))
    for side, ok, why in verdicts:
        if ok is False:  # a decidable false side fails even if the other side is undecidable
            return _fail(why)
    for side, ok, why in verdicts:
        if ok is None:
            return {"passed": None, "skipped": True, "message": f"{side} is not judged: {why}"}
    return _ok(f"{lab.text} is {' and '.join(args['sides'])}")


def _wedge(fig: Angles, trans: Run, lab: Label) -> tuple[tuple | None, dict | None]:
    """``((vertex, its line), None)`` for a label at a crossing of ``trans``, else
    ``(None, result)``: a failure (not at the transversal, or the vertex does not have exactly
    one other drawn line) or a skip (a free text anchored on a line)."""
    v, why = _label_vertex(fig, lab)
    if v is None:
        return None, _fail(why)
    if not trans.on_line(v, fig.view.tolerance):
        return None, _fail(f"the label {lab.text!r} is not at a crossing of the transversal")
    others = [r for r in _runs_through(fig, v) if r is not trans]
    if len(others) != 1:
        return None, _fail(f"{len(others)} drawn lines cross the transversal at the vertex of {lab.text!r}"
                           " (expected 1)", "ambiguous")
    blocked = _on_a_line(fig, lab, v)
    if blocked is not None:
        return None, blocked
    return (v, others[0]), None


def _eval_related(args: dict, view: DrawingView) -> dict:
    fig, tol = angles(view), view.tolerance
    found = []
    for text in args["labels"]:
        lab, err = _find_label(fig, text)
        if err:
            return err
        found.append(lab)
    la, lb = found
    if "transversal" in args:
        (trans,) = bind(view, [args["transversal"]])
    else:
        va, why_a = _label_vertex(fig, la)
        vb, why_b = _label_vertex(fig, lb)
        if va is None or vb is None:
            return _fail(why_a or why_b)
        if math.dist(va, vb) <= tol:
            cands = _runs_through(fig, va)
        else:
            cands = [r for r in fig.runs if r.on_line(va, tol) and r.on_line(vb, tol)]
        if not cands:
            return _fail("no drawn line joins the two labels' vertices")
        if len(cands) > 1 and math.dist(va, vb) > tol:
            return _fail(f"{len(cands)} drawn lines join the two labels' vertices", "ambiguous")
        trans = max(cands, key=lambda r: math.dist(r.longest.a, r.longest.b))
    got = []
    for lab in (la, lb):
        w, res = _wedge(fig, trans, lab)
        if res is not None:
            return res
        got.append(w)
    (va, line_a), (vb, line_b) = got
    same_vertex = math.dist(va, vb) <= tol
    rel = args["relation"]
    if rel in ("vertical", "linear_pair"):
        if not same_vertex:
            return _fail(f"the labels are at different crossings, not a {rel}")
        d_line = line_a.direction
        ta, sa = side_sign(trans.direction, va, la.pos), side_sign(d_line, va, la.pos)
        tb, sb = side_sign(trans.direction, vb, lb.pos), side_sign(d_line, vb, lb.pos)
        ok = (ta != tb and sa != sb) if rel == "vertical" else ((ta != tb) != (sa != sb))
        return _ok(rel) if ok else _fail(f"{la.text!r} and {lb.text!r} are not a {rel}")
    if same_vertex:
        return _fail("the two labels are at the same crossing")
    d_a = line_a.direction
    d_b = line_b.direction if _dot(line_b.direction, d_a) >= 0 else (-line_b.direction[0], -line_b.direction[1])
    ta, sa = side_sign(trans.direction, va, la.pos), side_sign(d_a, va, la.pos)
    tb, sb = side_sign(trans.direction, vb, lb.pos), side_sign(d_b, vb, lb.pos)
    inside_a = sa == side_sign(d_a, va, vb)  # interior: facing the other crossing
    inside_b = sb == side_sign(d_b, vb, va)
    ok = {"corresponding": ta == tb and sa == sb,
          "alternate_interior": ta != tb and inside_a and inside_b,
          "alternate_exterior": ta != tb and not inside_a and not inside_b,
          "same_side_interior": ta == tb and inside_a and inside_b,
          "same_side_exterior": ta == tb and not inside_a and not inside_b}[rel]
    if ok:
        return _ok(rel)

    def how(inside: bool) -> str:
        return "interior" if inside else "exterior"
    return _fail(f"{la.text!r} ({how(inside_a)}, {'same' if ta == tb else 'opposite'} side of the transversal as the other) and "
                 f"{lb.text!r} ({how(inside_b)}) "
                 f"are not {rel}")


def _eval_marked(args: dict, view: DrawingView) -> dict:
    fig, tol = angles(view), view.tolerance
    counts: list[set[int]] = []
    for text in args["labels"]:
        lab, err = _find_label(fig, text)
        if err:
            return err
        v, why = _label_vertex(fig, lab)
        if v is None:
            return _fail(why)
        blocked = _on_a_line(fig, lab, v)
        if blocked is not None:
            return blocked
        sector = _lab_sector(fig, v, lab)[0]
        found: set[int] = set()
        for m in fig.marks:
            if math.dist(m.vertex, v) > tol:
                continue
            ua, ub = _unit(m.vertex, m.arms[0]), _unit(m.vertex, m.arms[1])
            if ua is None or ub is None:
                continue
            sign = 1.0 if m.which == "interior" else -1.0  # exterior is the complement sweep, like reflex
            at = (v[0] + sign * (ua[0] + ub[0]), v[1] + sign * (ua[1] + ub[1]))
            if sector_of(fig, v, at, probe=True) == sector:
                found.add(m.count)
        if not found:
            return _fail(f"the angle labelled {lab.text!r} carries no arc mark")
        counts.append(found)
    common = set.intersection(*counts)
    if not common:
        return _fail(f"the labelled angles carry different arc counts {[sorted(c) for c in counts]}")
    if args.get("arcs") is not None and args["arcs"] not in common:
        return _fail(f"the labelled angles carry {sorted(common)} arc(s), expected {args['arcs']}")
    return _ok(f"arcs {sorted(common)}")


def _eval_measure(args: dict, view: DrawingView) -> dict:
    """The wedge each label of this text sits in (between consecutive drawn lines through its
    crossing) measures ``degrees`` within ``tol`` (default ``MEASURE_TOLERANCE_DEG``). Several
    labels reading the same text (vertical angles carrying one expression) must all measure it."""
    fig = angles(view)
    want = norm_label(args["label"])
    hits = [lab for lab in fig.labels if norm_label(lab.text) == want]
    if not hits:
        return _fail(f"no angle label reading {args['label']!r} is drawn", "missing")
    tol = args.get("tol", MEASURE_TOLERANCE_DEG)
    got = []
    for lab in hits:
        v, why = _label_vertex(fig, lab)
        if v is None:
            return _fail(why)
        blocked = _on_a_line(fig, lab, v)
        if blocked is not None:
            return blocked
        _, lo, hi = _lab_sector(fig, v, lab)
        width = math.degrees(hi - lo)
        if abs(width - args["degrees"]) > tol:
            return _fail(f"the angle labelled {lab.text!r} measures {width:.1f} degrees, expected "
                         f"{args['degrees']:g} (tolerance {tol:g})")
        got.append(width)
    return _ok(f"{lab.text} measures " + ", ".join(f"{w:.1f}" for w in got))


# ---------------------------------------------------------------------------
# Validators (run when a scenario file loads)
# ---------------------------------------------------------------------------

def _label_text(value: Any, where: str, kind: str) -> str:
    if not isinstance(value, str) or not norm_label(value):
        raise ValueError(f"{where}: {kind} label {value!r} must be a string with some text")
    return norm_label(value)


def _label_list(args: dict, where: str, kind: str, exactly: int | None) -> None:
    labels = args.get("labels")
    if not isinstance(labels, list) or not labels or (exactly is not None and len(labels) != exactly):
        want = f"exactly {exactly}" if exactly else "at least 1"
        raise ValueError(f"{where}: {kind} 'labels' must be a list of {want} label text(s)")
    keys = [_label_text(x, where, kind) for x in labels]
    if len(set(keys)) != len(keys):
        raise ValueError(f"{where}: {kind} 'labels' lists the same label text twice")


def _validate_position(args: dict, where: str) -> None:
    unknown = sorted(set(args) - {"label", "lines", "sides", "by"})
    if unknown:
        raise ValueError(f"{where}: unknown angle_label_position arg(s) {unknown}")
    _label_text(args.get("label"), where, "angle_label_position")
    sels = _selector_list(args, "lines", where, "angle_label_position", 2, exactly=2)
    if json.dumps(_sel_dict(sels[0]), sort_keys=True) == json.dumps(_sel_dict(sels[1]), sort_keys=True):
        raise ValueError(f"{where}: angle_label_position lists the same line selector twice")
    sides = args.get("sides")
    if (not isinstance(sides, list) or len(sides) != 2 or not all(isinstance(s, str) for s in sides)
            or sorted(s in VERTICAL_SIDES for s in sides) != [False, True]
            or not all(s in SIDES for s in sides)):
        raise ValueError(f"{where}: angle_label_position 'sides' is one of above/below and one of "
                         "left/right (either order)")
    if "by" in args and args["by"] not in ("lines", "wedge"):
        raise ValueError(f"{where}: angle_label_position 'by' must be 'lines' or 'wedge'")


def _validate_related(args: dict, where: str) -> None:
    unknown = sorted(set(args) - {"labels", "relation", "transversal"})
    if unknown:
        raise ValueError(f"{where}: unknown angle_labels_related arg(s) {unknown}")
    _label_list(args, where, "angle_labels_related", 2)
    if args.get("relation") not in RELATIONS:
        raise ValueError(f"{where}: angle_labels_related 'relation' must be one of {list(RELATIONS)}")
    if "transversal" in args:
        _validate_selector(args["transversal"], where)


def _validate_marked(args: dict, where: str) -> None:
    unknown = sorted(set(args) - {"labels", "arcs"})
    if unknown:
        raise ValueError(f"{where}: unknown angle_labels_marked arg(s) {unknown}")
    _label_list(args, where, "angle_labels_marked", None)
    if "arcs" in args and (not _plain_int(args["arcs"]) or args["arcs"] < 1):
        raise ValueError(f"{where}: angle_labels_marked 'arcs' is an arc count (an integer >= 1)")


def _validate_measure(args: dict, where: str) -> None:
    unknown = sorted(set(args) - {"label", "degrees", "tol"})
    if unknown:
        raise ValueError(f"{where}: unknown angle_label_measure arg(s) {unknown}")
    _label_text(args.get("label"), where, "angle_label_measure")
    deg, tol = args.get("degrees"), args.get("tol", MEASURE_TOLERANCE_DEG)
    for key, value in (("degrees", deg), ("tol", tol)):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError(f"{where}: angle_label_measure '{key}' must be a number")
    if not 0 < deg < 360:
        raise ValueError(f"{where}: angle_label_measure 'degrees' must be between 0 and 360")
    if tol <= 0:
        raise ValueError(f"{where}: angle_label_measure 'tol' must be positive (degrees)")


for _name, _eval, _validate in (
    ("angle_label_position", _eval_position, _validate_position),
    ("angle_labels_related", _eval_related, _validate_related),
    ("angle_labels_marked", _eval_marked, _validate_marked),
    ("angle_label_measure", _eval_measure, _validate_measure),
):
    register_structural_type(
        _name, _evaluator(_eval), validate_args=_validate, resolve_names=resolve_line_args,
    )
