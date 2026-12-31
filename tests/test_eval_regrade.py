"""regrade.py re-runs expected_properties from the stored figure (SVG-only records too)
and recomputes the gate with the runner's own rule."""
from __future__ import annotations

import pytest

from evals.regrade import ScenarioIndex, _regrade_record
from geometry_diagrams.ir import ir


def _record(**extra) -> dict:
    d = ir.DiagramIR(
        canvas=ir.Canvas(xmin=-1, xmax=5, ymin=-1, ymax=1),
        define=[
            ir.PointFixed(id="pa", x=0.0, y=0.0), ir.PointFixed(id="pb", x=4.0, y=0.0),
            ir.PointFixed(id="pm", x=2.5, y=0.0),  # not the midpoint
        ],
        render=[ir.LabelPoint(p="pa", text="A"), ir.LabelPoint(p="pb", text="B"), ir.LabelPoint(p="pm", text="M")],
    )
    return {
        "scenario_id": "s", "strategy": "recipe", "generation_success": True, "svg_rendered": True,
        "svg_checks": {"passed": True, "failures": []}, "gate_status": "pass", "gate_failures": [],
        "diagram_ir": d.model_dump(mode="json"), "tikz_code": "", "sympy_property_checks": [], **extra,
    }


def _scenario(*props) -> dict:
    return {"id": "s", "prompt": "p", "expected_properties": list(props)}


MIDPOINT = {"name": "m", "type": "midpoint", "args": ["M", "A", "B"]}


def test_an_svg_only_record_is_regraded_for_properties():
    rec, summary = _regrade_record(_record(), _scenario(MIDPOINT))
    assert rec["sympy_property_checks"][0]["passed"] is False
    assert rec["gate_status"] == "fail" and rec["gate_failures"] == ["property:m"]
    assert "gate: pass -> fail" in summary and "properties_changed=1" in summary


def test_a_name_that_resolves_to_nothing_gates_with_its_own_suffix():
    bad = {"name": "m", "type": "midpoint", "args": ["Q", "A", "B"]}
    rec, _ = _regrade_record(_record(), _scenario(bad))
    assert rec["gate_failures"] == ["property:m:unresolved"]


def test_a_passing_property_keeps_the_gate_passing():
    ok = {"name": "m", "type": "midpoint", "args": ["M", "A", "B"], "tol": 5.0}
    rec, summary = _regrade_record(_record(), _scenario(ok))
    assert rec["sympy_property_checks"][0]["passed"] is True and rec["gate_status"] == "pass"


def test_no_property_gate_records_the_failure_without_gating():
    rec, _ = _regrade_record(_record(), _scenario(MIDPOINT), gate_properties=False)
    assert rec["sympy_property_checks"][0]["passed"] is False and rec["gate_status"] == "pass"


def test_keep_recorded_properties_does_not_rerun_them():
    recorded = [{"name": "m", "type": "midpoint", "passed": True, "message": ""}]
    rec, _ = _regrade_record(
        _record(sympy_property_checks=recorded), _scenario(MIDPOINT), recompute_properties=False,
    )
    assert rec["sympy_property_checks"] == recorded and rec["gate_status"] == "pass"


def test_a_record_whose_stored_figure_no_longer_compiles_is_stale_not_gated():
    """The recorded verdicts were reached by an older verifier: re-using them (as a failure) would
    grade a figure nobody can re-check. The properties come back skipped and the gate is a soft pass."""
    recorded = [{"name": "m", "type": "midpoint", "passed": False, "message": "old"}]
    rec, summary = _regrade_record(
        _record(sympy_property_checks=recorded, diagram_ir={"nonsense": 1}), _scenario(MIDPOINT),
    )
    (prop,) = rec["sympy_property_checks"]
    assert prop["passed"] is None and prop["skipped"] and prop["stale"] and "stale" in prop["message"]
    assert prop["stale_reason"]
    assert rec["regrade_stale"] is True and rec["gate_failures"] == [] and rec["gate_status"] == "soft_pass"
    assert summary.startswith("stale")


def test_a_record_with_no_stored_figure_keeps_its_recorded_verdicts():
    recorded = [{"name": "m", "type": "midpoint", "passed": False, "message": "old"}]
    rec, _ = _regrade_record(_record(sympy_property_checks=recorded, diagram_ir=None), _scenario(MIDPOINT))
    assert rec["sympy_property_checks"] == recorded and "regrade_stale" not in rec


def test_a_changed_prompt_is_flagged_not_regraded_differently():
    rec, _ = _regrade_record(_record(user_prompt="the old wording"), _scenario(MIDPOINT))
    assert rec["regrade_prompt_drift"] is True
    rec, _ = _regrade_record(_record(user_prompt=" p "), _scenario(MIDPOINT))   # whitespace only
    assert "regrade_prompt_drift" not in rec


def _index(**files) -> ScenarioIndex:
    index = ScenarioIndex()
    for stem, scenarios in files.items():
        for sc in scenarios:
            index.add(stem, sc)
    return index


def test_one_id_defined_the_same_in_two_files_grades_either_way():
    same = {"id": "s", "prompt": "p", "expected_properties": [MIDPOINT], "tags": ["a"]}
    index = _index(one=[same], two=[{**same, "tags": ["b"]}])      # tags do not grade
    assert index.conflicting_ids() == set()
    assert index.lookup("s", None)[1] is None and index.lookup("s", "unrelated-name")[1] is None
    assert index.lookup("nope", None) == (None, "unknown")


def test_one_id_defined_differently_is_graded_only_when_the_benchmark_picks_a_file():
    a = {"id": "s", "prompt": "p", "expected_properties": [MIDPOINT]}
    b = {"id": "s", "prompt": "p", "expected_properties": []}
    index = _index(one=[a], two=[b])
    assert index.conflicting_ids() == {"s"}
    assert index.lookup("s", "one") == (a, None) and index.lookup("s", "two") == (b, None)
    assert index.lookup("s", None) == (None, "ambiguous")
    assert index.lookup("s", "recipe-custom-name") == (None, "ambiguous")   # a --benchmark-name: no guess


def test_edit_chain_records_are_left_alone():
    chain = _record(chain_id="c1", gate_status="fail")
    rec, summary = _regrade_record(chain, _scenario(MIDPOINT))
    assert rec is chain and summary == "edit-chain" and rec["gate_status"] == "fail"


def test_the_input_record_is_not_mutated():
    original = _record()
    before = dict(original)
    _regrade_record(original, _scenario(MIDPOINT))
    assert original == before


def test_tikz_records_still_regrade_their_tikz_checks_and_the_gate_uses_both():
    rec = _record(
        tikz_code="\\tkzDefPoint(0,0){A}\\tkzDefPoint(4,0){B}\\tkzDefPoint(2.5,0){M}",
        tikz_checks={"m": {"passed": True, "type": "midpoint", "skipped": False}},
    )
    new, summary = _regrade_record(rec, _scenario(MIDPOINT))
    # the tikz check (tolerance 0.01) now fails too; the property is counted once
    assert new["tikz_checks"]["m"]["passed"] is False
    assert new["gate_failures"] == ["m"] and new["gate_status"] == "fail"


def _unlabelled_record(**extra) -> dict:
    """A python_full-like record: opaque ids and no labels, names only in variable_ids."""
    d = ir.DiagramIR(
        canvas=ir.Canvas(xmin=-1, xmax=5, ymin=-1, ymax=1),
        define=[ir.PointFixed(id="__pydsl_pt_1", x=0.0, y=0.0), ir.PointFixed(id="__pydsl_pt_2", x=4.0, y=0.0),
                ir.PointFixed(id="__pydsl_pt_3", x=2.0, y=0.0)],
    )
    return {**_record(**extra), "diagram_ir": d.model_dump(mode="json")}


def test_regrade_resolves_names_through_the_stored_variable_ids():
    ids = {"A": "__pydsl_pt_1", "B": "__pydsl_pt_2", "M": "__pydsl_pt_3", "seg": "__pydsl_seg_9"}
    ok, _ = _regrade_record(_unlabelled_record(variable_ids=ids), _scenario(MIDPOINT))
    assert ok["sympy_property_checks"][0]["passed"] is True and ok["gate_status"] == "pass"
    old, _ = _regrade_record(_unlabelled_record(), _scenario(MIDPOINT))  # a record from before they were stored
    assert old["gate_failures"] == ["property:m:unresolved"]


# --- a TikZ-side entry the TikZ check cannot evaluate must not hold the gate at soft_pass --------

def test_supported_tikz_types_match_the_branches_of_validate_geometric_property():
    import re
    from pathlib import Path
    from geometry_diagrams.util import tikz_geometry as tg
    source = Path(tg.__file__).read_text()
    branches = set(re.findall(r'property_type == "([a-z_]+)"', source))
    assert branches == set(tg.SUPPORTED_PROPERTY_TYPES)
    assert tg.validate_geometric_property({}, "concyclic", ["A", "B", "C", "D"]) is None   # unknown: not evaluated


def test_a_property_the_tikz_check_cannot_evaluate_does_not_soft_pass_a_decided_record():
    from evals.gate import drop_unevaluable_tikz_twins
    from geometry_diagrams.util.tikz_geometry import SUPPORTED_PROPERTY_TYPES as supported
    rec = {
        "generation_success": True, "svg_rendered": True, "svg_checks": {"passed": True, "failures": []},
        "tikz_code": "x", "tikz_checks": {
            "ang": {"passed": None, "type": "line_angle", "skipped": True},          # not evaluable in TikZ
            "mid": {"passed": True, "type": "midpoint", "skipped": False},
            "undecided": {"passed": None, "type": "concyclic", "skipped": True},     # sympy has no verdict
        },
        "sympy_property_checks": [{"name": "ang", "type": "line_angle", "passed": True}],
    }
    drop_unevaluable_tikz_twins(rec, supported)
    assert set(rec["tikz_checks"]) == {"mid", "undecided"}      # a supported or undecided entry stays
    rec["tikz_checks"].pop("undecided")
    from evals.gate import finalize_gate_status
    finalize_gate_status(rec)
    assert rec["gate_status"] == "pass"


def test_regrade_drops_the_skipped_twin_of_a_property_the_compiled_geometry_decides():
    prop = {"name": "m", "type": "line_angle", "args": ["A", "O", "B", 90]}
    rec = _record(tikz_code="x", tikz_checks={"m": {"passed": None, "type": "line_angle", "skipped": True}})
    rec["diagram_ir"]["define"] = [
        {"kind": "point_fixed", "id": "pa", "x": 1.0, "y": 0.0}, {"kind": "point_fixed", "id": "pb", "x": 0.0, "y": 1.0},
        {"kind": "point_fixed", "id": "po", "x": 0.0, "y": 0.0},
    ]
    rec["diagram_ir"]["render"] = [{"kind": "label_point", "p": p, "text": t} for p, t in (("pa", "A"), ("pb", "B"), ("po", "O"))]
    new, _ = _regrade_record(rec, _scenario(prop))
    assert "m" not in new["tikz_checks"] and new["gate_status"] == "pass"


def test_regrade_recomputes_structural_checks_from_the_stored_figure():
    """A structural check added to a scenario after the run is evaluated and gated on regrade
    (it used to be copied through, so it was never gated)."""
    check = {"name": "three_points", "type": "object_exists", "args": {"object": "segment", "points": ["A", "B"]}}
    scenario = {**_scenario(), "structural_checks": [check]}
    rec = _record()                              # points A, B, M are drawn as labelled points, no segment
    assert "structural_checks" not in rec
    new, _ = _regrade_record(rec, scenario)
    assert new["structural_checks"]["three_points"]["passed"] is False
    assert new["regrade_structural_added"] is True          # the record had none: the check is new to it
    assert "structural:three_points" in new["gate_failures"] or "three_points" in new["gate_failures"]
    assert new["gate_status"] == "fail"
    drawn = _record()
    drawn["diagram_ir"]["define"].append({"kind": "segment", "id": "seg", "a": "pa", "b": "pb"})
    drawn["diagram_ir"]["render"].append({"kind": "draw", "obj": "seg"})
    ok, _ = _regrade_record(drawn, scenario)
    assert ok["structural_checks"]["three_points"]["passed"] is True and ok["gate_status"] == "pass"


def test_structural_checks_of_a_stale_figure_are_skipped_not_failed():
    check = {"name": "c", "type": "object_exists", "args": {"object": "circle", "points": ["A"]}}
    rec = _record(diagram_ir={"nonsense": 1})
    new, _ = _regrade_record(rec, {**_scenario(), "structural_checks": [check]})
    assert new["structural_checks"]["c"]["stale"] and new["structural_checks"]["c"]["passed"] is None
    assert new["regrade_stale"] is True and new["gate_status"] == "soft_pass"


def test_a_property_the_scenario_no_longer_has_is_not_graded_from_the_stored_result():
    """Once a scenario drops (or renames) a property, the verdict the run stored for it must not keep
    failing the regraded record: regrade used to keep it whenever no property was left to recompute."""
    rec = _record(
        sympy_property_checks=[{"name": "gone", "type": "midpoint", "passed": False, "message": "old"}],
        tikz_code="x", tikz_checks={"gone": {"passed": False, "type": "midpoint"}, "required_labels": {"passed": True}},
        gate_status="fail", gate_failures=["property:gone", "gone"],
    )
    new, _ = _regrade_record(rec, {"id": "s", "prompt": "p", "expected_properties": []})
    assert new["sympy_property_checks"] == [] and set(new["tikz_checks"]) == {"required_labels"}
    assert new["gate_failures"] == [] and new["gate_status"] == "pass"
    kept, _ = _regrade_record(rec, _scenario({"name": "gone", "type": "midpoint", "args": ["M", "A", "B"]}))
    assert "gone" in kept["tikz_checks"]                        # a property the scenario still has is kept


def test_structural_checks_are_not_added_to_a_record_with_no_stored_figure():
    """An old TikZ-only record has nothing to evaluate a structural check on but a regex over its
    source: adding the check on regrade manufactured failures (9 pythagorean-theorem records)."""
    check = {"name": "three_squares", "type": "polygon_count", "args": {"min": 3, "sides": 4}}
    scenario = {**_scenario(), "structural_checks": [check]}
    rec = _record(diagram_ir=None, tikz_code="\\tkzDrawSegments(A,B)")
    new, _ = _regrade_record(rec, scenario)
    assert not new.get("structural_checks") and "regrade_structural_added" not in new
    assert new["gate_status"] == "pass"
    recorded = _record(diagram_ir=None, tikz_code="x", structural_checks={"three_squares": {"passed": True, "message": ""}})
    again, _ = _regrade_record(recorded, scenario)
    assert again["structural_checks"]["three_squares"]["passed"] is False   # a recorded verdict is re-run


# --- label checks of an SVG-run record are re-evaluated from the stored figure -------------------

def test_regrade_evaluates_required_labels_from_the_stored_figure():
    """An SVG-run record whose run never evaluated its required labels (old SVGs carry no label text)
    used to pass with every label missing; regrade now reads the labels the stored figure draws."""
    rec = _record()    # labelled points A, B, M and no line labels
    scenario = {**_scenario(), "required_labels": ["A", "M", "l"]}
    new, _ = _regrade_record(rec, scenario)
    assert new["tikz_checks"]["required_labels"] == {"passed": False, "missing": ["l"]}
    assert new["gate_status"] == "fail" and any("required_labels" in g for g in new["gate_failures"])
    labelled = _record()
    labelled["diagram_ir"]["render"].append({"kind": "label_free_text", "text": "line l", "at": [1.0, 1.0]})
    ok, _ = _regrade_record(labelled, scenario)
    assert ok["tikz_checks"]["required_labels"]["passed"] is True and ok["gate_status"] == "pass"


def test_regrade_drops_the_label_check_of_a_scenario_that_no_longer_requires_labels():
    rec = _record(tikz_checks={"required_labels": {"passed": False, "missing": ["Z"]}}, gate_status="fail")
    new, _ = _regrade_record(rec, _scenario())
    assert not (new.get("tikz_checks") or {}).get("required_labels") and new["gate_status"] == "pass"


def test_an_untexted_point_label_shows_its_id():
    from evals.regrade import _ir_label_texts
    from geometry_diagrams.ir.ir import DiagramIR
    d = DiagramIR.model_validate(_record()["diagram_ir"])
    d.render.append(ir.LabelPoint(p="pm"))
    assert _ir_label_texts(d) == ["A", "B", "M", "pm"]


def test_regrade_reuses_geometry_but_never_verdicts(monkeypatch):
    from evals import stored_ir

    calls = []
    compile_defs = stored_ir.compile_defs

    def counted(diagram):
        calls.append(diagram)
        return compile_defs(diagram)

    monkeypatch.setattr(stored_ir, "compile_defs", counted)
    scenario = dict(_scenario(MIDPOINT), expected_points={"A": [0, 0]}, structural_checks=[
        {"name": "side", "type": "object_exists", "args": {"object": "segment", "points": ["A", "B"]}},
    ])
    with stored_ir.compilation_cache(maxsize=1):
        failed, _ = _regrade_record(_record(), scenario)
        assert failed["gate_status"] == "fail"
        passed, _ = _regrade_record(_record(), dict(_scenario(), expected_points={"A": [0, 0]}))
        assert passed["gate_status"] == "pass"
        assert len(calls) == 1
        changed = _record()
        changed["diagram_ir"]["define"][2]["x"] = 2
        assert _regrade_record(changed, _scenario(MIDPOINT))[0]["gate_status"] == "pass"
        _regrade_record(_record(), scenario)
        assert len(calls) == 3  # the size-one cache evicted the original
    _regrade_record(_record(), scenario)
    assert len(calls) == 4  # no cache retained across runs


@pytest.mark.parametrize("svg, missing", [
    ('<svg><text data-label-text="h"/></svg>', ["A"]),
    ('<svg data-contract="1"/>', ["A", "h"]),
    ("<svg/>", []),
    ("<svg", []),
    (None, []),
])
def test_regrade_prefers_visible_labels_and_falls_back_to_ir(tmp_path, svg, missing):
    path = tmp_path / "figure.svg"
    if svg is not None:
        path.write_text(svg)
    rec = _record(svg_path=str(path))
    rec["diagram_ir"]["render"].append({"kind": "draw_brace", "p1": [0, 0], "p2": [1, 0], "label": "h"})
    new, _ = _regrade_record(rec, {**_scenario(), "required_labels": ["A", "h"], "forbidden_labels": ["A"]})
    assert new["tikz_checks"]["required_labels"].get("missing", []) == missing
    assert new["tikz_checks"]["forbidden_labels"]["passed"] == ("A" in missing)
