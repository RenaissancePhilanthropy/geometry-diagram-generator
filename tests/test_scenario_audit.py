"""evals.scenario_audit: properties naming a point the prompt never mentions, and properties true
of every figure (a report over the scenario files, not a gate)."""
from __future__ import annotations

import glob

import pytest

from evals import scenario_audit as audit


@pytest.mark.parametrize("prompt, name, expected", [
    ("Draw triangle ABC with a point D on BC.", "A", True),          # a letter inside a capital run
    ("Draw triangle ABC with a point D on BC.", "D", True),
    ("Draw triangle ABC with a point D on BC.", "E", False),
    ("Mark the midpoint M of AB.", "M", True),
    ("Draw a line through A and B.", "top", False),                  # a helper name the prompt never says
    ("Draw a line through A and B.", "ref1", False),
    ("Label the points A, B and A' (A prime).", "A'", True),
    ("Reflect A to A′.", "A'", True),
    ("Reflect A to A prime.", "A'", True),
    ("Reflect A to B.", "A'", False),                                # A is named, A' is not
    ("Circles O1 and O2 touch.", "O1", True),
    ("Circles O_1 and O_{2} touch.", "O2", True),
    ("Circles O1 and O2 touch.", "O", False),                        # O alone is not O1
    ("Draw the center O.", "O", True),
    ("Use the word top.", "top", True),
])
def test_prompt_names(prompt, name, expected):
    assert audit.prompt_names(prompt, name) is expected


def test_vacuous_properties():
    assert audit.vacuous_reason("point_on_segment", ["A", "A", "C"])
    assert audit.vacuous_reason("point_on_line", ["C", "A", "C"])
    assert audit.vacuous_reason("point_on_circle", ["P", "O", "P"])
    assert audit.vacuous_reason("point_on_segment", ["M", "A", "C"]) is None
    assert audit.vacuous_reason("point_on_circle", ["P", "O", "R"]) is None
    assert audit.vacuous_reason("collinear", ["A", "B", "C"]) is None


def test_audit_scenario_reports_both_kinds_and_skips_non_geometry_types():
    scenario = {"id": "s", "prompt": "Draw triangle ABC.", "expected_properties": [
        {"name": "ok", "type": "collinear", "args": ["A", "B", "C"]},
        {"name": "helper", "type": "parallel", "args": [["A", "B"], ["top", "C"]]},
        {"name": "vac", "type": "point_on_segment", "args": ["A", "A", "C"]},
        {"name": "text", "type": "label_present", "args": ["Q"]},      # text argument, not a point
    ]}
    found = {(f["property"], f["kind"]): f["detail"] for f in audit.audit_scenario(scenario)}
    assert found == {("helper", "unnamed"): "top", ("vac", "vacuous"): "A is one of the two points that define the segment"}


@pytest.mark.parametrize("path", sorted(glob.glob("evals/scenarios*.yaml")))
def test_every_scenario_file_can_be_audited(path):
    assert isinstance(audit.audit_file(path), dict)
