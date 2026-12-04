"""expected_points graded on the compiled geometry: evaluator, gate naming, regrade, level."""
from __future__ import annotations

from evals.gate import finalize_gate_status, verification_level
from evals.point_checks import validate_expected_points_compiled
from evals.property_names import NameResolver
from evals.regrade import _regrade_record
from geometry_diagrams.ir import ir
from geometry_diagrams.ir.to_sympy import compile_defs, float_point_table


def _diagram() -> ir.DiagramIR:
    return ir.DiagramIR(
        canvas=ir.Canvas(xmin=-1, xmax=5, ymin=-1, ymax=1),
        define=[ir.PointFixed(id="pa", x=0.0, y=0.0), ir.PointFixed(id="pb", x=4.0, y=0.0)],
        render=[ir.LabelPoint(p="pa", text="A"), ir.LabelPoint(p="pb", text="B")],
    )


def _eval(expected, tol=1e-4, variable_ids=None):
    d = _diagram()
    pts = float_point_table(compile_defs(d))
    return validate_expected_points_compiled(expected, pts, tol, NameResolver(pts, d, variable_ids))


def test_match_by_label():
    r = _eval({"A": [0, 0], "B": [4, 0]})
    assert r["passed"] is True and r["source"] == "compiled" and r["mismatches"] == {}
    assert r["resolved_names"] == {"A": "pa", "B": "pb"}


def test_mismatch_reports_expected_and_actual():
    r = _eval({"B": [4, 3]})
    assert r["passed"] is False
    assert r["mismatches"]["B"] == {"expected": [4.0, 3.0], "actual": [4.0, 0.0]}


def test_tolerance_is_per_coordinate():
    assert _eval({"B": [4.05, 0]}, tol=0.1)["passed"] is True
    assert _eval({"B": [4.05, 0]}, tol=0.01)["passed"] is False


def test_unresolved_name_is_not_a_mismatch():
    r = _eval({"Q": [1, 1]})
    assert r["passed"] is False and r["unresolved"] == ["Q"] and r["mismatches"] == {} and r["missing"] == []


def test_variable_ids_resolve_a_name():
    assert _eval({"apex": [4, 0]}, variable_ids={"apex": "pb"})["passed"] is True


def _gate(points):
    rec = {"generation_success": True, "svg_rendered": True, "expected_point_checks": points}
    finalize_gate_status(rec)
    return rec


def test_gate_names_unresolved_ambiguous_and_mismatch():
    base = {"passed": False, "missing": [], "mismatches": {}, "source": "compiled"}
    rec = _gate({**base, "unresolved": ["Q"], "ambiguous": ["R"], "mismatches": {"A": {}}})
    assert rec["gate_failures"] == ["point:Q:unresolved", "point:R:ambiguous", "point:A:mismatch"]
    assert rec["gate_status"] == "fail"


def test_stale_points_soft_pass():
    rec = _gate({"passed": None, "skipped": True, "stale": True, "source": "compiled"})
    assert rec["gate_status"] == "soft_pass" and rec["verification"] == "none"


def test_verification_levels():
    ok = {"passed": True, "missing": [], "mismatches": {}}
    assert verification_level({"expected_point_checks": {**ok, "source": "compiled"}}) == "compiled"
    assert verification_level({"expected_point_checks": ok}) == "tikz_static"
    assert verification_level({"expected_point_checks": {"passed": False, **ok, "source": "compiled"}}) == "compiled"


def _record(**extra) -> dict:
    return {
        "scenario_id": "s", "strategy": "recipe", "generation_success": True, "svg_rendered": True,
        "svg_checks": {"passed": True, "failures": []}, "gate_status": "pass", "gate_failures": [],
        "diagram_ir": _diagram().model_dump(mode="json"), "sympy_property_checks": [], **extra,
    }


def _scenario(points) -> dict:
    return {"id": "s", "prompt": "p", "expected_points": points}


def test_svg_only_record_newly_fails():
    rec, summary = _regrade_record(_record(), _scenario({"B": [4, 3]}))
    assert rec["gate_status"] == "fail" and rec["gate_failures"] == ["point:B:mismatch"]
    assert "gate: pass -> fail" in summary and "expected_points_changed" in summary
    assert rec["verification"] == "compiled"


def test_svg_only_record_passes_when_points_match():
    rec, _ = _regrade_record(_record(), _scenario({"A": [0, 0], "B": [4, 0]}))
    assert rec["gate_status"] == "pass" and rec["expected_point_checks"]["passed"] is True


def test_tikz_verdict_moves_aside_and_compiled_decides():
    tikz = {"passed": False, "missing": [], "mismatches": {"B": {"expected": [4.0, 0.0], "actual": [9.0, 0.0]}}}
    rec, _ = _regrade_record(_record(tikz_code="x", expected_point_checks=tikz), _scenario({"B": [4, 0]}))
    assert rec["gate_status"] == "pass" and rec["expected_point_checks_tikz"] == tikz


def test_stale_figure_without_tikz_verdict_is_skipped():
    d = _diagram().model_dump(mode="json")
    d["define"].append({"kind": "point_midpoint", "id": "pz", "a": "nope", "b": "pa"})
    rec, _ = _regrade_record(_record(diagram_ir=d), _scenario({"B": [4, 3]}))
    assert rec["expected_point_checks"]["stale"] is True and rec["regrade_stale"] is True
    assert rec["gate_status"] == "soft_pass"


def test_removed_expected_points_are_forgotten():
    stored = {"passed": False, "missing": ["B"], "mismatches": {}}
    rec, _ = _regrade_record(_record(expected_point_checks=stored), {"id": "s", "prompt": "p"})
    assert rec["expected_point_checks"] is None and rec["gate_status"] == "pass"


def test_record_without_figure_keeps_recorded_points():
    stored = {"passed": False, "missing": ["B"], "mismatches": {}}
    rec, _ = _regrade_record(_record(diagram_ir=None, expected_point_checks=stored), _scenario({"B": [4, 0]}))
    assert rec["gate_failures"] == ["point:B:missing"]


def test_a_name_two_points_share_is_ambiguous():
    d = ir.DiagramIR(
        canvas=ir.Canvas(xmin=-1, xmax=5, ymin=-1, ymax=1),
        define=[ir.PointFixed(id="p1", x=0.0, y=0.0), ir.PointFixed(id="p2", x=4.0, y=0.0)],
        render=[ir.LabelPoint(p="p1", text="A"), ir.LabelPoint(p="p2", text="A")],
    )
    pts = float_point_table(compile_defs(d))
    r = validate_expected_points_compiled({"A": [0, 0]}, pts, 1e-4, NameResolver(pts, d))
    assert r["passed"] is False and r["ambiguous"] == ["A"] and r["unresolved"] == []


def test_removed_expected_points_also_forget_the_tikz_verdict():
    stored = {"passed": False, "missing": ["B"], "mismatches": {}}
    rec, _ = _regrade_record(
        _record(expected_point_checks=stored, expected_point_checks_tikz=stored), {"id": "s", "prompt": "p"})
    assert "expected_point_checks_tikz" not in rec


def test_no_property_gate_records_compiled_points_without_gating():
    from evals.gate import collect_check_outcomes
    rec = {"generation_success": True, "svg_rendered": True,
           "expected_point_checks": {"passed": False, "source": "compiled", "missing": [],
                                     "mismatches": {"B": {}}, "unresolved": [], "ambiguous": []}}
    assert collect_check_outcomes(rec, gate_properties=True)[0] == ["point:B:mismatch"]
    assert collect_check_outcomes(rec, gate_properties=False)[0] == []
    rec["expected_point_checks"]["source"] = None   # a TikZ-source verdict always gated
    assert collect_check_outcomes(rec, gate_properties=False)[0] == ["point:B:mismatch"]


def test_stale_figure_keeps_a_recorded_tikz_verdict():
    d = _diagram().model_dump(mode="json")
    d["define"].append({"kind": "point_midpoint", "id": "pz", "a": "nope", "b": "pa"})
    tikz = {"passed": False, "missing": [], "mismatches": {"B": {"expected": [4.0, 3.0], "actual": [4.0, 0.0]}}}
    rec, _ = _regrade_record(_record(diagram_ir=d, tikz_code="x", expected_point_checks=tikz), _scenario({"B": [4, 3]}))
    assert rec["regrade_stale"] is True and rec["expected_point_checks"] == tikz
    assert rec["gate_failures"] == ["point:B:mismatch"]


def test_a_record_that_recorded_nothing_is_not_reported_changed_when_it_passes():
    _, summary = _regrade_record(_record(), _scenario({"A": [0, 0]}))
    assert "expected_points_changed" not in summary
