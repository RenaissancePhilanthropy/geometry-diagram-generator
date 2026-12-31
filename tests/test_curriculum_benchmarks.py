"""Exercise the shipped curriculum checks on correct and misleading drawings."""
import json
import math
from pathlib import Path

import pytest
import yaml

from evals.run import _run_structural_checks
from evals.scenarios import _validate_scenarios
from evals.sympy_checks import _validate_properties_sympy

ROOT = Path(__file__).resolve().parents[1]
SSA = "geo-m1-t4-l2-ssa-ambiguity-1"


@pytest.fixture(scope="module")
def scenarios():
    rows = yaml.safe_load((ROOT / "evals/scenarios_geometry_curriculum.yaml").read_text())
    copies = {s["id"]: s for s in json.loads((ROOT / "curriculum/student_queries.json").read_text())}
    cases = [r for r in rows if r["id"] in {SSA}]
    for case in cases:
        for key in ("prompt", "required_labels", "expected_properties", "structural_checks"):
            assert copies[case["id"]][key] == case[key]
    return {r["id"]: r for r in _validate_scenarios(cases, strict=True)}


def drawing(points, edges):
    defs = [dict(kind="point_fixed", id=k, x=x, y=y) for k, (x, y) in points.items()]
    render = []
    for i, (a, b) in enumerate(edges):
        defs.append(dict(kind="segment", id=f"s{i}", a=a, b=b))
        render.append(dict(kind="draw", obj=f"s{i}"))
    return dict(define=defs, render=render)


def failures(case, points, diagram):
    results = _validate_properties_sympy(case["expected_properties"], points)
    bad = {r["name"] for r in results if not r["passed"]}
    checks = _run_structural_checks(case["structural_checks"], diagram, None)
    return bad | {name for name, result in checks.items() if not result["passed"]}


def ssa(radius=6, angle=40, base=8):
    theta = math.radians(angle)
    x, y = math.cos(theta), math.sin(theta)
    delta = math.sqrt(radius**2 - (base * y)**2)
    near, far = base * x - delta, base * x + delta
    return {"A": (0, 0), "B": (base, 0), "C1": (near * x, near * y), "C2": (far * x, far * y)}


def grade_ssa(case, points, draw_circle=True):
    d = drawing(points, [("A", "B"), ("A", "C2"), ("B", "C1"), ("B", "C2")])
    if draw_circle:
        d["define"].append(dict(kind="circle_center_point", id="c", center="B", through="C1"))
        d["render"].append(dict(kind="draw", obj="c"))
    return failures(case, points, d)


def test_ssa_two_actual_crossings(scenarios):
    case = scenarios[SSA]
    assert "radius 6 units" in case["prompt"]
    assert grade_ssa(case, ssa()) == set()
    assert grade_ssa(case, ssa(), False) == {"circle_about_B_through_C1"}
    assert "BC1_is_6" in grade_ssa(case, ssa(radius=7))
    assert "angle_BAC1" in grade_ssa(case, ssa(angle=35))
    assert "AB_is_8" in grade_ssa(case, ssa(base=7))
    p = ssa()
    assert "different_intersections" in grade_ssa(case, dict(p, C1=p["C2"]))
    x, y = p["C1"]
    assert "same_ray_from_A" in grade_ssa(case, dict(p, C1=(x, -y)))
