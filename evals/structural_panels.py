"""Checks for side-by-side drawings that intentionally reuse point labels.

Each panel lists its vertex labels in perimeter order (base then top for
prisms). Resolve explicit point labels by horizontal position, never by
definition order, script variable or a global first match.
"""
from __future__ import annotations

import math
from itertools import combinations

from evals.check_types import register_structural_type
from evals.property_names import label_shows_name
from evals.structural_drawing import (
    DrawingView, Point, _distance_to_line, _guarded, _result, _skip, _span_is_drawn, read_drawing,
)
from geometry_diagrams.ir.point_labels import labeled_point_ids


def _validate_panels(args: dict, where: str) -> None:
    panels = args.get("panels")
    if set(args) != {"panels"} or not isinstance(panels, list) or len(panels) < 2:
        raise ValueError(f"{where}: expected a list of at least two panels")
    for names in panels:
        if (not isinstance(names, list) or len(names) < 3
                or any(not isinstance(n, str) or not n.strip() for n in names)
                or len(set(names)) != len(names)):
            raise ValueError(f"{where}: each panel needs at least three distinct vertex labels")


def _validate_prisms(args: dict, where: str) -> None:
    _validate_panels(args, where)
    panels = args["panels"]
    if len(panels) != 2 or any(len(p) < 6 or len(p) % 2 for p in panels):
        raise ValueError(f"{where}: expected right and oblique panels with matching base and top vertices")


def _panels(view: DrawingView, panels: list[list[str]]) -> list[list[Point]]:
    labels = labeled_point_ids(view.diagram, untexted_show_id=True)
    coords = [{} for _ in panels]
    for name in dict.fromkeys(n for group in panels for n in group):
        slots = [i for i, group in enumerate(panels) if name in group]
        ids = {pid for text, pids in labels.items() if label_shows_name(text, name) for pid in pids}
        if len(ids) != len(slots):
            raise ValueError(f"expected {len(slots)} points labeled {name}, found {len(ids)}")
        for i, point in zip(slots, sorted(view.points[pid] for pid in ids)):
            coords[i][name] = point

    result = []
    rightmost = -math.inf
    for i, group in enumerate(panels):
        points = [coords[i][n] for n in group]
        if min(x for x, _ in points) <= rightmost:
            raise ValueError(f"panel {i + 1} does not lie to the right of panel {i}")
        rightmost = max(x for x, _ in points)
        if any(math.dist(a, b) <= view.tolerance for a, b in combinations(points, 2)):
            raise ValueError(f"panel {i + 1} has indistinguishable vertices")
        result.append(points)
    return result


@register_structural_type("polygon_fans", validate_args=_validate_panels)
@_guarded
def polygon_fans(args, diagram_ir, tikz_code):
    """Every boundary edge and exactly the diagonals from the first vertex."""
    if not diagram_ir:
        return _skip("needs the authored IR")
    view = read_drawing(diagram_ir)
    panels = args["panels"]
    for k, points in enumerate(_panels(view, panels)):
        names = panels[k]
        # A boundary that doubles back can cover a requested diagonal
        # without producing the triangle it is meant to delimit.
        for a, b in zip(points[1:], points[2:]):
            if _distance_to_line(points[0], a, b) <= view.tolerance:
                return _result(False, f"panel {k + 1}: degenerate triangle in fan")
        for i, j in combinations(range(len(points)), 2):
            expected = i == 0 or j == i + 1
            if _span_is_drawn(view, points[i], points[j]) != expected:
                problem = "missing" if expected else "unexpected"
                return _result(False, f"panel {k + 1}: {problem} span {names[i]}{names[j]}")
    return _result(True)


@register_structural_type("prism_projections", validate_args=_validate_prisms)
@_guarded
def prism_projections(args, diagram_ir, tikz_code):
    """A vertical extrusion followed by an oblique one, both with hidden edges."""
    if not diagram_ir:
        return _skip("needs the authored IR")
    view = read_drawing(diagram_ir)
    panels = args["panels"]
    for k, points in enumerate(_panels(view, panels)):
        names = panels[k]
        n = len(points) // 2
        dx, dy = (points[n][axis] - points[0][axis] for axis in (0, 1))
        tol = view.tolerance
        if all(_distance_to_line(p, points[0], points[1]) <= tol for p in points[2:n]):
            return _result(False, f"panel {k + 1}: collinear base vertices")
        if k == 0 and (abs(dx) > tol or dy <= tol):
            return _result(False, "right prism: top must be directly above base")
        if k == 1 and min(abs(dx), abs(dy)) <= tol:
            return _result(False, "oblique prism: shift the top diagonally")
        edges = []
        for i in range(n):
            x, y = points[i]
            if math.dist((x + dx, y + dy), points[i + n]) > tol:
                return _result(False, f"panel {k + 1}: inconsistent shift at {names[i]}")
            j = (i + 1) % n
            edges.extend([(i, j), (i + n, j + n), (i, i + n)])
        hidden = False
        for i, j in edges:
            if not _span_is_drawn(view, points[i], points[j]):
                return _result(False, f"panel {k + 1}: missing edge {names[i]}{names[j]}")
            hidden |= _span_is_drawn(view, points[i], points[j], dashed_only=True)
        if not hidden:
            return _result(False, f"panel {k + 1}: no dashed hidden edge")
    return _result(True)
