"""The generated scenario file (evals/scenarios_generated.yaml, from evals/generate_scenarios.py)
carries no property that is true of every figure, and its circle and transversal checks are real."""
from __future__ import annotations

import yaml

from evals import scenario_audit as audit
from evals.run import _run_structural_checks
from geometry_diagrams.ir import ir

SCENARIOS = {s["id"]: s for s in yaml.safe_load(open("evals/scenarios_generated.yaml"))}


def test_no_generated_property_is_true_of_every_figure():
    vacuous = [(s["id"], f["property"]) for s in SCENARIOS.values() for f in audit.audit_scenario(s)
               if f["kind"] == "vacuous"]
    assert vacuous == []


def test_the_transversal_scenarios_check_one_angle_not_a_labelled_pair():
    trv = [s for k, s in SCENARIOS.items() if k.startswith("tpl-t3-trv-")]
    assert len(trv) == 16
    for s in trv:
        types = [p["type"] for p in s["expected_properties"]]
        assert "angle_equal" not in types and types.count("line_angle") == 1
        (angle,) = [p for p in s["expected_properties"] if p["type"] == "line_angle"]
        assert angle["args"][3] == int(s["id"].rsplit("-", 1)[1])      # the transversal's angle from the id


def _circle_figure(draw_circle: bool) -> dict:
    d = ir.DiagramIR(
        canvas=ir.Canvas(xmin=-4, xmax=4, ymin=-4, ymax=4),
        define=[ir.PointFixed(id="O", x=0, y=0), ir.PointFixed(id="P", x=3, y=0),
                *( [ir.CircleCenterPoint(id="c", center="O", through="P")] if draw_circle else [] )],
        render=[ir.DrawPoints(points=["O", "P"]), *([ir.Draw(obj="c")] if draw_circle else [])],
    )
    return d.model_dump(mode="json")


def test_a_circle_scenario_is_checked_by_the_circle_that_is_drawn():
    scenario = SCENARIOS["tpl-t1-circle-O-P-r3"]
    (check,) = scenario["structural_checks"]
    assert _run_structural_checks([check], _circle_figure(True), None)[check["name"]]["passed"] is True
    assert _run_structural_checks([check], _circle_figure(False), None)[check["name"]]["passed"] is False
