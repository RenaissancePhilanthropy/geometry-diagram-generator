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
    ("Use the word top.", "top", False),                                     # an English word is not a point name
    ("Mark the top of the cylinder.", "top", False), ("Label the line l_left.", "l_left", False),
    ("Draw line m and label it m.", "m", True),                               # one lowercase letter is a name
    ("Draw a line and label it 'm', then a second line 'n'.", "n", True),     # a quoted name, not a prime
    ("Draw a line labelled \"m\".", "m", True),
    ("Reflect triangle ABC to A''B''C''.", "B''", True),                      # double primes are not quotes
    ("Reflect triangle ABC to A''B''C''.", "B'", False),
    ("The triangle is NOT isosceles.", "N", False),                           # inside an all-caps word
    ("Prove by SAS that the triangles are congruent.", "S", False),
    ("Prove by SAS that triangle ABC is congruent.", "A", True),               # but ABC still names A
    ("I want to see the incenter.", "I", True),
    ("I want to see the circle.", "I", False),                                # the pronoun
    ("Draw prism GHI.", "I", True),
    ("Mark the point I on the figure.", "I", True),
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
    assert found == {("helper", "unnamed-helper"): "top",
                     ("vac", "vacuous"): "A is one of the two points that define the segment"}


def test_a_circle_centre_the_prompt_never_names_is_its_own_kind():
    scenario = {"id": "s", "prompt": "Draw a circle and inscribe quadrilateral QUAD.", "expected_properties": [
        {"name": "q", "type": "point_on_circle", "args": ["Q", "O", "U"]},
        {"name": "t", "type": "point_on_line", "args": ["Q", "top", "D"]},
    ]}
    found = {(f["property"], f["kind"]): f["detail"] for f in audit.audit_scenario(scenario)}
    assert found == {("q", "unnamed-center"): "O", ("t", "unnamed-helper"): "top"}
    no_circle = {**scenario, "prompt": "Draw quadrilateral QUAD."}                # nothing says a centre exists
    assert ("q", "unnamed-helper") in {(f["property"], f["kind"]) for f in audit.audit_scenario(no_circle)}


def test_required_labels_the_prompt_never_asks_for_are_reported():
    scenario = {"id": "s", "prompt": "Draw two circles and label the radii r.", "required_labels": [
        "r", "O", "16", "radii", "60\u00b0"]}
    (f,) = audit.audit_scenario(scenario)
    assert f["property"] == "required_labels" and f["kind"] == "unnamed-label"
    assert f["detail"] == "O, 60\u00b0"      # r and radii are in the prompt; 16 is a computed number


@pytest.mark.parametrize("path", sorted(glob.glob("evals/scenarios*.yaml")))
def test_every_scenario_file_can_be_audited(path):
    assert isinstance(audit.audit_file(path), dict)


def test_expected_points_the_prompt_never_names_are_reported():
    from evals.scenario_audit import audit_scenario
    found = audit_scenario({"id": "s", "prompt": "Plot A at (0, 0) and B at (4, 0).",
                            "expected_points": {"A": [0, 0], "apex": [1, 1]}})
    assert [(f["property"], f["detail"]) for f in found] == [("expected_points", "apex")]
