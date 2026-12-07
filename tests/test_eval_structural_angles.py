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
    ("(4x + 15)°", "4x+15"), ("$4x+15$", "4x+15"), ("4x+15^{\\circ}", "4x+15"),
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
    assert r["passed"] is False and r["resolution"] == "unresolved"
    d = fg(al("P", P_BELOW_RIGHT, "a"), al("Q", Q_ABOVE_RIGHT, "a"), al("Q", Q_ABOVE_LEFT, "b"))
    r = related("a", "b", "alternate_interior", d)
    assert r["passed"] is False and r["resolution"] == "ambiguous"


def test_vertex_with_two_other_lines_is_ambiguous():
    extra = [pt("G", 0, 4), pt("H", 4, 0), line("diag", "G", "H"), pt("I", 1, 5), pt("J", 3, -1),
             line("steep", "I", "J")]
    # a third line through P (the steep one passes through (2,2)) makes P's "other line" ambiguous
    steep = [pt("S1", 1, 4), pt("S2", 3, 0), line("st", "S1", "S2")]
    d = fig(BASE + steep, BASE_OPS + [draw("st"), al("P", P_BELOW_RIGHT, "a"), al("Q", Q_ABOVE_RIGHT, "b")])
    r = related("a", "b", "same_side_interior", d)
    assert r["passed"] is False and r["resolution"] == "ambiguous"
    assert extra  # (kept for readability of the geometry above)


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
    assert position("a", ["above", "right"], d)["passed"] is not True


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


def test_horizontal_transversal_makes_left_right_undefined():
    defs = [pt("A", 1, -3), pt("B", 3, 3), pt("C", 4, -3), pt("D", 6, 3), pt("E", 0, 0), pt("F", 7, 0),
            line("top", "A", "B"), line("bot", "C", "D"), line("tr", "E", "F"),
            {"id": "P", "kind": "point_intersection", "obj1": "top", "obj2": "tr"},
            {"id": "Q", "kind": "point_intersection", "obj1": "bot", "obj2": "tr"}]
    d = fig(defs, BASE_OPS + [al("P", ("B", "F"), "a")])
    r = position("a", ["above", "right"], d, lines=(TOP, TR))
    assert r["passed"] is None and "horizontal" in r["message"], r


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
    for n in ("angle_label_position", "angle_labels_related", "angle_labels_marked"):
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
