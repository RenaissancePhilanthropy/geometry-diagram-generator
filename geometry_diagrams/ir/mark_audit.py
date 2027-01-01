"""Warning-only checks for length ticks, arc ticks and parallel chevrons.

Compare each declared relation and, separately, the symbols that survive
style and palette resolution. Ordinary angle arcs can denote a sum or
identify an angle without implying equality. Right angles use angle_audit.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from itertools import combinations

from . import ir
from .checks import _check_congruent_arcs
from .curve_measures import CurveMeasureError, curve_length, radii_equal
from .derived import effective_defs
from .render_util import ARC_STMT_TYPES, mark_group_symbols, svg_color, svg_style_color, translate_style_colors
from .to_sympy import arc_param_frame

_REL_TOL = .005


@dataclass(frozen=True)
class MarkFinding:
    kind: str
    objects: tuple[str, str]
    groups: tuple[str | None, str | None]
    message: str


@dataclass(frozen=True)
class _Mark:
    obj: str
    name: str
    group: str | None
    op_index: int
    symbol: str
    color: str
    value: float
    arc: tuple[float, float, float, float] | None = None

    @property
    def parallel(self):
        return self.symbol.startswith("chevron")


def _marks(diagram, sym, ops):
    symbols, counts = mark_group_symbols(ops, diagram.styles or {})
    styles = translate_style_colors(diagram.styles or {}, svg_color, None)
    defs = {d.id: d for d in effective_defs(diagram)}
    names = {op.p: op.text for op in diagram.render if isinstance(op, ir.LabelPoint) and op.text}
    for index, op in enumerate(ops):
        group = op.group
        color = svg_style_color(op.style or group, styles) or "black"
        curved = isinstance(op, ir.MarkArcs)
        parallel = not curved and op.ticks is None and group and group.startswith("parallel")
        if parallel:
            symbol = f"chevron × {counts.get(group, 1)}"
        elif curved or op.ticks is not None:
            symbol = f"tick × {op.ticks or counts.get(group, 1)}"
        else:
            glyph = symbols.get(group, "|")
            symbol = glyph if "s" in glyph else f"tick × {len(glyph)}"
        for obj in op.arcs if curved else op.segs:
            stmt = defs.get(obj)
            if obj not in sym:
                continue
            arc = None
            if curved:
                if not isinstance(stmt, ARC_STMT_TYPES):
                    continue
                a, b = stmt.start, stmt.end
                try:
                    value = curve_length(sym[obj])
                except CurveMeasureError:
                    continue
                _, _, hr, vr, start, end = arc_param_frame(sym[obj])
                arc = hr, vr, start, end
            else:
                if not isinstance(stmt, (ir.Segment, ir.Ray)):
                    continue
                a, b = stmt.a, stmt.b
                p, q = sym.get(a), sym.get(b)
                if not hasattr(p, "x") or not hasattr(q, "x"):
                    continue
                dx, dy = float(q.x - p.x), float(q.y - p.y)
                if dx == dy == 0:
                    continue
                value = math.degrees(math.atan2(dy, dx)) % 180 if parallel else math.hypot(dx, dy)
            left, right = names.get(a, a), names.get(b, b)
            name = left + right if len(left) == len(right) == 1 else obj
            yield _Mark(obj, name, group, index, symbol, color, value, arc)


def _requested_correspondence(a: _Mark, b: _Mark, request: str) -> bool:
    """Allow explicit matching tick instructions for named proportional sides only."""
    if not re.search(r"\b(?:similarity|similar|proportional)\b", request, re.I):
        return False
    if not a.symbol.startswith("tick") or len(a.name) != 2 or len(b.name) != 2 or a.arc or b.arc:
        return False
    count = a.symbol.split()[-1]
    words = {"1": "one", "2": "two", "3": "three"}
    for x, y in ((a, b), (b, a)):
        if re.search(rf"\b(?:{count}|{words.get(count, count)})\s+tick(?:\s+mark)?s?\s+on\s+"
                     rf"{re.escape(x.name)}\s+and\s+{re.escape(y.name)}\b", request, re.I):
            return True
    return False


def _difference(a: _Mark, b: _Mark, sym, tolerance: float):
    if a.parallel:
        delta = abs((a.value - b.value + 90) % 180 - 90)
        if delta > tolerance:
            return "nonparallel", f"{a.name} and {b.name} differ in direction by {delta:.2f}°"
    elif a.arc and b.arc:
        if all(radii_equal(*arc[:2]) for arc in (a.arc, b.arc)):
            ra, rb = a.arc[0], b.arc[0]
            sa, sb = (math.degrees(arc[3] - arc[2]) for arc in (a.arc, b.arc))
            if not math.isclose(ra, rb, rel_tol=_REL_TOL) or abs(sa - sb) > tolerance:
                return "incongruent_arcs", (
                    f"arc {a.name} (radius {ra:.5g}, sweep {sa:.2f}°) and "
                    f"arc {b.name} (radius {rb:.5g}, sweep {sb:.2f}°) are not congruent")
        else:
            ok, message = _check_congruent_arcs([a.obj, b.obj], sym, _REL_TOL)
            if not ok:
                return "incongruent_arcs", message
    elif not math.isclose(a.value, b.value, rel_tol=_REL_TOL):
        return "unequal_lengths", f"{a.name} and {b.name} have lengths {a.value:.5g} and {b.value:.5g}"
    return None


def audit_marks(diagram: ir.DiagramIR, sym: dict, request: str | None = None,
                tolerance_deg: float = 1.) -> list[MarkFinding]:
    """Return one witness per conflicting group or reused visible symbol."""
    ops = [op for op in diagram.render if isinstance(op, (ir.MarkSegments, ir.MarkArcs))]
    if not ops:
        return []
    findings = []
    seen = set()
    for a, b in combinations(_marks(diagram, sym, ops), 2):
        if a.obj == b.obj or a.parallel != b.parallel:
            continue
        # Two separate mark_parallel calls with chevrons=N share the name
        # parallelN even if each names a different set of parallel objects.
        declared = a.op_index == b.op_index or (a.group and a.group == b.group and not a.parallel)
        if declared:
            if a.group and a.group.startswith("proportional"):
                continue
            key = ("group", a.group or a.op_index, a.parallel)
        else:
            if (a.symbol, a.color) != (b.symbol, b.color):
                continue
            key = ("symbol", a.symbol, a.color)
        if key in seen:
            continue
        diff = _difference(a, b, sym, tolerance_deg)
        if not diff:
            continue
        kind, detail = diff
        if declared and kind == "unequal_lengths" and request and _requested_correspondence(a, b, request):
            continue
        if declared:
            message = f"Mark group {a.group or a.symbol}: {detail}."
        else:
            kind = "symbol_reuse"
            message = (f"Separate groups use the same {a.color} {a.symbol}, but {detail}. "
                       "Use distinct mark counts for different relations.")
        findings.append(MarkFinding(kind, (a.obj, b.obj), (a.group, b.group), message))
        seen.add(key)
    return findings
