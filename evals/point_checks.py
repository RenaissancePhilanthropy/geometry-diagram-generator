"""A scenario's ``expected_points`` evaluated on the compiled float point table.

The TikZ-source check (``util/tikz_validation.validate_expected_points``) reads coordinates a
regex finds in TikZ code, so an SVG-run record never had it. This evaluator reads the figure's
compiled points (the table ``to_sympy.float_point_table`` returns, the one the property checks
use) and resolves each scenario name through ``NameResolver`` exactly as properties do.
"""
from __future__ import annotations

from evals.property_names import NameResolutionError, NameResolver

SOURCE_COMPILED = "compiled"


def validate_expected_points_compiled(
    expected_points: dict[str, list[float]],
    points: dict[str, tuple[float, float]],
    tolerance: float,
    resolver: NameResolver | None = None,
) -> dict:
    """Compare each expected point with the compiled point its name resolves to.

    Returns ``{"passed", "missing", "mismatches", "unresolved", "ambiguous", "resolved_names",
    "source"}``. ``missing`` is always empty here (a name that finds no point is ``unresolved``);
    the key keeps the shape of the TikZ result. ``mismatches`` maps a name to
    ``{"expected", "actual"}``. Without a ``resolver`` a name must be an id of ``points``.
    """
    mismatches: dict[str, dict[str, list[float]]] = {}
    unresolved: list[str] = []
    ambiguous: list[str] = []
    resolved_names: dict[str, str] = {}
    for name, expected in expected_points.items():
        try:
            if resolver is not None:
                point_id = resolver.resolve(name)
            elif name in points:
                point_id = name
            else:
                raise NameResolutionError("unresolved", f"no point named {name!r} in the figure")
        except NameResolutionError as exc:
            (ambiguous if exc.kind == "ambiguous" else unresolved).append(name)
            continue
        if point_id != name:
            resolved_names[name] = point_id
        actual = points[point_id]
        ex, ey = float(expected[0]), float(expected[1])
        if abs(actual[0] - ex) > tolerance or abs(actual[1] - ey) > tolerance:
            mismatches[name] = {"expected": [ex, ey], "actual": [actual[0], actual[1]]}
    return {
        "passed": not (mismatches or unresolved or ambiguous),
        "missing": [],
        "mismatches": mismatches,
        "unresolved": unresolved,
        "ambiguous": ambiguous,
        "resolved_names": resolved_names,
        "source": SOURCE_COMPILED,
    }


def stale_expected_points(expected_points: dict, reason: str) -> dict:
    """The result for a stored figure that no longer compiles: skipped, never a pass or a fail."""
    return {
        "passed": None, "skipped": True, "stale": True, "stale_reason": reason,
        "missing": [], "mismatches": {}, "unresolved": [], "ambiguous": [],
        "resolved_names": {}, "source": SOURCE_COMPILED,
    }
