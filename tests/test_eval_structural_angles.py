"""angle_label_position / angle_labels_related / angle_labels_marked (evals/structural_angles.py)
on synthetic transversal figures."""
from __future__ import annotations

import math

import pytest

from evals import check_types as ct
from evals import scenarios as sc
from evals.structural_angles import norm_label
from tests.test_eval_structural_lines import BASE, BASE_OPS, L, T, draw, fig, ft, lab, line, one, pt

TOP, BOT, TR = L("P", "Q"), L("Q", "P"), T("P", "Q")

# BASE: top y=2 and bottom y=0, transversal y = 4 - x through P=(2,2) and Q=(4,0). Arms at P:
# B 0 deg, E 135, A 180, Q 315; at Q: D 0 deg, P 135, C 180, F 315. Wedge names are by the arms.
P_ABOVE_RIGHT, P_ABOVE_LEFT, P_BELOW_LEFT, P_BELOW_RIGHT = ("B", "E"), ("E", "A"), ("A", "Q"), ("Q", "B")
Q_ABOVE_RIGHT, Q_ABOVE_LEFT, Q_BELOW_LEFT, Q_BELOW_RIGHT = ("D", "P"), ("P", "C"), ("C", "F"), ("F", "D")


def al(o, arms, text, which="interior"):
    return {"kind": "label_angle", "angle": {"a": arms[0], "o": o, "b": arms[1]}, "text": text, "which": which}


def arc(o, arms, group=None, which="interior"):
    op = {"kind": "mark_angles", "angles": [{"a": arms[0], "o": o, "b": arms[1]}], "which": which}
    if group:
        op["group"] = group
    return op


def fg(*ops, defs=None):
    return fig(defs or BASE, BASE_OPS + list(ops))


def related(a, b, rel, diagram, **kw):
    return one("angle_labels_related", {"labels": [a, b], "relation": rel, **kw}, diagram)


def position(text, sides, diagram, lines=(TOP, TR)):
    return one("angle_label_position", {"label": text, "lines": list(lines), "sides": sides}, diagram)


# --- label text -------------------------------------------------------------------------

@pytest.mark.parametrize("raw,want", [
    ("(4x + 15)°", "4x+15"), ("m\\angle 1", "1"), ("m∠1", "1"), ("$m\\angle 1$", "1"),
    ("\\(4x+15\\)", "4x+15"), ("30\\textdegree", "30"), ("$4x+15$", "4x+15"), ("4x+15^{\\circ}", "4x+15"),
    ("$(2x+40)^\\circ$", "2x+40"), ("\\angle 3", "3"), ("∠3", "3"), ("angle 3", "3"),
    ("3\\,°", "3"), ("7x − 18", "7x-18"), ("$\\angle\\,5$", "5"), ("X", "x"),
])
def test_label_text_normalisation(raw, want):
    assert norm_label(raw) == want


def test_scenario_text_matches_a_decorated_drawn_label():
    d = fg(al("P", P_ABOVE_RIGHT, "$(4x + 15)^{\\circ}$"), al("Q", Q_ABOVE_RIGHT, "7x-18°"))
    assert related("4x+15", "(7x - 18)°", "corresponding", d)["passed"] is True


# --- relations: right figures pass, near misses fail ------------------------------------

REL_CASES = [
    # relation, (vertex, wedge) at P, (vertex, wedge) at Q for the correct figure
    ("corresponding", P_ABOVE_RIGHT, Q_ABOVE_RIGHT),
    ("corresponding", P_BELOW_LEFT, Q_BELOW_LEFT),
    ("alternate_interior", P_BELOW_LEFT, Q_ABOVE_RIGHT),
    ("alternate_interior", P_BELOW_RIGHT, Q_ABOVE_LEFT),
    ("alternate_exterior", P_ABOVE_LEFT, Q_BELOW_RIGHT),
    ("alternate_exterior", P_ABOVE_RIGHT, Q_BELOW_LEFT),
    ("same_side_interior", P_BELOW_RIGHT, Q_ABOVE_RIGHT),
    ("same_side_interior", P_BELOW_LEFT, Q_ABOVE_LEFT),
    ("same_side_exterior", P_ABOVE_RIGHT, Q_BELOW_RIGHT),
    ("same_side_exterior", P_ABOVE_LEFT, Q_BELOW_LEFT),
]


@pytest.mark.parametrize("rel,wp,wq", REL_CASES)
def test_relation_passes_on_a_correct_figure(rel, wp, wq):
    d = fg(al("P", wp, "a"), al("Q", wq, "b"))
    assert related("a", "b", rel, d)["passed"] is True


def test_alternate_interior_fails_for_exterior_pair_on_opposite_sides():
    d = fg(al("P", P_ABOVE_LEFT, "a"), al("Q", Q_ABOVE_RIGHT, "b"))
    r = related("a", "b", "alternate_interior", d)
    assert r["passed"] is False and "exterior" in r["message"] and "interior" in r["message"]


def test_alternate_interior_fails_for_same_side():
    d = fg(al("P", P_BELOW_RIGHT, "a"), al("Q", Q_ABOVE_RIGHT, "b"))
    assert related("a", "b", "alternate_interior", d)["passed"] is False
    assert related("a", "b", "same_side_interior", d)["passed"] is True


def test_swapped_across_the_transversal_fails_corresponding():
    d = fg(al("P", P_ABOVE_RIGHT, "a"), al("Q", Q_ABOVE_LEFT, "b"))
    assert related("a", "b", "corresponding", d)["passed"] is False


def test_both_numbers_on_the_exterior_pair_fail_same_side_interior():
    d = fg(al("P", P_ABOVE_RIGHT, "a"), al("Q", Q_BELOW_RIGHT, "b"))
    assert related("a", "b", "same_side_interior", d)["passed"] is False
    assert related("a", "b", "same_side_exterior", d)["passed"] is True


def test_exterior_vs_interior_swap_fails_corresponding_and_alternate_exterior():
    d = fg(al("P", P_ABOVE_LEFT, "a"), al("Q", Q_BELOW_LEFT, "b"))
    assert related("a", "b", "alternate_exterior", d)["passed"] is False
    assert related("a", "b", "same_side_exterior", d)["passed"] is True


@pytest.mark.parametrize("rel,wp,wq", [
    ("vertical", P_ABOVE_RIGHT, P_BELOW_LEFT), ("vertical", P_ABOVE_LEFT, P_BELOW_RIGHT),
    ("linear_pair", P_ABOVE_RIGHT, P_ABOVE_LEFT), ("linear_pair", P_ABOVE_RIGHT, P_BELOW_RIGHT),
])
def test_vertical_and_linear_pair_at_one_crossing(rel, wp, wq):
    d = fg(al("P", wp, "a"), al("P", wq, "b"))
    assert related("a", "b", rel, d)["passed"] is True
    other = "linear_pair" if rel == "vertical" else "vertical"
    assert related("a", "b", other, d)["passed"] is False


def test_vertical_across_two_crossings_fails():
    d = fg(al("P", P_ABOVE_RIGHT, "a"), al("Q", Q_BELOW_LEFT, "b"))
    r = related("a", "b", "vertical", d)
    assert r["passed"] is False and "different crossings" in r["message"]


def test_explicit_transversal_selector():
    d = fg(al("P", P_BELOW_LEFT, "a"), al("Q", Q_ABOVE_RIGHT, "b"))
    assert related("a", "b", "alternate_interior", d, transversal=TR)["passed"] is True
    r = related("a", "b", "alternate_interior", d, transversal=TOP)
    assert r["passed"] is False


def test_algebraic_labels_need_no_values():
    d = fg(al("P", P_BELOW_RIGHT, "(2x + 40)°"), al("Q", Q_ABOVE_RIGHT, "(3x + 25)°"))
    assert related("2x+40", "3x+25", "same_side_interior", d)["passed"] is True


def test_missing_label_is_unresolved_and_duplicate_ambiguous():
    d = fg(al("P", P_BELOW_RIGHT, "a"))
    r = related("a", "b", "alternate_interior", d)
    assert r["passed"] is False and r["resolution"] == "missing"
    d = fg(al("P", P_BELOW_RIGHT, "a"), al("Q", Q_ABOVE_RIGHT, "a"), al("Q", Q_ABOVE_LEFT, "b"))
    r = related("a", "b", "alternate_interior", d)
    assert r["passed"] is False and r["resolution"] == "ambiguous"


def test_vertex_with_two_other_lines_is_ambiguous():
    # a third line through P (the steep one passes through (2,2)) makes P's "other line" ambiguous
    steep = [pt("S1", 1, 4), pt("S2", 3, 0), line("st", "S1", "S2")]
    d = fig(BASE + steep, BASE_OPS + [draw("st"), al("P", P_BELOW_RIGHT, "a"), al("Q", Q_ABOVE_RIGHT, "b")])
    r = related("a", "b", "same_side_interior", d)
    assert r["passed"] is False and r["resolution"] == "ambiguous"


# --- free text and degenerate labels ----------------------------------------------------

def test_free_text_labels_are_read_by_anchor():
    d = fg(ft("a", 2.6, 1.6), ft("b", 4.6, 0.6))   # below-right of P, above-right of Q
    assert related("a", "b", "same_side_interior", d)["passed"] is True
    assert position("a", ["below", "right"], d)["passed"] is True


def test_free_text_on_a_line_is_unjudged_not_failed():
    d = fg(ft("a", 3.0, 2.0), ft("b", 4.6, 0.6))   # anchored on the top line
    for r in (related("a", "b", "same_side_interior", d), position("a", ["below", "right"], d),
              one("angle_labels_marked", {"labels": ["a"]}, d)):
        assert r["passed"] is None and r["skipped"] is True and "anchored on a line" in r["message"]


def test_failure_messages_use_scenario_names_not_coordinates():
    d = fg(al("P", P_BELOW_RIGHT, "a"))
    r = position("a", ["above", "right"], d)
    assert "through P" in r["message"] and "(" not in r["message"].split("through P")[1][:3]


def test_label_angle_on_a_line_fails():
    # the angle B-P-A is straight: its bisector is zero, a degenerate authored angle
    d = fg(al("P", ("B", "A"), "a"), al("Q", Q_ABOVE_RIGHT, "b"))
    r = position("a", ["above", "right"], d)
    assert r["passed"] is False and "degenerate" in r["message"]
    assert related("a", "b", "alternate_interior", d)["passed"] is False


def test_label_angle_with_zero_length_arm_fails():
    d = fg(al("P", ("P", "B"), "a"))
    assert position("a", ["above", "right"], d)["passed"] is False


def test_label_angle_whose_bisector_lies_on_a_line_fails():
    # arms B (0 deg) and a point on the line direction 270 deg would put the bisector at 315 deg,
    # which is the transversal's own direction
    d = fig(BASE + [pt("N", 2, 1)], BASE_OPS + [al("P", ("B", "N"), "a")])
    r = position("a", ["below", "right"], d)
    assert r["passed"] is False and "sits on a line" in r["message"]


def test_label_text_far_from_every_crossing_fails():
    d = fg(ft("a", 5.9, 1.0))
    assert position("a", ["above", "right"], d)["passed"] is False


# --- positions --------------------------------------------------------------------------

@pytest.mark.parametrize("wedge,sides", [
    (P_ABOVE_LEFT, ["above", "left"]), (P_ABOVE_RIGHT, ["above", "right"]),
    (P_BELOW_RIGHT, ["below", "right"]), (P_BELOW_LEFT, ["below", "left"]),
])
def test_all_four_quadrants_at_p(wedge, sides):
    d = fg(al("P", wedge, "a"))
    assert position("a", sides, d)["passed"] is True
    assert position("a", sides[::-1], d)["passed"] is True  # the pair is order-free
    for other in (["above", "left"], ["above", "right"], ["below", "right"], ["below", "left"]):
        if other != sides:
            assert position("a", other, d)["passed"] is False


@pytest.mark.parametrize("wedge,sides", [
    (Q_ABOVE_LEFT, ["above", "left"]), (Q_ABOVE_RIGHT, ["above", "right"]),
    (Q_BELOW_RIGHT, ["below", "right"]), (Q_BELOW_LEFT, ["below", "left"]),
])
def test_all_four_quadrants_at_q(wedge, sides):
    d = fg(al("Q", wedge, "a"))
    assert position("a", sides, d, lines=(BOT, TR))["passed"] is True
    # the label is at Q, not at the crossing of the top line and the transversal
    r = position("a", sides, d)
    assert r["passed"] is False and "another crossing" in r["message"]


def test_reflex_label_sits_in_the_opposite_wedge():
    d = fg(al("P", P_ABOVE_RIGHT, "a", which="reflex"))
    assert position("a", ["below", "left"], d)["passed"] is True


def rotated(deg, defs=None):
    c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
    out = []
    for dct in defs or BASE:
        if dct["kind"] == "point_fixed":
            dct = {**dct, "x": c * dct["x"] - s * dct["y"], "y": s * dct["x"] + c * dct["y"]}
        out.append(dct)
    return out


def test_rotated_figure_keeps_screen_sides_by_wedge():
    d = fig(rotated(20), BASE_OPS + [al("P", P_ABOVE_LEFT, "a"), al("P", P_BELOW_RIGHT, "b")])
    assert position("a", ["above", "left"], d)["passed"] is True
    assert position("b", ["below", "right"], d)["passed"] is True
    assert position("a", ["below", "right"], d)["passed"] is False


def test_rotation_can_change_the_screen_side_of_a_wedge():
    # rotated 60 deg the top line runs steeply: the wedge that was above L is now below it
    d = fig(rotated(60), BASE_OPS + [al("P", P_ABOVE_RIGHT, "a")])
    r = position("a", ["above", "right"], d)
    assert r["passed"] is False and "right" in r["message"]
    assert position("a", ["above", "left"], d)["passed"] is True


def steep_defs():
    return [pt("A", 0, 2), pt("B", 6, 2), pt("C", 0, 0), pt("D", 6, 0), pt("E", 1.8, 4), pt("F", 2.3, -2),
            line("top", "A", "B"), line("bot", "C", "D"), line("tr", "E", "F"),
            {"id": "P", "kind": "point_intersection", "obj1": "top", "obj2": "tr"},
            {"id": "Q", "kind": "point_intersection", "obj1": "bot", "obj2": "tr"}]


def test_steep_transversal():
    # T runs from E (upper left) to F (lower right), nearly vertical
    d = fig(steep_defs(), BASE_OPS + [al("P", ("B", "E"), "a"), al("P", ("A", "F"), "b")])
    assert position("a", ["above", "right"], d)["passed"] is True
    assert position("b", ["below", "left"], d)["passed"] is True


def test_vertical_line_makes_above_below_undefined():
    defs = [pt("A", 2, -3), pt("B", 2, 3), pt("C", 4, -3), pt("D", 4, 3), pt("E", 0, 1), pt("F", 6, -1),
            line("top", "A", "B"), line("bot", "C", "D"), line("tr", "E", "F"),
            {"id": "P", "kind": "point_intersection", "obj1": "top", "obj2": "tr"},
            {"id": "Q", "kind": "point_intersection", "obj1": "bot", "obj2": "tr"}]
    d = fig(defs, BASE_OPS + [al("P", ("B", "F"), "a")])
    r = position("a", ["above", "right"], d)
    assert r["passed"] is None and r["skipped"] is True and "vertical" in r["message"]


def _horizontal_transversal():
    defs = [pt("A", 1, -3), pt("B", 3, 3), pt("C", 4, -3), pt("D", 6, 3), pt("E", 0, 0), pt("F", 7, 0),
            line("top", "A", "B"), line("bot", "C", "D"), line("tr", "E", "F"),
            {"id": "P", "kind": "point_intersection", "obj1": "top", "obj2": "tr"},
            {"id": "Q", "kind": "point_intersection", "obj1": "bot", "obj2": "tr"}]
    return fig(defs, BASE_OPS + [al("P", ("B", "F"), "a")])   # the wedge below the steep line L, right of P


def test_horizontal_transversal_makes_left_right_undefined():
    r = position("a", ["below", "right"], _horizontal_transversal())
    assert r["passed"] is None and "horizontal" in r["message"], r


def test_a_decidable_false_side_fails_even_when_the_other_is_undecidable():
    r = position("a", ["above", "right"], _horizontal_transversal())
    assert r["passed"] is False and "above" in r["message"], r


def test_no_ir_skips():
    for t, a in (("angle_label_position", {"label": "a", "lines": [TOP, TR], "sides": ["above", "left"]}),
                 ("angle_labels_related", {"labels": ["a", "b"], "relation": "vertical"}),
                 ("angle_labels_marked", {"labels": ["a"]})):
        assert ct.structural_type(t).evaluate(a, None, None)["passed"] is None


# --- arcs -------------------------------------------------------------------------------

def test_arc_in_the_labelled_wedge_passes():
    d = fg(al("P", P_BELOW_LEFT, "3"), al("Q", Q_ABOVE_RIGHT, "6"),
           arc("P", P_BELOW_LEFT), arc("Q", Q_ABOVE_RIGHT))
    r = one("angle_labels_marked", {"labels": ["3", "6"], "arcs": 1}, d)
    assert r["passed"] is True, r


def test_arc_on_the_other_alternate_interior_pair_fails():
    # texts in the right wedges, arcs on the other alternate interior pair
    d = fg(al("P", P_BELOW_LEFT, "3"), al("Q", Q_ABOVE_RIGHT, "6"),
           arc("P", P_BELOW_RIGHT), arc("Q", Q_ABOVE_LEFT))
    r = one("angle_labels_marked", {"labels": ["3", "6"]}, d)
    assert r["passed"] is False and "carries no arc mark" in r["message"]


def test_arc_on_only_one_label_fails():
    d = fg(al("P", P_BELOW_LEFT, "3"), al("Q", Q_ABOVE_RIGHT, "6"), arc("P", P_BELOW_LEFT))
    assert one("angle_labels_marked", {"labels": ["3", "6"]}, d)["passed"] is False


def test_arc_counts_must_be_common_and_match_n():
    d = fg(al("P", P_BELOW_LEFT, "3"), al("Q", Q_ABOVE_RIGHT, "6"),
           arc("P", P_BELOW_LEFT, "1"), arc("Q", Q_ABOVE_RIGHT, "2"))
    r = one("angle_labels_marked", {"labels": ["3", "6"]}, d)
    assert r["passed"] is False and "different arc counts" in r["message"]
    d = fg(al("P", P_BELOW_LEFT, "3"), al("Q", Q_ABOVE_RIGHT, "6"),
           arc("P", P_BELOW_LEFT, "2"), arc("Q", Q_ABOVE_RIGHT, "2"))
    assert one("angle_labels_marked", {"labels": ["3", "6"]}, d)["passed"] is True
    assert one("angle_labels_marked", {"labels": ["3", "6"], "arcs": 2}, d)["passed"] is True
    r = one("angle_labels_marked", {"labels": ["3", "6"], "arcs": 1}, d)
    assert r["passed"] is False and "expected 1" in r["message"]


def test_reflex_arc_marks_the_reflex_sector_not_the_labelled_one():
    d = fg(al("P", P_BELOW_LEFT, "3"), arc("P", P_BELOW_LEFT, which="reflex"))
    assert one("angle_labels_marked", {"labels": ["3"]}, d)["passed"] is False


def test_arm_points_further_along_the_ray_still_match():
    d = fg(al("P", P_BELOW_LEFT, "3"), arc("P", ("B", "E")))   # B-P-E is the wedge above
    assert one("angle_labels_marked", {"labels": ["3"]}, d)["passed"] is False
    d = fg(al("P", P_BELOW_LEFT, "3"), arc("P", ("A", "F")))   # F lies along the same ray as Q
    assert one("angle_labels_marked", {"labels": ["3"]}, d)["passed"] is True


# --- opaque ids (recipe / pydsl figures) --------------------------------------------------

def _opaque():
    pre = "__pydsl_"
    ids = {d["id"] for d in BASE}
    rename = lambda v: pre + v if v in ids else v  # noqa: E731
    defs = []
    for d in BASE:
        d = dict(d)
        for k, v in list(d.items()):
            if k in ("id", "p", "q", "obj1", "obj2", "a", "b"):
                d[k] = rename(v)
        defs.append(d)
    return defs, rename


def test_opaque_ids_with_variable_ids_and_unlabelled_points():
    defs, rn = _opaque()
    ops = [draw(rn("top")), draw(rn("bot")), draw(rn("tr")),
           al(rn("P"), tuple(map(rn, P_BELOW_RIGHT)), "2x+40"),
           al(rn("Q"), tuple(map(rn, Q_ABOVE_RIGHT)), "3x+25"),
           arc(rn("P"), tuple(map(rn, P_BELOW_RIGHT)))]
    d = fig(defs, ops)
    vids = {k: rn(k) for k in ("P", "Q")}
    args = {"lines": [TOP, TR], "label": "2x+40", "sides": ["below", "right"]}
    assert ct.structural_type("angle_label_position").evaluate(args, d, None)["passed"] is not True
    from evals.run import _run_structural_checks
    res = _run_structural_checks([
        {"name": "pos", "type": "angle_label_position", "args": args},
        {"name": "rel", "type": "angle_labels_related",
         "args": {"labels": ["2x+40", "3x+25"], "relation": "same_side_interior", "transversal": TR}},
        {"name": "arc", "type": "angle_labels_marked", "args": {"labels": ["2x+40"], "arcs": 1}},
    ], d, None, variable_ids=vids)
    assert {k: v["passed"] for k, v in res.items()} == {"pos": True, "rel": True, "arc": True}


# --- load-time validation ---------------------------------------------------------------

def _load(ctype, args):
    return sc._validate_scenarios([{
        "id": "x", "prompt": "p", "structural_checks": [{"name": "c", "type": ctype, "args": args}]}])


def test_registered():
    for n in ("angle_label_position", "angle_labels_related", "angle_labels_marked", "angle_label_measure"):
        assert ct.structural_type(n).validate_args is not None


@pytest.mark.parametrize("ctype,args", [
    ("angle_label_position", {"label": "3", "lines": [TOP, TR], "sides": ["below", "left"]}),
    ("angle_label_position", {"label": "3", "lines": ["m", {"through": ["P", "Q"]}], "sides": ["right", "above"]}),
    ("angle_labels_related", {"labels": ["4x+15", "7x-18"], "relation": "corresponding"}),
    ("angle_labels_related", {"labels": ["a", "b"], "relation": "linear_pair", "transversal": TR}),
    ("angle_labels_marked", {"labels": ["3", "6"]}),
    ("angle_labels_marked", {"labels": ["4"], "arcs": 2}),
])
def test_valid_args_load(ctype, args):
    _load(ctype, args)


@pytest.mark.parametrize("ctype,args", [
    ("angle_label_position", {"label": "3", "lines": [TOP, TR], "sides": ["above", "below"]}),
    ("angle_label_position", {"label": "3", "lines": [TOP, TR], "sides": ["left", "right"]}),
    ("angle_label_position", {"label": "3", "lines": [TOP, TR], "sides": ["above"]}),
    ("angle_label_position", {"label": "3", "lines": [TOP, TR], "sides": ["above", "up"]}),
    ("angle_label_position", {"label": "3", "lines": [TOP, TR], "sides": ["above", "left", "x"]}),
    ("angle_label_position", {"label": "3", "lines": [TOP], "sides": ["above", "left"]}),
    ("angle_label_position", {"label": "3", "lines": [TOP, TOP], "sides": ["above", "left"]}),
    ("angle_label_position", {"label": "3", "lines": [TOP, TR, BOT], "sides": ["above", "left"]}),
    ("angle_label_position", {"label": "3", "lines": [{"through": "P", "bogus": 1}, TR], "sides": ["above", "left"]}),
    ("angle_label_position", {"label": "  ", "lines": [TOP, TR], "sides": ["above", "left"]}),
    ("angle_label_position", {"label": "3", "lines": [TOP, TR], "sides": ["above", "left"], "x": 1}),
    ("angle_labels_related", {"labels": ["a", "b"], "relation": "adjacent"}),
    ("angle_labels_related", {"labels": ["a"], "relation": "vertical"}),
    ("angle_labels_related", {"labels": ["a", "a"], "relation": "vertical"}),
    ("angle_labels_related", {"labels": ["a", "$a$"], "relation": "vertical"}),
    ("angle_labels_related", {"labels": ["a", 2], "relation": "vertical"}),
    ("angle_labels_related", {"labels": ["a", "b", "c"], "relation": "vertical"}),
    ("angle_labels_related", {"labels": ["a", "b"], "relation": "vertical", "transversal": {}}),
    ("angle_labels_related", {"labels": ["a", "b"], "relation": "vertical", "extra": 1}),
    ("angle_labels_marked", {"labels": []}),
    ("angle_labels_marked", {"labels": ["3", "3"]}),
    ("angle_labels_marked", {"labels": ["3"], "arcs": 0}),
    ("angle_labels_marked", {"labels": ["3"], "arcs": True}),
    ("angle_labels_marked", {"labels": ["3"], "arcs": 1.5}),
    ("angle_labels_marked", {"labels": ["3"], "extra": 1}),
])
def test_bad_args_rejected(ctype, args):
    with pytest.raises(ValueError):
        _load(ctype, args)


def test_angle_module_imports_first_in_a_fresh_process():
    import subprocess
    import sys
    code = ("import evals.structural_angles; from evals import check_types as ct; "
            "assert 'angle_labels_marked' in ct.structural_type_names() and 'drawn_lines' in ct.structural_type_names()")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr


# --- scale independence (the "on a line" test is angular) ---------------------------------

def scaled(k, defs=None):
    return [dict(d, x=d["x"] * k, y=d["y"] * k) if d["kind"] == "point_fixed" else d for d in (defs or BASE)]


@pytest.mark.parametrize("k", [0.05, 1, 20, 100])
def test_a_correct_figure_passes_at_any_scale(k):
    d = fig(scaled(k), BASE_OPS + [al("P", P_BELOW_LEFT, "3"), al("Q", Q_ABOVE_RIGHT, "6"),
                                   arc("P", P_BELOW_LEFT), arc("Q", Q_ABOVE_RIGHT)])
    assert position("3", ["below", "left"], d)["passed"] is True
    assert related("3", "6", "alternate_interior", d)["passed"] is True
    assert one("angle_labels_marked", {"labels": ["3", "6"], "arcs": 1}, d)["passed"] is True
    # and the wrong wedge still fails at that scale
    assert position("3", ["above", "right"], d)["passed"] is False


def narrow_wedge_figure(deg, k):
    c, s_ = math.cos(math.radians(deg)), math.sin(math.radians(deg))
    defs = [pt("O", 0, 0), pt("A", -6 * k, 0), pt("B", 6 * k, 0), pt("C", -6 * k * c, -6 * k * s_),
            pt("E", 6 * k * c, 6 * k * s_), line("l1", "A", "B"), line("l2", "C", "E")]
    return fig(defs, [draw("l1"), draw("l2"), al("O", ("B", "E"), "w"), arc("O", ("B", "E"))])


@pytest.mark.parametrize("deg", [10, 15, 20])
@pytest.mark.parametrize("k", [1, 5, 50])
def test_narrow_wedges_pass_at_any_scale(deg, k):
    d = narrow_wedge_figure(deg, k)
    lines = [{"through": ["A", "B"]}, {"through": ["C", "E"]}]
    args = {"label": "w", "lines": lines, "sides": ["above", "right"]}
    assert one("angle_label_position", args, d)["passed"] is True
    assert one("angle_label_position", {**args, "by": "wedge"}, d)["passed"] is True
    assert one("angle_labels_marked", {"labels": ["w"], "arcs": 1}, d)["passed"] is True
    assert one("angle_label_position", {**args, "sides": ["below", "right"]}, d)["passed"] is False


def test_a_label_genuinely_on_a_line_still_fails_or_skips_at_scale():
    for k in (1, 20):
        d = fig(scaled(k) + [pt("N", 2 * k, 1 * k)], BASE_OPS + [al("P", ("B", "N"), "a"), ft("t", 3 * k, 2 * k)])
        r = position("a", ["below", "right"], d)
        assert r["passed"] is False and "sits on a line" in r["message"]
        assert position("t", ["below", "right"], d)["passed"] is None


def test_exterior_mark_is_the_complement_sweep_not_the_interior_wedge():
    d = fg(al("P", P_BELOW_LEFT, "3"), arc("P", P_BELOW_LEFT, which="exterior"))
    assert one("angle_labels_marked", {"labels": ["3"]}, d)["passed"] is False


# --- by: wedge (quadrant of the labelled wedge) -------------------------------------------

def lean_fig(steep, shallow, labels):
    """Parallels at `steep` degrees through P and Q, the transversal at `shallow` degrees; the
    wedges at P and Q numbered clockwise from upper-left by `labels` (8 texts, or None)."""
    r = math.radians
    us, ut = (math.cos(r(steep)), math.sin(r(steep))), (math.cos(r(shallow)), math.sin(r(shallow)))
    P, Q = (0.0, 0.0), (4 * ut[0], 4 * ut[1])
    defs = [pt("P", *P), pt("Q", *Q),
            pt("A", P[0] - 3 * us[0], P[1] - 3 * us[1]), pt("B", P[0] + 3 * us[0], P[1] + 3 * us[1]),
            pt("C", Q[0] - 3 * us[0], Q[1] - 3 * us[1]), pt("D", Q[0] + 3 * us[0], Q[1] + 3 * us[1]),
            pt("E", -2 * ut[0], -2 * ut[1]), pt("F", Q[0] + 2 * ut[0], Q[1] + 2 * ut[1]),
            line("l1", "A", "B"), line("l2", "C", "D"), line("tr", "E", "F")]
    # wedges at P by direction: Q-side (shallow), B (steep), E (shallow+180), A (steep+180)
    # (shallow < steep): [shallow, steep] upper-right, [steep, shallow+180] upper-left, ...
    ops = [draw("l1"), draw("l2"), draw("tr")]
    wedges_p = [("B", "E"), ("Q", "B"), ("A", "Q"), ("E", "A")]      # upper-left, upper-right, lower-right, lower-left
    wedges_q = [("D", "P"), ("F", "D"), ("C", "F"), ("P", "C")]
    if steep < shallow:                                             # the lean the other way round
        raise ValueError
    for k, w in enumerate(wedges_p):
        ops.append(al("P", w, labels[k]))
    for k, w in enumerate(wedges_q):
        ops.append(al("Q", w, labels[4 + k]))
    return fig(defs, ops)


NUMS = [str(k) for k in range(1, 9)]
CLOCKWISE = [["above", "left"], ["above", "right"], ["below", "right"], ["below", "left"]]


def numbering_verdicts(d, by):
    out = []
    for k, text in enumerate(NUMS):
        v, w = ("P", "Q") if k < 4 else ("Q", "P")
        args = {"label": text, "lines": [L(v, w), T(v, w)], "sides": CLOCKWISE[k % 4]}
        if by:
            args["by"] = by
        out.append(one("angle_label_position", args, d)["passed"])
    return out


def test_wedge_numbering_on_a_steep_parallels_shallow_transversal_figure():
    d = lean_fig(80, 10, NUMS)
    assert numbering_verdicts(d, "wedge") == [True] * 8
    assert numbering_verdicts(d, None) != [True] * 8  # the literal line/transversal rule misreads it


def test_wedge_numbering_swapped_two_and_four_fails():
    swapped = ["1", "4", "3", "2", "5", "6", "7", "8"]
    d = lean_fig(80, 10, swapped)
    res = numbering_verdicts(d, "wedge")
    assert res[1] is False and res[3] is False and res[0] is True and res[2] is True


def test_wedge_numbering_with_the_other_lean():
    # parallels at 100 degrees (leaning left), transversal at 10: the same four quadrants
    d = lean_fig(100, 10, NUMS)
    assert numbering_verdicts(d, "wedge") == [True] * 8


def test_wedge_and_lines_agree_on_horizontal_parallels():
    for wedge, sides in ((P_ABOVE_LEFT, ["above", "left"]), (P_ABOVE_RIGHT, ["above", "right"]),
                         (P_BELOW_RIGHT, ["below", "right"]), (P_BELOW_LEFT, ["below", "left"])):
        d = fg(al("P", wedge, "a"))
        for other in CLOCKWISE:
            a = position("a", other, d)["passed"]
            b = one("angle_label_position", {"label": "a", "lines": [TOP, TR], "sides": other, "by": "wedge"}, d)["passed"]
            assert a == b == (other == sides)


def test_wedge_along_an_axis_is_skipped_unless_a_side_is_decidably_false():
    # two lines 4 degrees either side of horizontal: the wedge between them points along +x, so a
    # human cannot say above or below, but "right" is decidable
    c, s_ = math.cos(math.radians(4)), math.sin(math.radians(4))
    defs = [pt("O", 0, 0), pt("B", 6 * c, -6 * s_), pt("E", 6 * c, 6 * s_), pt("A", -6 * c, 6 * s_),
            pt("C", -6 * c, -6 * s_), line("l1", "A", "B"), line("l2", "C", "E")]
    d = fig(defs, [draw("l1"), draw("l2"), al("O", ("B", "E"), "w")])
    args = {"label": "w", "lines": [{"through": ["A", "B"]}, {"through": ["C", "E"]}],
            "sides": ["above", "right"], "by": "wedge"}
    r = one("angle_label_position", args, d)
    assert r["passed"] is None and "not judged" in r["message"]
    r = one("angle_label_position", {**args, "sides": ["above", "left"]}, d)
    assert r["passed"] is False


def test_by_validator():
    base = {"label": "3", "lines": [TOP, TR], "sides": ["below", "left"]}
    _load("angle_label_position", {**base, "by": "wedge"})
    _load("angle_label_position", {**base, "by": "lines"})
    for bad in ("quadrant", True, None):
        with pytest.raises(ValueError):
            _load("angle_label_position", {**base, "by": bad})


def test_missing_label_gates_as_missing_not_as_point_naming():
    from evals.gate import finalize_gate_status
    d = fg(al("P", P_BELOW_RIGHT, "a"))
    r = related("a", "b", "alternate_interior", d)
    assert r["resolution"] == "missing"
    rec = {"structural_checks": {"rel": r}, "generation_success": True, "svg_rendered": True}
    finalize_gate_status(rec)
    assert "structural:rel:missing" in rec["gate_failures"]


# --- angle_label_measure ----------------------------------------------------------------

def measure(text, degrees, diagram, **kw):
    return one("angle_label_measure", {"label": text, "degrees": degrees, **kw}, diagram)


def test_measure_reads_the_labelled_wedge():
    d = fg(al("P", P_ABOVE_RIGHT, "a"), al("P", P_ABOVE_LEFT, "b"))  # 135 and 45 degrees
    assert measure("a", 135, d)["passed"] is True
    assert measure("b", 45, d)["passed"] is True
    r = measure("a", 45, d)
    assert r["passed"] is False and "135.0" in r["message"] and "45" in r["message"]


def test_measure_tolerance_default_and_explicit():
    d = fg(al("P", P_ABOVE_LEFT, "a"))
    assert measure("a", 49, d)["passed"] is True
    assert measure("a", 52, d)["passed"] is False
    assert measure("a", 52, d, tol=8)["passed"] is True


def test_measure_reflex_label_reads_its_own_wedge():
    d = fg(al("P", P_ABOVE_LEFT, "r", which="reflex"))   # sits in the opposite wedge, also 45 degrees
    assert measure("r", 45, d)["passed"] is True


def test_measure_every_label_of_a_repeated_text_must_match():
    mixed = fg(al("P", P_ABOVE_LEFT, "x"), al("P", P_BELOW_LEFT, "x"))      # 45 and 135 degrees
    assert measure("x", 135, mixed)["passed"] is False
    good = fg(al("P", P_ABOVE_RIGHT, "x"), al("P", P_BELOW_LEFT, "x"))      # 135 and 135
    assert measure("x", 135, good)["passed"] is True


def test_measure_missing_label():
    assert measure("zz", 45, fg(al("P", P_ABOVE_RIGHT, "a")))["resolution"] == "missing"


def test_measure_matches_decorated_text():
    d = fg(al("P", P_ABOVE_RIGHT, "$(3x + 10)^{\\circ}$"))
    assert measure("3x+10", 135, d)["passed"] is True


def test_measure_no_ir_skips():
    assert ct.structural_type("angle_label_measure").evaluate({"label": "a", "degrees": 45}, None, None)["passed"] is None


@pytest.mark.parametrize("args", [
    {"label": "a", "degrees": 45}, {"label": "a", "degrees": 98.75, "tol": 3},
])
def test_measure_valid_args_load(args):
    _load("angle_label_measure", args)


@pytest.mark.parametrize("args", [
    {"label": "a"}, {"degrees": 45}, {"label": " ", "degrees": 45}, {"label": "a", "degrees": 0},
    {"label": "a", "degrees": 360}, {"label": "a", "degrees": "45"}, {"label": "a", "degrees": True},
    {"label": "a", "degrees": 45, "tol": 0}, {"label": "a", "degrees": 45, "tol": -1},
    {"label": "a", "degrees": float("nan")}, {"label": "a", "degrees": 45, "x": 1},
])
def test_measure_bad_args_rejected(args):
    with pytest.raises(ValueError):
        _load("angle_label_measure", args)


def test_named_wedge_accepts_either_arm_order_and_checks_free_text_direction():
    def grade(op, points="EPA"):
        return one("angle_label_in_wedge", {"label": "x", "points": list(points)}, fg(op))["passed"]

    assert grade(al("P", ("A", "E"), "x"))
    assert grade(ft("x", 1.6, 2.1), "APE")
    assert not grade(ft("x", 1.6, 2))
    assert not grade(ft("x", 1.6, 1.9))
    assert not grade(al("P", ("A", "E"), "x", "reflex"))
    assert not grade(al("Q", ("P", "C"), "x"))
    with pytest.raises(ValueError, match="distinct"):
        _load("angle_label_in_wedge", {"label": "x", "points": ["E", "P", "E"]})
