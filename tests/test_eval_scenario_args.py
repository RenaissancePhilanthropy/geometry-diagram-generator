"""Scenario property arguments are checked at load: a degenerate or malformed one
(a repeated point, an angle named by a number) would fail every model, so it is an
error in the scenario file, not a verdict on the figure."""
from __future__ import annotations

import glob

import pytest

from evals import scenarios as sc

# Edit-chain and locality-judgment files use a different schema (no `prompt`).
_OTHER_SCHEMA = {"scenarios_editing_chains.yaml", "scenarios_locality_judgment.yaml"}
_FILES = sorted(f for f in glob.glob("evals/scenarios*.yaml") if f.split("/")[-1] not in _OTHER_SCHEMA)


def _load(ptype: str, args: list):
    return sc._validate_scenarios([{
        "id": "s", "prompt": "p", "expected_properties": [{"name": "n", "type": ptype, "args": args}],
    }])


@pytest.mark.parametrize("ptype,args", [
    ("right_angle", ["A", "O", "B"]), ("angle_value", ["A", "O", "B", 90]),
    ("angle_equal", [["A", "O", "B"], ["C", "P", "D"]]),
    ("equal_lengths", [["A", "B"], ["C", "D"]]), ("parallel", [["A", "B"], ["C", "D"]]),
    ("perpendicular", [["A", "B"], ["C", "D"]]), ("collinear", ["A", "B", "C"]),
    ("collinear", ["A", "B", "C", "D"]), ("midpoint", ["M", "A", "B"]),
    # trivially true (an endpoint is on its own segment, a point is on the circle through itself):
    # allowed, they say "this point is drawn"
    ("point_on_segment", ["A", "A", "C"]), ("point_on_circle", ["P", "O", "P"]),
    ("point_on_line", ["P", "A", "B"]), ("not_between", ["D", "B", "C"]),
    ("same_side", ["P", "Q", "A", "B"]), ("centroid", ["G", "A", "B", "C"]),
    ("tangent", [["P", "T"], "O", "T"]),                    # T is on the tangent line: the usual form
    ("tangent", [["A", "B"], "O", "T"]), ("angle_bisector", ["D", "A", "B", "C"]),
    ("intersects", [["A", "B"], ["C", "D"], "P"]), ("distance_equals", [["A", "B"], 5]),
])
def test_well_formed_arguments_load(ptype, args):
    _load(ptype, args)


@pytest.mark.parametrize("ptype,args", [
    ("right_angle", ["A", "A", "B"]),                       # a repeated point: no angle
    ("angle_value", ["A", "O", "A", 90]),
    ("angle_equal", [["A", "O", "B"]]),                     # one angle
    ("angle_equal", [["1", "2"], ["3", "2"]]),              # angles named by number, as pairs
    ("angle_equal", [["A", "O", "A"], ["C", "P", "D"]]),
    ("equal_lengths", [["A", "A"], ["C", "D"]]),            # a zero-length segment
    ("parallel", [["A", "B", "C"], ["D", "E"]]),             # a segment of three points
    ("perpendicular", [["R", "B"], ["M", "M"]]),
    ("collinear", ["C", "F", "C"]),                         # trivially true
    ("collinear", ["A", "B"]),
    ("midpoint", ["M", "A", "A"]),
    ("angle_equal", [["B", "A", "C"], ["B", "A", "C"]]),    # an angle with itself ...
    ("angle_equal", [["B", "A", "C"], ["C", "A", "B"]]),    # ... in either orientation
    ("point_on_line", ["P", "A", "A"]),                     # a degenerate line
    ("point_on_segment", ["P", "A", "A"]),
    ("point_on_circle", ["O", "O", "R"]),                   # the centre on its own circle
    ("point_on_circle", ["P", "O", "O"]),                   # radius 0
    ("not_between", ["B", "B", "C"]),                       # D at an end is "between"
    ("same_side", ["P", "Q", "A", "A"]), ("opposite_side", ["P", "A", "A", "B"]),
    ("centroid", ["G", "A", "B", "A"]), ("equidistant_from_sides", ["I", "A", "B", "B"]),
    ("point_on_line", ["P", "A"]),                          # too few points
    ("tangent", [["A", "A"], "O", "T"]),                    # a line through one point
    ("tangent", [["A", "B"], "O", "O"]),                    # a circle of radius 0
    ("angle_bisector", ["D", "A", "D", "C"]), ("angle_bisector", ["A", "A", "B", "C"]),
    ("intersects", [["A", "A"], ["C", "D"], "P"]), ("intersects", [["A", "B"], ["C", "C"], "P"]),
    ("distance_equals", [["A", "A"], 5]),
    ("right_angle", ["A", 5, "B"]),                         # a number where a point belongs
])
def test_degenerate_or_malformed_arguments_are_rejected(ptype, args):
    with pytest.raises(ValueError, match="expected_properties\\[1\\]"):
        _load(ptype, args)


@pytest.mark.parametrize("path", _FILES)
def test_every_scenario_file_loads_strictly(path):
    """Strict: a misspelt check type in a committed file is an error here (the lenient
    load is for scenario files from another branch), not a check that silently skips."""
    assert sc.load_scenarios(path, strict=True)


def test_unsupported_checks_are_counted_for_the_run_summary():
    scenarios = sc._validate_scenarios([{
        "id": "s", "prompt": "p",
        "expected_properties": [{"name": "a", "type": "right_angel", "args": []},
                                {"name": "b", "type": "right_angel", "args": []}],
        "structural_checks": [{"name": "c", "type": "future_count", "args": {}}],
    }])
    assert sc.count_unsupported_checks(scenarios) == {("property", "right_angel"): 2, ("structural", "future_count"): 1}
    assert sc.count_unsupported_checks(_validate_clean()) == {}


def _validate_clean():
    return sc._validate_scenarios([{"id": "s", "prompt": "p", "expected_properties": [
        {"name": "a", "type": "midpoint", "args": ["M", "A", "B"]}]}])


def test_the_two_other_schema_files_are_the_only_ones_excluded():
    assert {f.split("/")[-1] for f in glob.glob("evals/scenarios*.yaml")} - {f.split("/")[-1] for f in _FILES} == _OTHER_SCHEMA


def test_a_scenario_id_defined_in_several_files_grades_the_same_in_each():
    """Regrade cannot pick between differing definitions of one id (it grades only a record whose
    benchmark names a file), so a copy of a scenario that is edited in one file must be edited in
    the others. ``exterior-angle`` differs on purpose (scenarios.yaml adds a not_between check)."""
    from pathlib import Path
    from evals.regrade import _scenario_index
    index = _scenario_index([Path(p) for p in _FILES])
    assert index.conflicting_ids() == {"exterior-angle"}
