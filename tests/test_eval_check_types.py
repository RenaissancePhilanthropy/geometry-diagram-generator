"""Unknown eval check types load as skipped checks, and the registries agree."""
from __future__ import annotations

import logging
import math

import pytest

from evals import check_types as ct
from evals import scenarios as sc
from evals.run import _collect_check_outcomes, _run_structural_checks


def _scenario(**extra) -> list[dict]:
    return [{"id": "s1", "prompt": "Draw a triangle.", **extra}]


def test_every_registered_type_is_complete():
    """One registry, so no second list can drift: each family has what it needs."""
    for name in ct.property_type_names("geometry"):
        t = ct.property_type(name)
        assert t.evaluate is not None and t.dimension in (0, 1, 2, 4), name
    for name in ct.property_type_names("render"):
        assert ct.property_type(name).evaluate is not None
    for name in ct.property_type_names("prism") | ct.property_type_names("stack"):
        t = ct.property_type(name)
        assert t.evaluate is None and t.dimension is None, name  # evaluated on the full symbol table
    for name in ct.structural_type_names():
        assert ct.structural_type(name).evaluate is not None, name
    assert len(ct.property_type_names()) == 31 and ct.structural_type_names() == {
        "polygon_count", "solid_count",
        # the drawing-reading checks (evals/structural_drawing.py)
        "dashed", "shaded", "concentric_circles", "line_name", "mark_group", "polygon_drawn",
        "object_exists", "length_ratios", "object_count",
        "on_drawn_circle", "tangent_to_drawn_circle", "polygon_fans", "prism_projections",
        # the drawn-line checks (evals/structural_lines.py)
        "drawn_lines", "lines_parallel", "lines_perpendicular", "lines_crossed_by", "line_direction",
        "lines_marked", "right_angle_marked",
        "angle_label_in_wedge", "angle_label_position", "angle_labels_related", "angle_labels_marked", "angle_label_measure",
    }


def test_unknown_property_type_loads_marked_unsupported_and_warns_once(caplog):
    raw = _scenario(expected_properties=[
        {"name": "a", "type": "future_check", "args": ["A"]},
        {"name": "b", "type": "future_check", "args": ["B"]},
        {"name": "c", "type": "collinear", "args": ["A", "B", "C"]},
    ])
    with caplog.at_level(logging.WARNING, logger="evals.scenarios"):
        (s,) = sc._validate_scenarios(raw)
    props = {p["name"]: p for p in s["expected_properties"]}
    assert props["a"]["unsupported"] and props["b"]["unsupported"]
    assert "unsupported" not in props["c"]
    assert len([r for r in caplog.records if "future_check" in r.getMessage()]) == 1


def test_unknown_structural_type_loads_marked_unsupported():
    (s,) = sc._validate_scenarios(_scenario(structural_checks=[
        {"name": "x", "type": "future_count", "args": {"min": 2}},
    ]))
    assert s["structural_checks"][0]["unsupported"] is True


def test_strict_restores_the_error():
    with pytest.raises(ValueError, match="future_check"):
        sc._validate_scenarios(
            _scenario(expected_properties=[{"name": "a", "type": "future_check", "args": []}]),
            strict=True,
        )
    with pytest.raises(ValueError, match="future_count"):
        sc._validate_scenarios(
            _scenario(structural_checks=[{"name": "x", "type": "future_count"}]), strict=True
        )


def test_malformed_unknown_checks_still_fail():
    with pytest.raises(ValueError, match="'args' must be a list"):
        sc._validate_scenarios(_scenario(expected_properties=[{"name": "a", "type": "future_check"}]))
    with pytest.raises(ValueError, match="'name' must be a non-empty string"):
        sc._validate_scenarios(_scenario(structural_checks=[{"type": "future_count"}]))


def test_known_types_still_validate_their_args():
    with pytest.raises(ValueError, match="solid_count"):
        sc._validate_scenarios(_scenario(structural_checks=[
            {"name": "x", "type": "solid_count", "args": {"bogus": 1}},
        ]))


def test_unsupported_structural_check_is_skipped_not_passed_and_soft_passes_the_gate():
    results = _run_structural_checks(
        [{"name": "x", "type": "future_count", "args": {}, "unsupported": True}], {"define": []}, None,
    )
    assert results["x"]["passed"] is None and results["x"]["skipped"] is True
    failures, skipped, had = _collect_check_outcomes({"structural_checks": results})
    assert failures == [] and skipped == ["structural:x"] and had


def test_unsupported_property_check_is_skipped_by_the_gate():
    from evals.sympy_checks import _validate_properties_sympy
    results = _validate_properties_sympy([{"name": "a", "type": "future_check", "args": []}], {})
    assert results[0]["passed"] is None
    record = {"sympy_property_checks": results}
    failures, skipped, _ = _collect_check_outcomes(record)
    assert failures == [] and skipped == ["property:a"]


def test_registered_structural_type_is_loadable_and_evaluated():
    ct.register_structural_type("demo_count", lambda args, ir, tikz: {"passed": True, "message": ""})
    try:
        (s,) = sc._validate_scenarios(_scenario(structural_checks=[{"name": "d", "type": "demo_count"}]))
        assert "unsupported" not in s["structural_checks"][0]
        assert _run_structural_checks(s["structural_checks"], {}, None)["d"]["passed"] is True
    finally:
        ct.unregister("structural", "demo_count")
    (s,) = sc._validate_scenarios(_scenario(structural_checks=[{"name": "d", "type": "demo_count"}]))
    assert s["structural_checks"][0]["unsupported"] is True  # gone again


def test_one_registration_adds_a_geometry_type_end_to_end():
    """A new geometry property is one decorated function: the loader accepts it and runs its
    argument validator, the evaluator runs, names resolve, and rel_tol scales by its dimension."""
    from evals.property_names import NameResolver
    from evals.sympy_checks import _validate_properties_sympy

    def need_two(args, where):
        if len(args) != 2:
            raise ValueError(f"{where}: needs two points")

    @ct.register_property_type("demo_close", dimension=1, validate_args=need_two)
    def _close(args, c):
        d = c.dist(c.pt(args[0]), c.pt(args[1]))
        return d < c.tol, f"distance {d:.3f}"

    try:
        (s,) = sc._validate_scenarios(_scenario(expected_properties=[
            {"name": "n", "type": "demo_close", "args": ["A", "B"], "rel_tol": 0.5}]))
        assert "unsupported" not in s["expected_properties"][0]
        with pytest.raises(ValueError, match="needs two points"):
            sc._validate_scenarios(_scenario(expected_properties=[
                {"name": "n", "type": "demo_close", "args": ["A"]}]))
        pts = {"pa": (0.0, 0.0), "pb": (3.0, 0.0), "far": (10.0, 0.0)}
        from geometry_diagrams.ir import ir
        d = ir.DiagramIR(
            canvas=ir.Canvas(xmin=0, xmax=10, ymin=-1, ymax=1),
            define=[ir.PointFixed(id=k, x=v[0], y=v[1]) for k, v in pts.items()],
            render=[ir.LabelPoint(p="pa", text="A"), ir.LabelPoint(p="pb", text="B")],
        )
        (r,) = _validate_properties_sympy(s["expected_properties"], pts, resolver=NameResolver(pts, d))
        assert r["passed"] is True and r["resolved_names"] == {"A": "pa", "B": "pb"}  # 3 < 0.5 * 10 (the figure)
        (r,) = _validate_properties_sympy(
            [{"name": "n", "type": "demo_close", "args": ["A", "B"], "rel_tol": 0.1}], pts,
            resolver=NameResolver(pts, d),
        )
        assert r["passed"] is False and r["tol"] == pytest.approx(1.0)
    finally:
        ct.unregister("property", "demo_close")
    assert ct.property_type("demo_close") is None


def test_registration_rejects_an_incomplete_type():
    with pytest.raises(ValueError, match="tolerance dimension"):
        ct.register_property_type("bad", lambda a, c: (True, ""))
    with pytest.raises(ValueError, match="needs an evaluator"):
        ct.register_property_type("bad", family="render")(None)
    with pytest.raises(ValueError, match="unknown property family"):
        ct.register_property_type("bad", family="nope", dimension=1)
    with pytest.raises(ValueError, match="takes no tolerance dimension"):
        ct.register_property_type("bad", family="prism", dimension=1)
    assert ct.property_type("bad") is None


@pytest.mark.parametrize("fourth, expected", [((3.0, 0.0), True), ((3.0, 0.5), False)])
def test_collinear_checks_every_named_point_not_only_the_first_three(fourth, expected):
    """A fourth point off the line used to be ignored (the evaluator read three names)."""
    ctx = ct.GeometryContext({"A": (0.0, 0.0), "B": (1.0, 0.0), "C": (2.0, 0.0), "D": fourth}, tol=1e-3)
    ok, message = ct.property_type("collinear").evaluate(["A", "B", "C", "D"], ctx)
    assert ok is expected and (expected or "not collinear" in message)


def test_a_degenerate_line_is_the_point_for_distance_checks():
    """``_line_distance`` of a zero-length line is the distance to its point (it was 0.0, so
    ``equidistant_from_sides [X, A, B, B]`` passed for any X on line AB)."""
    assert ct._line_distance((3.0, 4.0), (0.0, 0.0), (0.0, 0.0)) == 5.0
    assert ct._line_distance((3.0, 0.0), (0.0, 0.0), (6.0, 0.0)) == 0.0   # a real line is unchanged
    assert ct._line_distance((3.0, 2.0), (0.0, 0.0), (6.0, 0.0)) == 2.0


def _ctx(points, tol=5e-3):
    return ct.GeometryContext(points, tol=tol)


def test_concyclic_needs_one_circle_through_every_named_point():
    on = {"A": (5.0, 0.0), "B": (0.0, 5.0), "C": (-5.0, 0.0), "D": (0.0, -5.0), "E": (3.0, 4.0)}
    run = ct.property_type("concyclic").evaluate
    assert run(["A", "B", "C", "D"], _ctx(on))[0] is True
    assert run(["A", "B", "C", "D", "E"], _ctx(on))[0] is True
    off = {**on, "D": (0.0, -5.2)}
    ok, message = run(["A", "B", "C", "D"], _ctx(off))
    assert ok is False and "D" in message and "off the circle" in message
    assert run(["A", "B", "C", "D"], _ctx(off, tol=0.5))[0] is True            # the tolerance is a length


def test_concyclic_is_not_decided_by_three_nearly_collinear_first_points():
    """The circle is fitted to the best-spread triple, not to the first three named."""
    import math
    pts = {n: (5 * math.cos(t), 5 * math.sin(t)) for n, t in zip("ABCDE", (0.0, 0.02, 0.04, 2.2, 4.4))}
    assert ct.property_type("concyclic").evaluate(list("ABCDE"), _ctx(pts))[0] is True
    line = {"A": (0.0, 0.0), "B": (1.0, 0.0), "C": (2.0, 0.0), "D": (3.0, 0.0)}
    ok, message = ct.property_type("concyclic").evaluate(list("ABCD"), _ctx(line))
    assert ok is False and "collinear" in message


def test_line_angle_holds_for_the_angle_or_its_supplement():
    """A 40 degree transversal makes 40 or 140 at a crossing, whichever side a point is labelled."""
    run = ct.property_type("line_angle").evaluate
    pts = {"O": (0.0, 0.0), "A": (1.0, 0.0), "B": (math.cos(math.radians(40)), math.sin(math.radians(40))),
           "C": (-1.0, 0.0)}
    assert run(["A", "O", "B", 40], _ctx(pts))[0] is True      # 40
    assert run(["C", "O", "B", 40], _ctx(pts))[0] is True      # 140, the supplement
    assert run(["A", "O", "B", 140], _ctx(pts))[0] is True
    ok, message = run(["A", "O", "B", 90], _ctx(pts))
    assert ok is False and "neither" in message
    assert ct.property_type("angle_value").evaluate(["C", "O", "B", 40], _ctx(pts))[0] is False  # angle_value is exact


@pytest.mark.parametrize("ptype, args", [
    ("concyclic", ["A", "B", "C"]),                  # three points are always concyclic: nothing to check
    ("concyclic", ["A", "B", "C", "A"]),
    ("line_angle", ["A", "O", "A", 40]), ("line_angle", ["A", "O", "B"]),
    ("line_angle", ["A", "O", "B", 0]), ("line_angle", ["A", "O", "B", 180]), ("line_angle", ["A", "O", "B", "40"]),
    ("angle_value", ["A", "O", "B", True]),          # angle_value never read its fourth argument
])
def test_the_new_angle_and_circle_checks_reject_malformed_arguments(ptype, args):
    with pytest.raises(ValueError):
        ct.property_type(ptype).validate_args(args, "x")


def test_distinct_points_rejects_a_foot_on_a_vertex():
    run = ct.property_type("distinct_points").evaluate
    ok_figure = {"A": (0.0, 0.0), "B": (4.0, 0.0), "C": (1.0, 3.0), "H": (1.0, 0.0)}
    assert run(["A", "B", "C", "H"], _ctx(ok_figure, tol=0.02))[0] is True
    ok, message = run(["A", "B", "C", "H"], _ctx({**ok_figure, "H": (4.0, 0.0)}, tol=0.02))
    assert ok is False and "B and H coincide" in message
    assert run(["A", "B", "C", "H"], _ctx({**ok_figure, "H": (4.01, 0.0)}, tol=0.1))[0] is False   # near-coincident
