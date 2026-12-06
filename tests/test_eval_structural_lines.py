"""The drawn-line structural checks (evals/structural_lines.py) on small synthetic figures:
runs, selectors, joint binding, unresolved/ambiguous readings, and load-time validation."""
from __future__ import annotations

import pytest

from evals import check_types as ct
from evals import scenarios as sc
from evals.run import _run_structural_checks

LINE_TYPES = {"drawn_lines", "lines_parallel", "lines_perpendicular", "lines_crossed_by", "line_direction"}


def pt(i, x, y):
    return {"id": i, "kind": "point_fixed", "x": x, "y": y}


def seg(i, a, b):
    return {"id": i, "kind": "segment", "a": a, "b": b}


def line(i, a, b):
    return {"id": i, "kind": "line_through", "p": a, "q": b}


def draw(i):
    return {"kind": "draw", "obj": i}


def lab(i, t=None):
    return {"kind": "label_point", "p": i, "text": t}


def ft(t, x, y):
    return {"kind": "label_free_text", "text": t, "at": [x, y]}


def fig(defs, ops):
    return {"canvas": {}, "define": defs, "render": ops}


def L(P, Q):
    return {"through": P, "not_through": Q}


def T(P, Q):
    return {"through": [P, Q]}


BASE = [pt("A", 0, 2), pt("B", 6, 2), pt("C", 0, 0), pt("D", 6, 0), pt("E", 1, 3), pt("F", 5, -1),
        line("top", "A", "B"), line("bot", "C", "D"), line("tr", "E", "F"),
        {"id": "P", "kind": "point_intersection", "obj1": "top", "obj2": "tr"},
        {"id": "Q", "kind": "point_intersection", "obj1": "bot", "obj2": "tr"}]
BASE_OPS = [draw("top"), draw("bot"), draw("tr"), lab("P"), lab("Q")]

CORE = {
    "three_lines": ("drawn_lines", {"lines": [L("P", "Q"), L("Q", "P"), T("P", "Q")], "exact": True}),
    "parallel": ("lines_parallel", {"lines": [L("P", "Q"), L("Q", "P")]}),
    "transversal": ("lines_crossed_by", {"line": T("P", "Q"), "crosses": [L("P", "Q"), L("Q", "P")]}),
}


def run_all(checks, diagram, variable_ids=None):
    return _run_structural_checks(
        [{"name": n, "type": t, "args": a} for n, (t, a) in checks.items()],
        diagram, None, variable_ids=variable_ids)


def verdicts(checks, diagram):
    return {n: r["passed"] for n, r in run_all(checks, diagram).items()}


def one(ctype, args, diagram, variable_ids=None):
    (r,) = run_all({"c": (ctype, args)}, diagram, variable_ids).values()
    return r


ALL_PASS = {"three_lines": True, "parallel": True, "transversal": True}


def test_registry_and_validators_present():
    assert LINE_TYPES <= ct.structural_type_names()
    for n in LINE_TYPES:
        assert ct.structural_type(n).validate_args is not None


def test_baseline_passes():
    assert verdicts(CORE, fig(BASE, BASE_OPS)) == ALL_PASS


def test_duplicate_drawn_line_is_one_run():
    d = fig(BASE + [seg("s", "A", "B")], BASE_OPS + [draw("s")])
    assert verdicts(CORE, d) == ALL_PASS


def test_detached_collinear_segment_is_a_second_run_so_exact_fails():
    d = fig(BASE + [pt("G", 7, -3), pt("H", 8, -4), seg("far", "G", "H")], BASE_OPS + [draw("far")])
    v = verdicts(CORE, d)
    assert v["three_lines"] is False
    r = run_all(CORE, d)["three_lines"]
    assert "resolution" not in r and "expected exactly 3" in r["message"]


def test_transversal_drawn_only_as_segment_pq_is_not_a_cut():
    d = fig(BASE + [seg("pq", "P", "Q")], [draw("top"), draw("bot"), draw("pq"), lab("P"), lab("Q")])
    v = verdicts(CORE, d)
    assert v["transversal"] is False and v["parallel"] is True


def test_top_line_that_stops_at_p_is_not_crossed():
    d = fig(BASE + [seg("stub", "A", "P")], [draw("stub"), draw("bot"), draw("tr"), lab("P"), lab("Q")])
    assert verdicts(CORE, d)["transversal"] is False


def test_transversal_parallel_to_a_line_fails():
    defs = [pt("A", 0, 2), pt("B", 6, 2), pt("C", 0, 0), pt("D", 6, 0), pt("E", 0, 1), pt("F", 6, 1),
            line("top", "A", "B"), line("bot", "C", "D"), line("tr", "E", "F"),
            pt("P", 1, 2), pt("Q", 5, 0)]
    d = fig(defs, [draw("top"), draw("bot"), draw("tr")])
    r = one("lines_crossed_by", {"line": {"direction": "horizontal", "not_through": "P"},
                                 "crosses": [L("P", "Q")]}, d)
    assert r["passed"] is not True


def test_clutter_line_fails_only_exact():
    d = fig(BASE + [pt("G", -1, 1.5), pt("H", 7, 1.5), line("cl", "G", "H")], BASE_OPS + [draw("cl")])
    assert verdicts(CORE, d) == {"three_lines": False, "parallel": True, "transversal": True}


def test_clutter_line_through_p_makes_not_through_selector_ambiguous():
    d = fig(BASE + [pt("G", -1, 0.5), line("cl", "G", "P")], BASE_OPS + [draw("cl")])
    res = run_all(CORE, d)
    for n in ("three_lines", "parallel", "transversal"):
        assert res[n]["passed"] is False
    assert res["parallel"]["resolution"] == "ambiguous"


NAMES = {"names": ("drawn_lines", {"lines": [
    {"name": "m", "through": "P", "not_through": "Q"},
    {"name": "n", "through": "Q", "not_through": "P"},
    {"name": "t", "through": ["P", "Q"]}]})}


def test_names_read_from_point_labels_and_free_text():
    d = fig(BASE, BASE_OPS + [lab("B", "m"), lab("D", "n"), lab("E", "t")])
    assert verdicts(NAMES, d) == {"names": True}
    d = fig(BASE, BASE_OPS + [ft("m", 3.2, 2.3), ft("n", 3.0, 0.3), ft("t", 1.2, 2.8)])
    assert verdicts(NAMES, d) == {"names": True}


def test_names_from_a_segment_label():
    d = fig(BASE, BASE_OPS + [{"kind": "label_segment", "seg": "top", "text": "m"},
                              {"kind": "label_segment", "seg": "bot", "text": "n"},
                              {"kind": "label_segment", "seg": "tr", "text": "t"}])
    assert verdicts(NAMES, d) == {"names": True}


def test_two_names_on_one_run_is_unresolved():
    d = fig(BASE, BASE_OPS + [lab("B", "m"), lab("A", "n"), lab("E", "t")])
    r = run_all(NAMES, d)["names"]
    assert r["passed"] is False and r["resolution"] == "unresolved"


def test_missing_name_is_unresolved():
    d = fig(BASE, BASE_OPS + [lab("B", "m"), lab("E", "t")])
    r = run_all(NAMES, d)["names"]
    assert r["passed"] is False and r["resolution"] == "unresolved"


def test_pure_name_selectors_that_a_free_text_cannot_tell_apart_are_ambiguous():
    # both texts sit midway between the two parallel lines, clear of the transversal
    # (a far undrawn point widens the figure, so the reach of a free text is wide enough)
    d = fig(BASE + [pt("Z", 0, -8)], BASE_OPS + [ft("m", 0.5, 1.0), ft("n", 0.5, 0.9)])
    r = one("lines_parallel", {"lines": ["m", "n"]}, d)
    assert r["passed"] is False and r["resolution"] == "ambiguous"


H = [pt("a1", 0, 2), pt("a2", 6, 2), pt("b1", 0, 1), pt("b2", 6, 1), pt("c1", 0, 0), pt("c2", 6, 0),
     pt("v1", 3, 3), pt("v2", 3, -1),
     line("l", "a1", "a2"), line("m", "b1", "b2"), line("n", "c1", "c2"), line("t", "v1", "v2")]
H_OPS = [draw("l"), draw("m"), draw("n"), draw("t")]
HORIZ = {"direction": "horizontal"}
VERT = {"direction": "vertical"}


def test_three_horizontals_one_vertical():
    d = fig(H, H_OPS)
    checks = {
        "set": ("drawn_lines", {"lines": [HORIZ] * 3 + [VERT], "exact": True}),
        "cut": ("lines_crossed_by", {"line": VERT, "crosses": [HORIZ] * 3}),
        "ordered": ("lines_crossed_by", {"line": VERT, "crosses": [HORIZ] * 3, "in_order": True}),
        "which": ("lines_perpendicular", {"lines": [VERT, HORIZ]}),
        "lone": ("lines_perpendicular", {"lines": [VERT, {"direction": "horizontal", "through": ["a1", "a2"]}]}),
    }
    res = run_all(checks, d)
    assert [res[n]["passed"] for n in ("set", "cut", "ordered", "lone")] == [True] * 4
    # a lone horizontal among three is ambiguous, never a guessed pass
    assert res["which"]["passed"] is False and res["which"]["resolution"] == "ambiguous"


def test_too_few_horizontals_are_unresolved():
    d = fig(H[:8] + H[8:10] + [H[11]], [draw("l"), draw("m"), draw("t")])
    r = one("drawn_lines", {"lines": [HORIZ] * 3}, d)
    assert r["passed"] is False and r["resolution"] == "unresolved"


def test_in_order_detects_the_wrong_order():
    d = fig(H, H_OPS)
    r = one("lines_crossed_by", {"line": VERT, "crosses": [
        {"through": "a1"}, {"through": "c1"}, {"through": "b1"}], "in_order": True}, d)
    assert r["passed"] is False and "order" in r["message"]
    r = one("lines_crossed_by", {"line": VERT, "crosses": [
        {"through": "c1"}, {"through": "b1"}, {"through": "a1"}], "in_order": True}, d)
    assert r["passed"] is True


def _tilted(dy):
    return fig([pt("a", 0, 0), pt("b", 10, dy), line("l", "a", "b")], [draw("l")])


def test_line_direction_tilt_threshold():
    # atan(1/10) = 5.7 degrees, atan(0.25/10) = 1.4 degrees
    assert one("line_direction", {"line": "l", "direction": "horizontal"}, _tilted(1.0))["passed"] is not True
    bad = one("line_direction", {"line": {"through": ["a", "b"]}, "direction": "horizontal"}, _tilted(1.0))
    ok = one("line_direction", {"line": {"through": ["a", "b"]}, "direction": "horizontal"}, _tilted(0.25))
    assert bad["passed"] is False and "5.7" in bad["message"]
    assert ok["passed"] is True
    loose = one("line_direction", {"line": {"through": ["a", "b"]}, "direction": "horizontal",
                                   "max_tilt_deg": 6}, _tilted(1.0))
    assert loose["passed"] is True


def test_variable_ids_resolve_point_names_in_selectors():
    # opaque ids, no label: only the script's variable names find the points
    defs = [dict(d, id=f"__pydsl_{d['id']}") if d["kind"] != "point_intersection" else
            {**d, "id": f"__pydsl_{d['id']}", "obj1": f"__pydsl_{d['obj1']}", "obj2": f"__pydsl_{d['obj2']}"}
            for d in BASE]
    for d in defs:
        for k in ("p", "q"):
            if k in d:
                d[k] = f"__pydsl_{d[k]}"
    ops = [draw("__pydsl_top"), draw("__pydsl_bot"), draw("__pydsl_tr")]
    d = fig(defs, ops)
    vids = {"P": "__pydsl_P", "Q": "__pydsl_Q"}
    assert one("lines_parallel", {"lines": [L("P", "Q"), L("Q", "P")]}, d)["passed"] is not True
    r = one("lines_parallel", {"lines": [L("P", "Q"), L("Q", "P")]}, d, variable_ids=vids)
    assert r["passed"] is True and r["resolved_names"] == {"P": "__pydsl_P", "Q": "__pydsl_Q"}


def test_unknown_point_is_unresolved_and_two_names_for_one_point_are_ambiguous():
    d = fig(BASE, BASE_OPS)
    r = one("drawn_lines", {"lines": [{"through": "Zed"}]}, d)
    assert r["passed"] is False and r["resolution"] == "unresolved"
    r = one("drawn_lines", {"lines": [{"through": ["P", "P2"]}]}, fig(BASE + [lab("A", "P2")], BASE_OPS))
    assert r["passed"] is False


def test_no_authored_ir_is_a_skip():
    r = one("lines_parallel", {"lines": ["m", "n"]}, None)
    assert r["passed"] is None and r["skipped"]


def test_a_figure_that_does_not_compile_is_a_failed_check():
    r = one("drawn_lines", {"lines": [{"direction": "horizontal"}]},
            fig([seg("s", "nope", "nada")], [draw("s")]))
    assert r["passed"] is False


# --- load-time validation ---------------------------------------------------------------

def _load(ctype, args):
    return sc._validate_scenarios([{
        "id": "x", "prompt": "p",
        "structural_checks": [{"name": "c", "type": ctype, "args": args}],
    }])


@pytest.mark.parametrize("ctype,args", [
    ("drawn_lines", {"lines": ["m", {"direction": "vertical"}], "exact": True}),
    ("drawn_lines", {"lines": [{"direction": "horizontal"}] * 3}),
    ("lines_parallel", {"lines": [L("P", "Q"), L("Q", "P")]}),
    ("lines_perpendicular", {"lines": ["t", "l"]}),
    ("lines_crossed_by", {"line": T("P", "Q"), "crosses": [L("P", "Q")], "in_order": False}),
    ("line_direction", {"line": "l", "direction": "vertical", "max_tilt_deg": 3}),
])
def test_valid_args_load(ctype, args):
    _load(ctype, args)


@pytest.mark.parametrize("ctype,args", [
    ("drawn_lines", {"lines": ["m"], "extra": 1}),
    ("drawn_lines", {"lines": []}),
    ("drawn_lines", {"lines": [{"colour": "red"}]}),
    ("drawn_lines", {"lines": [{}]}),
    ("drawn_lines", {"lines": [{"through": ["A", "B", "C"]}]}),
    ("drawn_lines", {"lines": [{"through": ["A", "A"]}]}),
    ("drawn_lines", {"lines": [{"through": "A", "not_through": "A"}]}),
    ("drawn_lines", {"lines": [{"direction": "diagonal"}]}),
    ("drawn_lines", {"lines": ["m", "m"]}),
    ("drawn_lines", {"lines": ["m"], "exact": "yes"}),
    ("lines_parallel", {"lines": ["m"]}),
    ("lines_perpendicular", {"lines": ["a", "b", "c"]}),
    ("lines_perpendicular", {"lines": [T("P", "Q"), T("P", "Q")]}),
    ("lines_perpendicular", {"lines": [{"direction": "vertical"}, {"direction": "vertical"}]}),
    ("lines_crossed_by", {"line": "t", "crosses": ["t"]}),
    ("lines_crossed_by", {"line": "t", "crosses": []}),
    ("lines_crossed_by", {"crosses": ["l"]}),
    ("lines_crossed_by", {"line": "t", "crosses": ["l"], "in_order": 1}),
    ("line_direction", {"line": "l", "direction": "slanted"}),
    ("line_direction", {"line": "l", "direction": "vertical", "max_tilt_deg": True}),
    ("line_direction", {"line": "l", "direction": "vertical", "max_tilt_deg": 60}),
    ("line_direction", {"direction": "vertical"}),
])
def test_malformed_args_are_rejected(ctype, args):
    with pytest.raises(ValueError):
        _load(ctype, args)


# --- review follow-ups -------------------------------------------------------------------

import subprocess
import sys


@pytest.mark.parametrize("module", ["evals.structural_drawing", "evals.structural_lines", "evals.check_types"])
def test_each_module_imports_first_in_a_fresh_process(module):
    code = f"import {module}; from evals import check_types as ct; assert 'drawn_lines' in ct.structural_type_names() and 'dashed' in ct.structural_type_names()"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr


TT = {"names": ("drawn_lines", {"lines": [{"name": "p"}, {"name": "q"}, {"name": "r", "through": ["P", "Q"]}]})}


def test_tt_names_do_not_tie_p_to_the_upper_line():
    top_is_p = fig(BASE, BASE_OPS + [lab("B", "p"), lab("D", "q"), lab("E", "r")])
    top_is_q = fig(BASE, BASE_OPS + [lab("B", "q"), lab("D", "p"), lab("E", "r")])
    assert verdicts(TT, top_is_p) == {"names": True}
    assert verdicts(TT, top_is_q) == {"names": True}


def _a25_free_text():
    return fig(H, H_OPS + [ft("l", 5, 2.3), ft("m", 5, 1.3), ft("n", 5, 0.3), ft("t", 3.3, 3.0)])


def test_free_text_names_bind_to_the_nearest_line_when_clearly_nearer():
    d = _a25_free_text()
    res = run_all({
        "lines": ("drawn_lines", {"lines": ["l", "m", "n", "t"], "exact": True}),
        "l_horizontal": ("line_direction", {"line": "l", "direction": "horizontal"}),
        "t_vertical": ("line_direction", {"line": "t", "direction": "vertical"}),
        "par": ("lines_parallel", {"lines": ["l", "m"]}),
        "perp": ("lines_perpendicular", {"lines": ["t", "l"]}),
        "cut": ("lines_crossed_by", {"line": "t", "crosses": ["l", "m", "n"], "in_order": True}),
    }, d)
    assert {n: r["passed"] for n, r in res.items()} == {n: True for n in res}, res


def test_free_text_between_two_lines_is_not_misbound():
    # q is 0.304 from the transversal and 0.4 from its own line: not 2x nearer, so a lone
    # selector stays ambiguous, while the joint reading with p and r resolves it
    d = fig(BASE, BASE_OPS + [ft("p", 0.5, 2.3), ft("r", 1.2, 2.8), ft("q", 4.03, 0.4)])
    assert verdicts(TT, d) == {"names": True}
    r = one("drawn_lines", {"lines": ["q"]}, d)
    assert r["passed"] is False and r["resolution"] == "ambiguous"


def test_label_on_an_undrawn_helper_segment_names_the_drawn_line():
    d = fig(BASE + [seg("hs", "A", "B")], BASE_OPS + [{"kind": "label_segment", "seg": "hs", "text": "m"}])
    r = one("drawn_lines", {"lines": [{"name": "m", "through": "A"}, {"through": "C"}]}, d)
    assert r["passed"] is True, r
    # an undrawn helper that lies on no drawn line names nothing
    d = fig(BASE + [pt("G", 0, 5), pt("H", 6, 5), seg("hs", "G", "H")],
            BASE_OPS + [{"kind": "label_segment", "seg": "hs", "text": "m"}])
    assert one("drawn_lines", {"lines": [{"name": "m"}]}, d)["resolution"] == "unresolved"


@pytest.mark.parametrize("written", ["\\ell", "$\\ell$", "ℓ", "line l", "Line l"])
def test_ell_and_line_prefix_read_as_the_line_name(written):
    d = fig(H, H_OPS + [ft(written, 5, 2.3)])
    assert one("drawn_lines", {"lines": [{"name": "l"}]}, d)["passed"] is True
    assert one("line_direction", {"line": "l", "direction": "horizontal"}, d)["passed"] is True


def test_a_name_that_merely_starts_with_line_is_not_stripped():
    d = fig(H, H_OPS + [ft("linel", 5, 2.3)])
    assert one("drawn_lines", {"lines": [{"name": "l"}]}, d)["passed"] is False


def test_ray_transversal_and_ray_pair_lines():
    defs = [pt("A", 0, 2), pt("B", 6, 2), pt("C", 0, 0), pt("D", 6, 0), pt("E", 1, 3), pt("F", 5, -1),
            {"id": "top", "kind": "ray", "a": "A", "b": "B"}, line("bot", "C", "D"),
            {"id": "r1", "kind": "ray", "a": "F", "b": "E"},
            {"id": "r2", "kind": "ray", "a": "E", "b": "F"},
            {"id": "P", "kind": "point_intersection", "obj1": "top", "obj2": "r1"},
            {"id": "Q", "kind": "point_intersection", "obj1": "bot", "obj2": "r1"}]
    d = fig(defs, [draw("top"), draw("bot"), draw("r1"), draw("r2"), lab("P"), lab("Q")])
    assert verdicts(CORE, d) == ALL_PASS


def test_polygon_sides_are_runs():
    defs = [pt("A", 0, 0), pt("B", 4, 0), pt("C", 0, 3), {"id": "t", "kind": "triangle", "a": "A", "b": "B", "c": "C"}]
    d = fig(defs, [draw("t")])
    res = run_all({
        "three": ("drawn_lines", {"lines": [{"through": ["A", "B"]}, {"through": ["A", "C"]}, {"through": ["B", "C"]}],
                                  "exact": True}),
        "perp": ("lines_perpendicular", {"lines": [{"through": ["A", "B"]}, {"through": ["A", "C"]}]}),
        "not_perp": ("lines_perpendicular", {"lines": [{"through": ["A", "B"]}, {"through": ["B", "C"]}]}),
    }, d)
    assert [res[n]["passed"] for n in ("three", "perp", "not_perp")] == [True, True, False]
    assert "not 90" in res["not_perp"]["message"] and "deg" in res["not_perp"]["message"]


def test_line_direction_vertical_and_boundary():
    d = fig([pt("a", 0, 0), pt("b", 0.0, 10), line("l", "a", "b")], [draw("l")])
    assert one("line_direction", {"line": {"through": "a"}, "direction": "vertical"}, d)["passed"] is True
    assert one("line_direction", {"line": {"through": "a"}, "direction": "horizontal"}, d)["passed"] is False
    # tilt just inside / outside the default 2 degrees (tan 1.9 = 0.3317, tan 2.1 = 0.3667 over 10)
    ins = fig([pt("a", 0, 0), pt("b", 10, 0.3317), line("l", "a", "b")], [draw("l")])
    out = fig([pt("a", 0, 0), pt("b", 10, 0.3667), line("l", "a", "b")], [draw("l")])
    assert one("line_direction", {"line": {"through": "a"}, "direction": "horizontal"}, ins)["passed"] is True
    assert one("line_direction", {"line": {"through": "a"}, "direction": "horizontal"}, out)["passed"] is False
    assert one("line_direction", {"line": {"through": "a"}, "direction": "horizontal",
                                  "max_tilt_deg": 2.2}, out)["passed"] is True


def test_through_pair_order_and_not_through_in_one_selector():
    d = fig(BASE, BASE_OPS)
    for sel in ({"through": ["P", "Q"]}, {"through": ["Q", "P"]}, {"through": ["Q", "P"], "not_through": "A"},
                {"through": ["P", "Q"], "not_through": "B"}):
        assert one("drawn_lines", {"lines": [sel]}, d)["passed"] is True, sel
    # E is on the transversal line, so a not_through E excludes it
    assert one("drawn_lines", {"lines": [{"through": ["P", "Q"], "not_through": "E"}]}, d)["resolution"] == "unresolved"


def test_messages_show_the_scenario_names_not_opaque_ids():
    defs = [dict(d, id=f"__pydsl_{d['id']}") for d in BASE if d["kind"] == "point_fixed"]
    defs += [dict(line(n, a, b), id=f"__pydsl_{n}", p=f"__pydsl_{a}", q=f"__pydsl_{b}")
             for n, a, b in (("top", "A", "B"), ("bot", "C", "D"), ("tr", "E", "F"))]
    defs += [{"id": "__pydsl_P", "kind": "point_intersection", "obj1": "__pydsl_top", "obj2": "__pydsl_tr"},
             {"id": "__pydsl_Q", "kind": "point_intersection", "obj1": "__pydsl_bot", "obj2": "__pydsl_tr"}]
    ops = [draw("__pydsl_top"), draw("__pydsl_bot"), draw("__pydsl_tr")]
    vids = {"P": "__pydsl_P", "Q": "__pydsl_Q"}
    extra = fig(defs + [dict(line("__pydsl_cl", "A", "E"), p="__pydsl_A", q="__pydsl_E")], ops + [draw("__pydsl_cl")])
    r = one("drawn_lines", {"lines": [L("P", "Q"), L("Q", "P"), T("P", "Q")], "exact": True}, extra, vids)
    assert r["passed"] is False and "expected exactly 3" in r["message"]
    assert "through P, Q" in r["message"] and "not through Q" in r["message"]
    assert "__pydsl" not in r["message"]
