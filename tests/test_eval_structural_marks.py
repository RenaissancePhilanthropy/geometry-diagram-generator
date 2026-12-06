"""lines_marked / right_angle_marked (evals/structural_lines.py) on small synthetic figures."""
from __future__ import annotations

import pytest

from evals import check_types as ct
from evals import scenarios as sc
from tests.test_eval_structural_lines import BASE, BASE_OPS, L, T, draw, fig, one, pt, seg

TOP, BOT = L("P", "Q"), L("Q", "P")
# P = (2, 2) and Q = (4, 0) are where the transversal E-F crosses the top and bottom lines.
DEFS = BASE + [
    pt("a1", 3.5, 2), pt("a2", 4.5, 2), seg("mt", "a1", "a2"),      # on the top line, clear of P
    pt("b1", 0.5, 0), pt("b2", 1.5, 0), seg("mb", "b1", "b2"),      # on the bottom line, clear of Q
    pt("h1", 1.8, 2), pt("h2", 2.2, 2), seg("ht", "h1", "h2"),      # on the top line, centred on P
    pt("g1", 3.8, 0), pt("g2", 4.2, 0), seg("hb", "g1", "g2"),      # on the bottom line, centred on Q
    pt("t1", 2.9, 1.1), pt("t2", 3.1, 0.9), seg("mtr", "t1", "t2"),  # on the transversal
]


def mk(segs, group=None, ticks=None):
    op = {"kind": "mark_segments", "segs": segs}
    if group is not None:
        op["group"] = group
    if ticks is not None:
        op["ticks"] = ticks
    return op


def fg(*marks):
    return fig(DEFS, BASE_OPS + list(marks))


def marked(mark, diagram, lines=(TOP, BOT), **kw):
    return one("lines_marked", {"lines": list(lines), "mark": mark, **kw}, diagram)


def test_common_chevron_on_both_lines_passes():
    r = marked("parallel", fg(mk(["mt", "mb"], "parallel")))
    assert r["passed"] is True, r


def test_only_one_line_marked_fails():
    r = marked("parallel", fg(mk(["mt"], "parallel")))
    assert r["passed"] is False and "carries no parallel mark" in r["message"]


def test_different_groups_fail():
    r = marked("parallel", fg(mk(["mt"], "parallel1"), mk(["mb"], "parallel2")))
    assert r["passed"] is False and "common" in r["message"]


def test_chevrons_are_not_ticks_and_ticks_are_not_chevrons():
    chev, ticks = fg(mk(["mt", "mb"], "parallel")), fg(mk(["mt", "mb"], ticks=1))
    assert marked("tick", chev)["passed"] is False
    assert marked("parallel", ticks)["passed"] is False
    assert marked("tick", ticks)["passed"] is True
    assert marked("any", chev)["passed"] is True and marked("any", ticks)["passed"] is True


def test_any_needs_one_family_in_common_not_one_on_each_line():
    r = marked("any", fg(mk(["mt"], "parallel"), mk(["mb"], ticks=2)))
    assert r["passed"] is False


def test_group_without_ticks_is_a_palette_tick_mark():
    assert marked("tick", fg(mk(["mt", "mb"], "par")))["passed"] is True


@pytest.mark.parametrize("groups,expect", [
    (["parallel"], 1), (["parallel1"], 1), (["parallel2"], 2), (["parallel5"], 5),
])
def test_resolved_chevron_count(groups, expect):
    d = fg(mk(["mt", "mb"], groups[0]))
    assert marked("parallel", d, count=expect)["passed"] is True
    assert marked("parallel", d, count=expect + 1)["passed"] is False


def test_count_is_the_resolved_count_not_the_group_name():
    # `parallel_1` is not the name `parallel1`: as the second unnumbered group drawn it draws two
    d = fg(mk(["mtr"], "parallel"), mk(["mt", "mb"], "parallel_1"))
    assert marked("parallel", d, count=2)["passed"] is True
    assert marked("parallel", d, count=1)["passed"] is False


def test_explicit_ticks_and_palette_counts():
    assert marked("tick", fg(mk(["mt", "mb"], ticks=4)), count=4)["passed"] is True
    assert marked("tick", fg(mk(["mt", "mb"], ticks=4)), count=3)["passed"] is False
    pal = fg(mk(["mtr"], "x"), mk(["mt", "mb"], "y"))        # y is the second palette entry: two ticks
    assert marked("tick", pal, count=2)["passed"] is True
    assert marked("tick", pal, count=1)["passed"] is False


def test_slash_glyph_has_no_tick_count():
    d = fg(*[mk(["mtr"], f"g{i}") for i in range(3)], mk(["mt", "mb"], "g9"))
    assert marked("tick", d)["passed"] is True
    assert marked("tick", d, count=4)["passed"] is False


def test_only_fails_when_another_line_carries_the_group():
    both = fg(mk(["mt", "mb"], "parallel"))
    assert marked("parallel", both, only=True)["passed"] is True
    three = fg(mk(["mt", "mb", "mtr"], "parallel"))
    r = marked("parallel", three, only=True)
    assert r["passed"] is False and "another drawn line" in r["message"]
    assert marked("parallel", three)["passed"] is True


def test_only_ignores_a_different_group_on_the_third_line():
    d = fg(mk(["mt", "mb"], "parallel1"), mk(["mtr"], "parallel2"))
    assert marked("parallel", d, only=True)["passed"] is True


def test_chevron_at_the_crossing_is_hidden_and_fails():
    r = marked("parallel", fg(mk(["ht", "mb"], "parallel")))
    assert r["passed"] is False and "hidden by line" in r["message"]


def test_chevron_clear_of_the_crossing_passes():
    assert marked("parallel", fg(mk(["mt", "mb"], "parallel")))["passed"] is True


def test_hidden_group_does_not_hide_a_visible_other_group():
    d = fg(mk(["ht", "hb"], "parallel1"), mk(["mt", "mb"], "parallel2"))
    assert marked("parallel", d)["passed"] is True
    assert marked("parallel", d, count=1)["passed"] is False


def test_ticks_at_a_crossing_are_not_judged_hidden():
    assert marked("tick", fg(mk(["ht", "hb"], ticks=1)))["passed"] is True


def test_marks_on_a_detached_collinear_segment_are_not_on_the_run():
    defs = [pt("A", 0, 0), pt("B", 4, 0), seg("s1", "A", "B"), pt("C", 6, 0), pt("D", 10, 0), seg("s2", "C", "D"),
            pt("E", 0, 3), pt("F", 4, 3), seg("s3", "E", "F"),
            pt("m1", 7, 0), pt("m2", 8, 0), seg("far", "m1", "m2"),
            pt("n1", 1, 3), pt("n2", 2, 3), seg("up", "n1", "n2")]
    ops = [draw("s1"), draw("s2"), draw("s3"), mk(["far", "up"], "parallel")]
    d = fig(defs, ops)
    near = {"through": "A"}
    r = one("lines_marked", {"lines": [near, {"through": "E"}], "mark": "parallel"}, d)
    assert r["passed"] is False and "carries no parallel mark" in r["message"]
    # the detached segment is a run of its own and does carry the mark
    assert one("lines_marked", {"lines": [{"through": "C"}, {"through": "E"}], "mark": "parallel"}, d)["passed"] is True


def test_single_line_and_three_lines():
    d = fg(mk(["mt", "mb", "mtr"], "parallel"))
    assert one("lines_marked", {"lines": [TOP], "mark": "parallel"}, d)["passed"] is True
    assert one("lines_marked", {"lines": [TOP, BOT, T("P", "Q")], "mark": "parallel"}, d)["passed"] is True
    d2 = fg(mk(["mt", "mb"], "parallel"))
    assert one("lines_marked", {"lines": [TOP, BOT, T("P", "Q")], "mark": "parallel"}, d2)["passed"] is False


def test_unresolved_selector_and_no_ir():
    r = one("lines_marked", {"lines": [{"through": "nope"}], "mark": "any"}, fg())
    assert r["passed"] is False and r.get("resolution") == "unresolved"
    r = ct.structural_type("lines_marked").evaluate({"lines": [TOP], "mark": "any"}, None, None)
    assert r["passed"] is None and r["skipped"]


def test_selectors_resolve_through_variable_ids():
    defs = [dict(d) for d in DEFS]
    for d in defs:
        if d["id"] in ("P", "Q"):
            d["id"] = "__pydsl_" + d["id"]
    ops = [dict(o) for o in BASE_OPS]
    for o in ops:
        if o.get("p") in ("P", "Q"):
            o["p"] = "__pydsl_" + o["p"]
    d = fig(defs, ops + [mk(["mt", "mb"], "parallel")])
    r = one("lines_marked", {"lines": [TOP, BOT], "mark": "parallel"}, d,
            variable_ids={"P": "__pydsl_P", "Q": "__pydsl_Q"})
    assert r["passed"] is True, r


# --- right_angle_marked ------------------------------------------------------------------

RA_DEFS = [pt("A", 0, 2), pt("B", 6, 2), pt("C", 0, 0), pt("D", 6, 0), pt("E", 2, 3), pt("F", 2, -1),
           {"id": "top", "kind": "line_through", "p": "A", "q": "B"},
           {"id": "bot", "kind": "line_through", "p": "C", "q": "D"},
           {"id": "tr", "kind": "line_through", "p": "E", "q": "F"},
           pt("P", 2, 2), pt("Q", 2, 0), pt("R1", 3, 2), pt("R2", 2, 1), pt("S1", 3, 0), pt("S2", 2, -1),
           pt("W", 4, 0), pt("X", 3, 3)]
RA_OPS = [draw("top"), draw("bot"), draw("tr")]
TL, TM = {"through": "P", "not_through": "Q"}, {"through": "Q", "not_through": "P"}
TRV = {"direction": "vertical"}


def ra(ops, lines, **kw):
    return one("right_angle_marked", {"lines": lines, **kw}, fig(RA_DEFS, RA_OPS + ops))


def rmark(o, a, b):
    return {"kind": "mark_right_angles", "angles": [{"a": a, "o": o, "b": b}]}


def test_right_angle_present_either_arm_order():
    assert ra([rmark("P", "R1", "R2")], [TRV, TL])["passed"] is True
    assert ra([rmark("P", "R2", "R1")], [TL, TRV])["passed"] is True


def test_right_angle_missing_at_the_other_crossing():
    r = ra([rmark("P", "R1", "R2")], [TRV, TM])
    assert r["passed"] is False and "no right-angle mark" in r["message"]


def test_right_angle_absent():
    assert ra([rmark("P", "R1", "R2")], [TRV, TM], absent=True)["passed"] is True
    r = ra([rmark("P", "R1", "R2")], [TRV, TL], absent=True)
    assert r["passed"] is False and "must not" in r["message"]


def test_right_angle_wrong_vertex_or_arms_along_other_lines():
    assert ra([rmark("W", "R1", "R2")], [TRV, TL])["passed"] is False      # vertex off the crossing
    assert ra([rmark("P", "X", "R2")], [TRV, TL])["passed"] is False      # one arm off both lines
    assert ra([rmark("P", "R1", "B")], [TRV, TL])["passed"] is False      # both arms on the horizontal


def test_right_angle_lines_that_do_not_cross():
    r = ra([], [TL, TM])
    assert r["passed"] is False and "do not cross" in r["message"]


def test_right_angle_no_ir_skips():
    r = ct.structural_type("right_angle_marked").evaluate({"lines": [TRV, TL]}, None, None)
    assert r["passed"] is None


# --- load-time validation ----------------------------------------------------------------

def _load(ctype, args):
    return sc._validate_scenarios([{
        "id": "x", "prompt": "p", "structural_checks": [{"name": "c", "type": ctype, "args": args}]}])


@pytest.mark.parametrize("ctype,args", [
    ("lines_marked", {"lines": [TOP, BOT], "mark": "parallel"}),
    ("lines_marked", {"lines": ["l"], "mark": "tick", "count": 3, "only": True}),
    ("lines_marked", {"lines": ["l", "m"], "mark": "any", "only": False}),
    ("right_angle_marked", {"lines": ["t", "l"]}),
    ("right_angle_marked", {"lines": ["t", "l"], "absent": True}),
])
def test_valid_args_load(ctype, args):
    _load(ctype, args)


@pytest.mark.parametrize("ctype,args", [
    ("lines_marked", {"lines": ["l"]}),
    ("lines_marked", {"lines": ["l"], "mark": "arrow"}),
    ("lines_marked", {"lines": ["l"], "mark": "any", "count": 2}),
    ("lines_marked", {"lines": ["l"], "mark": "tick", "count": 0}),
    ("lines_marked", {"lines": ["l"], "mark": "tick", "count": True}),
    ("lines_marked", {"lines": ["l"], "mark": "tick", "count": 2.0}),
    ("lines_marked", {"lines": ["l"], "mark": "tick", "only": "yes"}),
    ("lines_marked", {"lines": [], "mark": "tick"}),
    ("lines_marked", {"lines": ["l", "l"], "mark": "tick"}),
    ("lines_marked", {"lines": ["l"], "mark": "tick", "extra": 1}),
    ("right_angle_marked", {"lines": ["t"]}),
    ("right_angle_marked", {"lines": ["a", "b", "c"]}),
    ("right_angle_marked", {"lines": ["t", "t"]}),
    ("right_angle_marked", {"lines": ["t", "l"], "absent": 1}),
    ("right_angle_marked", {"lines": ["t", "l"], "mark": "x"}),
])
def test_malformed_args_are_rejected(ctype, args):
    with pytest.raises(ValueError):
        _load(ctype, args)
