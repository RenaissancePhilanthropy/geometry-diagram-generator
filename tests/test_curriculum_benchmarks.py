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
FANS = "geo-m2-t2-l3-a32-polygon-diagonals-1"
PRISMS = "geo-m4-t2-l1-a13-right-oblique-prisms-1"
SQUARES = "geo-m1-t1-l3-a33-three-squares-diagonals-1"
SSA = "geo-m1-t4-l2-ssa-ambiguity-1"


@pytest.fixture(scope="module")
def scenarios():
    rows = yaml.safe_load((ROOT / "evals/scenarios_geometry_curriculum.yaml").read_text())
    copies = {s["id"]: s for s in json.loads((ROOT / "curriculum/student_queries.json").read_text())}
    cases = [r for r in rows if r["id"] in {SSA, FANS, PRISMS, SQUARES}]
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


def labeled_drawing(points, edges):
    d = drawing(points, edges)
    # No ordering or id assumptions. Every panel has a point labeled A.
    d["render"].extend(dict(kind="label_point", p=pid, text=pid[-1]) for pid in reversed(points))
    return d


def test_side_by_side_fans_check_the_actual_diagonals(scenarios):
    points, edges, diagonals = {}, [], []
    for k, names in enumerate(("ABCD", "ABCDE", "ABCDEF")):
        ids = [f"p{k}{name}" for name in names]
        for j, pid in enumerate(ids):
            theta = math.tau * j / len(ids)
            points[pid] = (3 * k + math.cos(theta), math.sin(theta))
        edges.extend(zip(ids, ids[1:] + ids[:1]))
        diagonals.extend((ids[0], pid) for pid in ids[2:-1])

    def grade(spans):
        return failures(scenarios[FANS], points, labeled_drawing(points, edges + spans))

    assert not grade(diagonals)
    for edge in diagonals:
        assert grade([d for d in diagonals if d != edge]) == {"polygon_fans"}
    assert grade(diagonals + [("p1B", "p1D")]) == {"polygon_fans"}


def prism_drawing(right_dx=0, oblique_dx=1, skew=0):
    points, edges = {}, []
    for k, (top, shift) in enumerate([("DEF", right_dx), ("GHI", oblique_dx)]):
        base_ids = [f"p{k}{name}" for name in "ABC"]
        top_ids = [f"p{k}{name}" for name in top]
        for j, (x, y) in enumerate([(0, 0), (2, 0.4), (1, 1.5)]):
            points[base_ids[j]] = (x + 5 * k, y)
            points[top_ids[j]] = (x + 5 * k + shift, y + 3 + (skew if j == 2 else 0))
        for face in (base_ids, top_ids):
            edges.extend(zip(face, face[1:] + face[:1]))
        edges.extend(zip(base_ids, top_ids))
    d = labeled_drawing(points, edges)
    for i in (0, 9):
        d["render"][i]["style"] = "dashed"
    return d


def test_prism_panels_require_labels_in_each_panel_and_actual_edges(scenarios):
    def grade(d):
        return failures(scenarios[PRISMS], {}, d)

    # A sloping AB is fine. The projected lateral edges themselves must be vertical.
    assert not grade(prism_drawing())
    for d in (prism_drawing(right_dx=1), prism_drawing(oblique_dx=0), prism_drawing(skew=1)):
        assert grade(d) == {"prism_projections"}
    d = prism_drawing()
    for stmt in d["define"]:
        if stmt["id"] in ("p0C", "p0F"):
            stmt["y"] -= 1.3
    assert grade(d) == {"prism_projections"}
    d = prism_drawing()
    d["render"][9].pop("style")
    assert grade(d) == {"prism_projections"}
    d = prism_drawing()
    del d["render"][7]
    assert grade(d) == {"prism_projections"}
    d = prism_drawing()
    next(op for op in d["render"] if op.get("p") == "p1A")["text"] = "J"
    assert grade(d) == {"prism_projections"}


@pytest.mark.parametrize("kind,panels", [
    ("polygon_fans", [["A", "B", "A"], ["A", "B", "C"]]),
    ("prism_projections", [["A", "B", "C"], ["A", "B", "C"]]),
])
def test_bad_panel_specs_fail_at_load(kind, panels):
    with pytest.raises(ValueError, match="panel"):
        _validate_scenarios([dict(id="bad", tier=1, prompt="draw", structural_checks=[
            dict(name="panels", type=kind, args={"panels": panels})
        ])], strict=True)


def test_exported_rubrics_keep_geometry_and_matching_weights(scenarios):
    from curriculum.to_benchmark import build_benchmark_definition

    exported = build_benchmark_definition(list(scenarios.values()), "curriculum")
    questions = {}
    for prompt in exported["prompts"]:
        rubric = prompt["rubric"]
        weights = prompt["metadata"]["raw_weights"]
        assert [q["weight"] for q in rubric] == [round(w / sum(weights), 4) for w in weights]
        questions[prompt["id"]] = [q["text"] for q in rubric]
    assert any("circle centered at B" in q for q in questions[SSA])
    assert any("BC1" in q and "6 units" in q for q in questions[SSA])
    assert sum("diagonals" in q for q in questions[FANS]) == 3
    assert "Is segment AQ drawn?" in questions[SQUARES]
    assert any("26.565" in q for q in questions[SQUARES])
    assert sum("prism" in q for q in questions[PRISMS]) == 2


def test_three_square_inclinations_and_strokes(scenarios):
    case = scenarios[SQUARES]
    points = {name: (i, y) for y, names in enumerate(("LPQR", "ABCD")) for i, name in enumerate(names)}
    edges = ["AD", "LR", "AL", "BP", "CQ", "DR", "AP", "AQ", "AR"]

    def grade(spans=edges, labels="abc"):
        d = drawing(points, spans)
        for a, o, text in zip("LPQ", "PQR", labels):
            d["render"].append(dict(kind="label_angle", angle=dict(a=a, o=o, b="A"), text=text))
        return failures(case, points, d)

    assert grade() == set()
    for span in ("AP", "AQ", "AR"):
        assert f"{span}_drawn" in grade([s for s in edges if s != span])
    assert "square_BCQP" in grade([s for s in edges if s != "CQ"])
    assert "label_b" in grade(labels="acb")
    points["Q"] = (2.2, 0)
    assert "angle_b" in grade()
