"""verification_level: which kind of evaluated geometric check a record's verdict rests on."""
from __future__ import annotations

import pytest

from evals.gate import VERIFICATION_LEVELS, finalize_gate_status, verification_level

OK = {"passed": True}
FAIL = {"passed": False}
SKIP = {"passed": None, "skipped": True}


@pytest.mark.parametrize("record, level", [
    ({"sympy_property_checks": [{"name": "m", "type": "midpoint", **OK}]}, "compiled"),
    ({"sympy_property_checks": [{"name": "m", "type": "midpoint", **FAIL}]}, "compiled"),         # a failure is evidence too
    ({"sympy_property_checks": [{"name": "m", "type": "midpoint", **SKIP}]}, "none"),             # skipped: not evaluated
    ({"sympy_property_checks": [{"name": "l", "type": "label_present", **OK}]}, "none"),           # a label, not geometry
    ({"sympy_property_checks": [{"name": "m", "type": "mark_present", **OK}], "structural_checks": {"c": OK}}, "structural"),
    ({"structural_checks": {"c": SKIP}}, "none"),
    ({"tikz_checks": {"m": {"type": "midpoint", **OK}}}, "tikz_static"),
    ({"tikz_checks": {"required_labels": OK, "forbidden_labels": OK, "required_entities": OK}}, "none"),
    ({"tikz_checks": {"m": {"type": "mark_present", **OK}}}, "none"),
    ({"tikz_checks": {"m": {"type": "midpoint", **OK}}, "structural_checks": {"c": OK}}, "structural"),
    ({"tikz_checks": {"m": {"type": "midpoint", **OK}},
      "sympy_property_checks": [{"name": "m", "type": "midpoint", **OK}]}, "compiled"),             # the strongest wins
    ({}, "none"),
])
def test_the_strongest_evaluated_geometric_check_sets_the_level(record, level):
    assert verification_level(record) == level and level in VERIFICATION_LEVELS


def test_finalize_gate_status_tags_the_record_for_a_pass_and_a_fail():
    base = {"generation_success": True, "svg_rendered": True, "svg_checks": {"passed": True, "failures": []}}
    passing = {**base, "tikz_code": "x", "tikz_checks": {"m": {"type": "midpoint", **OK}}}
    finalize_gate_status(passing)
    assert passing["gate_status"] == "pass" and passing["verification"] == "tikz_static"
    failing = {**base, "sympy_property_checks": [{"name": "m", "type": "midpoint", **FAIL}]}
    finalize_gate_status(failing)
    assert failing["gate_status"] == "fail" and failing["verification"] == "compiled"
    unchecked = dict(base)
    finalize_gate_status(unchecked)
    assert unchecked["gate_status"] == "pass" and unchecked["verification"] == "none"
