"""The drawing-reading structural eval checks (evals/structural_drawing.py) and grid_point_at,
on small synthetic figures: pass on a correct one, fail on a wrong one, skip where specified,
resolve names through labels when the ids are opaque, and reject malformed args at load."""
from __future__ import annotations

import pytest

from evals import check_types as ct
from evals import scenarios as sc
from evals.gate import collect_check_outcomes
from evals.run import _run_structural_checks
from evals.sympy_checks import _validate_properties_sympy

NEW_TYPES = {
    "dashed", "shaded", "concentric_circles", "line_name", "mark_group", "polygon_drawn",
    "object_exists", "length_ratios", "object_count", "on_drawn_circle", "tangent_to_drawn_circle",
}


def pt(i, x, y):
    return {"id": i, "kind": "point_fixed", "x": x, "y": y}


def draw(obj, style=None):
    return {"kind": "draw", "obj": obj, **({"style": style} if style else {})}


def label(p, text=None):
    return {"kind": "label_point", "p": p, "text": text or p}


def triangle_figure(**extra):
    """Right triangle A(0,0) B(4,0) C(0,3), drawn as a triangle def, with labels."""
    d = {
        "define": [pt("A", 0, 0), pt("B", 4, 0), pt("C", 0, 3),
                   {"id": "t", "kind": "triangle", "a": "A", "b": "B", "c": "C"}],
        "render": [draw("t"), label("A"), label("B"), label("C")],
        "checks": [],
    }
    d["define"] += extra.pop("define", [])
    d["render"] += extra.pop("render", [])
    d.update(extra)
    return d


def run(ctype, args, diagram, variable_ids=None):
    (result,) = _run_structural_checks(
        [{"name": "c", "type": ctype, "args": args}], diagram, None, variable_ids=variable_ids
    ).values()
    return result


def opaque(diagram):
    """The same figure with every def id replaced by ``__pydsl_pt_N`` (the name stays only as
    its point label), the way python_full authors it."""
    ids = {d["id"]: f"__pydsl_pt_{n}" for n, d in enumerate(diagram["define"])}

    def walk(o):
        if isinstance(o, dict):
            return {k: (v if k in ("text", "kind") else walk(v)) for k, v in o.items()}
        if isinstance(o, list):
            return [walk(x) for x in o]
        return ids.get(o, o) if isinstance(o, str) else o

    return walk(diagram)


def test_registry_has_the_new_types():
    assert NEW_TYPES <= ct.structural_type_names()
    assert ct.property_type("grid_point_at").dimension == 0
    for name in NEW_TYPES:
        assert ct.structural_type(name).validate_args is not None


# --- dashed -------------------------------------------------------------------------------

def test_dashed_passes_on_dashed_segment_and_fails_on_solid():
    d = triangle_figure(
        define=[{"id": "s", "kind": "segment", "a": "A", "b": "C"}], render=[draw("s", "dashed_segment")]
    )
    assert run("dashed", {"points": ["A", "C"]}, d)["passed"] is True
    assert run("dashed", {"points": ["A", "B"]}, d)["passed"] is False  # drawn solid


def test_dashed_by_style_property_and_piecewise():
    d = triangle_figure(
        define=[{"id": "m", "kind": "point_fixed", "x": 2, "y": 0},
                {"id": "s1", "kind": "segment", "a": "A", "b": "m"},
                {"id": "s2", "kind": "segment", "a": "m", "b": "B"}],
        render=[draw("s1", "s_a"), draw("s2", "s_a")],
        styles={"s_a": {"dashed": True}},
    )
    assert run("dashed", {"points": ["A", "B"]}, d)["passed"] is True


def test_dashed_fails_on_unknown_point_and_skips_without_ir():
    assert "'Q'" in run("dashed", {"points": ["A", "Q"]}, triangle_figure())["message"]
    assert run("dashed", {"points": ["A", "Q"]}, triangle_figure())["resolution"] == "unresolved"
    assert run("dashed", {"points": ["A", "B"]}, None)["passed"] is None


# --- shaded -------------------------------------------------------------------------------

def test_shaded_any_order_and_exact_corners():
    d = triangle_figure(render=[{"kind": "fill", "obj": "t", "opacity": 0.3}])
    assert run("shaded", {"points": ["C", "A", "B"]}, d)["passed"] is True
    quad = triangle_figure(define=[pt("D", 4, 3)])
    assert run("shaded", {"points": ["A", "B", "C"]}, quad)["passed"] is False  # no fill at all
    d2 = triangle_figure(render=[{"kind": "fill", "obj": "t"}], define=[pt("D", 4, 3)])
    assert run("shaded", {"points": ["A", "B", "D"]}, d2)["passed"] is False  # another polygon


# --- concentric circles -------------------------------------------------------------------

def circles(*radii, center="A"):
    return triangle_figure(
        define=[{"id": f"k{n}", "kind": "circle_center_radius", "center": center, "radius": r}
                for n, r in enumerate(radii)],
        render=[draw(f"k{n}") for n in range(len(radii))],
    )


def test_concentric_circles():
    assert run("concentric_circles", {"center": "A", "count": 2}, circles(1, 2))["passed"] is True
    assert run("concentric_circles", {"center": "A", "count": 2}, circles(1, 1))["passed"] is False
    assert run("concentric_circles", {"center": "B", "count": 2}, circles(1, 2))["passed"] is False
    assert run("concentric_circles", {"center": "A", "count": 2}, None)["passed"] is None


# --- line_name ----------------------------------------------------------------------------

def test_line_name_near_and_far():
    near = triangle_figure(render=[{"kind": "label_free_text", "text": "$m$", "at": [2, -0.3]}])
    far = triangle_figure(render=[{"kind": "label_free_text", "text": "m", "at": [30, 30]}])
    assert run("line_name", {"points": ["A", "B"], "name": "m"}, near)["passed"] is True
    assert run("line_name", {"points": ["A", "B"], "name": "m"}, far)["passed"] is False
    assert run("line_name", {"points": ["A", "B"], "name": "q"}, near)["passed"] is False  # other text


# --- mark_group ---------------------------------------------------------------------------

def marked():
    return triangle_figure(
        define=[{"id": "ab", "kind": "segment", "a": "A", "b": "B"},
                {"id": "ac", "kind": "segment", "a": "A", "b": "C"},
                {"id": "bc", "kind": "segment", "a": "B", "b": "C"}],
        render=[{"kind": "mark_segments", "segs": ["ab", "ac"], "group": "tick1"},
                {"kind": "mark_segments", "segs": ["bc"], "group": "tick2"},
                {"kind": "mark_segments", "segs": ["ab", "bc"], "group": "parallel1"},
                {"kind": "mark_angles", "group": "arc2",
                 "angles": [{"a": "B", "o": "A", "b": "C"}, {"a": "A", "o": "B", "b": "C"}]}],
    )


def test_mark_group_tick_parallel_angle():
    d = marked()
    assert run("mark_group", {"mark": "tick", "members": [["A", "B"], ["C", "A"]]}, d)["passed"] is True
    assert run("mark_group", {"mark": "tick", "members": [["A", "B"], ["B", "C"]]}, d)["passed"] is False
    assert run("mark_group", {"mark": "tick", "members": [["A", "C"], ["B", "C"]]}, d)["passed"] is False
    assert run("mark_group", {"mark": "parallel", "members": [["A", "B"], ["B", "C"]]}, d)["passed"] is True
    assert run("mark_group", {"mark": "parallel", "members": [["A", "C"], ["B", "C"]]}, d)["passed"] is False
    assert run("mark_group", {"mark": "angle", "members": [["B", "A", "C"], ["A", "B", "C"]]}, d)["passed"] is True
    assert run("mark_group", {"mark": "angle", "members": [["B", "A", "C"], ["A", "C", "B"]]}, d)["passed"] is False
    one = run("mark_group", {"mark": "tick", "members": [["B", "C"]]}, d)
    assert one["passed"] is True  # a single member passes with any mark


def test_mark_group_angle_sides_and_arm_points_along_a_ray():
    d = marked()
    ok = {"mark": "angle", "members": [["B", "A", "C"]], "sides": ["interior"]}
    assert run("mark_group", ok, d)["passed"] is True
    assert run("mark_group", {**ok, "sides": ["reflex"]}, d)["passed"] is False
    far = triangle_figure(define=[pt("E", 8, 0)])  # E lies along the ray A->B
    far["define"] += marked()["define"][4:]
    far["render"] += marked()["render"][4:]
    assert run("mark_group", {"mark": "angle", "members": [["E", "A", "C"]]}, far)["passed"] is True


# --- polygon_drawn ------------------------------------------------------------------------

def test_polygon_drawn_by_def_by_segments_and_missing_side():
    assert run("polygon_drawn", {"points": ["A", "B", "C"]}, triangle_figure())["passed"] is True
    segs = {
        "define": [pt("A", 0, 0), pt("B", 4, 0), pt("C", 0, 3)]
        + [{"id": f"s{n}", "kind": "segment", "a": a, "b": b} for n, (a, b) in enumerate([("A", "B"), ("B", "C")])],
        "render": [draw("s0"), draw("s1"), label("A"), label("B"), label("C")], "checks": [],
    }
    res = run("polygon_drawn", {"points": ["A", "B", "C"]}, segs)
    assert res["passed"] is False and "CA" in res["message"]


# --- object_exists ------------------------------------------------------------------------

def test_object_exists_segment_circle_and_kind_not_enforced():
    d = circles(5)  # circle about A radius 5 passes through B? |AB| = 4: no; through none
    assert run("object_exists", {"object": "segment", "points": ["A", "B"]}, d)["passed"] is True
    assert run("object_exists", {"object": "ray", "points": ["A", "B"]}, d)["passed"] is True
    assert run("object_exists", {"object": "circle", "points": ["A"]}, d)["passed"] is True
    assert run("object_exists", {"object": "circle", "points": ["A", "B"]}, d)["passed"] is False
    assert run("object_exists", {"object": "circle", "points": ["A", "B"]}, circles(4))["passed"] is True
    assert run("object_exists", {"object": "circle", "points": ["B"]}, circles(4))["passed"] is False
    gone = triangle_figure()
    gone["define"][3] = {"id": "t", "kind": "segment", "a": "A", "b": "B"}
    assert run("object_exists", {"object": "segment", "points": ["A", "C"]}, gone)["passed"] is False


# --- length_ratios ------------------------------------------------------------------------

def test_length_ratios_scale_free_and_names_the_stray():
    args = {"segments": [["A", "B"], ["A", "C"], ["B", "C"]], "values": [4, 3, 5]}
    assert run("length_ratios", args, triangle_figure())["passed"] is True
    args2 = {"segments": [["A", "B"], ["A", "C"], ["B", "C"]], "values": [8, 6, 10]}
    assert run("length_ratios", args2, triangle_figure())["passed"] is True  # any common scale
    bad = {"segments": [["A", "B"], ["A", "C"], ["B", "C"]], "values": [4, 3, 9]}
    res = run("length_ratios", bad, triangle_figure())
    assert res["passed"] is False and "BC" in res["message"]
    assert run("length_ratios", {"segments": [["A", "B"], ["A", "C"]], "values": [4, 3]}, None)["passed"] is None


# --- object_count -------------------------------------------------------------------------

def test_object_count_extras_omissions_and_runs_counted_once():
    assert run("object_count", {"circle": [0, 0], "straight": [3, 3]}, triangle_figure())["passed"] is True
    extra = run("object_count", {"circle": [0, 0], "straight": [3, 3]}, circles(1))
    assert extra["passed"] is False and "circle: 1 drawn, at most 0" in extra["message"]
    miss = run("object_count", {"circle": [1, 1], "straight": [3, 3]}, triangle_figure())
    assert miss["passed"] is False and "at least 1" in miss["message"]
    pieces = {
        "define": [pt("A", 0, 0), pt("M", 2, 0), pt("B", 4, 0),
                   {"id": "s1", "kind": "segment", "a": "A", "b": "M"},
                   {"id": "s2", "kind": "segment", "a": "M", "b": "B"}],
        "render": [draw("s1"), draw("s2")], "checks": [],
    }
    assert run("object_count", {"circle": [0, 0], "straight": [1, 2]}, pieces)["passed"] is True
    hidden = {**pieces, "render": [draw("s1")]}  # s2 defined, never drawn: not counted
    assert run("object_count", {"circle": [0, 0], "straight": [1, 1]}, hidden)["passed"] is True


# --- names ----------------------------------------------------------------------------------

@pytest.mark.parametrize("ctype,args", [
    ("polygon_drawn", {"points": ["A", "B", "C"]}),
    ("object_exists", {"object": "segment", "points": ["B", "C"]}),
    ("length_ratios", {"segments": [["A", "B"], ["A", "C"]], "values": [4, 3]}),
])
def test_names_resolve_through_labels_when_ids_are_opaque(ctype, args):
    d = opaque(triangle_figure())
    assert "A" not in {x["id"] for x in d["define"]}
    assert run(ctype, args, d)["passed"] is True


def test_names_resolve_through_variable_ids_and_report_the_resolution():
    d = opaque(triangle_figure())
    d["render"] = [op for op in d["render"] if op["kind"] != "label_point"]  # no labels at all
    args = {"points": ["A", "B", "C"]}
    res = run("polygon_drawn", args, d)
    assert res["passed"] is False and res["resolution"] == "unresolved"
    ids = {"A": "__pydsl_pt_0", "B": "__pydsl_pt_1", "C": "__pydsl_pt_2"}
    res = run("polygon_drawn", args, d, variable_ids=ids)
    assert res["passed"] is True and res["resolved_names"] == ids


def test_ambiguous_name_is_reported_and_gates_apart_from_a_geometry_failure():
    d = triangle_figure()
    d["render"].append(label("C", "A"))  # a second point labelled A, and A's own id is also "A"
    res = run("polygon_drawn", {"points": ["A", "B", "C"]}, d)
    assert res["passed"] is False and res["resolution"] == "ambiguous"
    failures, _, _ = collect_check_outcomes({"structural_checks": {"x": res}})
    assert failures == ["structural:x:ambiguous"]
    geometry = run("dashed", {"points": ["A", "B"]}, triangle_figure())
    failures, _, _ = collect_check_outcomes({"structural_checks": {"x": geometry}})
    assert failures == ["structural:x"]


def test_skip_is_a_soft_pass_not_a_failure():
    res = run("dashed", {"points": ["A", "B"]}, None)
    failures, skipped, _ = collect_check_outcomes({"structural_checks": {"x": res}})
    assert failures == [] and skipped == ["structural:x"]


# --- load-time validation -------------------------------------------------------------------

@pytest.mark.parametrize("ctype,args", [
    ("dashed", {"points": ["A"]}),
    ("dashed", {"points": ["A", "B"], "object": "arc"}),
    ("dashed", {"points": ["A", "B"], "bogus": 1}),
    ("shaded", {"points": ["A", "B"]}),
    ("concentric_circles", {"center": "O", "count": 1}),
    ("concentric_circles", {"center": "", "count": 2}),
    ("line_name", {"points": ["A", "B"], "name": " "}),
    ("mark_group", {"mark": "dot", "members": [["A", "B"]]}),
    ("mark_group", {"mark": "angle", "members": [["A", "B"]]}),
    ("mark_group", {"mark": "tick", "members": [["A", "B"]], "sides": ["interior"]}),
    ("mark_group", {"mark": "angle", "members": [["A", "B", "C"]], "sides": ["exterior"]}),
    ("polygon_drawn", {"points": ["A", "B"]}),
    ("object_exists", {"object": "arc", "points": ["A", "B"]}),
    ("object_exists", {"object": "segment", "points": ["A"]}),
    ("length_ratios", {"segments": [["A", "B"]], "values": [1]}),
    ("length_ratios", {"segments": [["A", "B"], ["B", "C"]], "values": [1, 0]}),
    ("length_ratios", {"segments": [["A", "B"], ["B", "C"]], "values": [1]}),
    ("object_count", {"circle": [0, 0]}),
    ("object_count", {"circle": [2, 1], "straight": [1, 1]}),
    ("object_count", {"circle": [0, 0], "straight": [1.5, 2]}),
])
def test_loader_rejects_malformed_args(ctype, args):
    with pytest.raises(ValueError, match=ctype):
        sc._validate_scenarios([{
            "id": "s", "prompt": "p", "structural_checks": [{"name": "c", "type": ctype, "args": args}],
        }], strict=True)


def test_loader_accepts_well_formed_args():
    checks = [
        ("dashed", {"points": ["A", "B"], "object": "ray"}),
        ("shaded", {"points": ["A", "B", "C"]}),
        ("concentric_circles", {"center": "O", "count": 2}),
        ("line_name", {"points": ["A", "D"], "name": "m"}),
        ("mark_group", {"mark": "angle", "members": [["A", "B", "C"]], "sides": ["reflex"]}),
        ("polygon_drawn", {"points": ["A", "B", "C"]}),
        ("object_exists", {"object": "circle", "points": ["O"]}),
        ("length_ratios", {"segments": [["A", "B"], ["B", "C"]], "values": [3.0, 4]}),
        ("object_count", {"circle": [1, 1], "straight": [3, 5]}),
    ]
    (s,) = sc._validate_scenarios([{
        "id": "s", "prompt": "p",
        "structural_checks": [{"name": f"c{n}", "type": t, "args": a} for n, (t, a) in enumerate(checks)],
    }], strict=True)
    assert not any(c.get("unsupported") for c in s["structural_checks"])


# --- grid_point_at ----------------------------------------------------------------------------

def grid(args, points=None, **extra):
    points = {"T": (3.05, 2.0), "U": (1.0, 1.0)} if points is None else points
    prop = {"name": "g", "type": "grid_point_at", "args": args, **extra}
    (r,) = _validate_properties_sympy([prop], points)
    return r


def test_grid_point_at_pass_fail_and_per_axis_tolerance():
    assert grid(["T", 3.0, 2.0, 0.12, 0.12])["passed"] is True
    assert grid(["T", 3.0, 2.0, 0.01, 0.12])["passed"] is False  # x off by 0.05 > 0.01
    assert grid(["T", 3.0, 2.5, 0.12, 0.6])["passed"] is True  # each axis has its own tolerance
    assert grid(["T", 3.0, 2.5, 0.12, 0.12])["passed"] is False


def test_grid_point_at_unknown_point_fails_and_empty_table_skips():
    missing = grid(["Q", 3, 2, 0.1, 0.1])
    assert missing["passed"] is False and "Q" in missing["message"]
    evaluate = ct.property_type("grid_point_at").evaluate
    assert evaluate(["T", 3, 2, 0.1, 0.1], ct.GeometryContext({}, 0.0))[0] is None
    with pytest.raises(KeyError):  # called without the resolver, an unknown id is an error
        evaluate(["Q", 3, 2, 0.1, 0.1], ct.GeometryContext({"T": (3, 2)}, 0.0))


def test_grid_point_at_tol_is_ignored_and_rel_tol_refused():
    assert grid(["T", 3.0, 2.0, 0.01, 0.12], tol=5)["passed"] is False  # tol does not widen it
    base = {"id": "s", "prompt": "p"}
    props = [{"name": "g", "type": "grid_point_at", "args": ["T", 3, 2, 0.1, 0.1], "rel_tol": 0.1}]
    with pytest.raises(ValueError, match="rel_tol"):
        sc._validate_scenarios([{**base, "expected_properties": props}])


@pytest.mark.parametrize("args", [
    ["T", 3, 2, 0.1], ["T", 3, 2, 0.1, 0], ["T", "3", 2, 0.1, 0.1], [" ", 3, 2, 0.1, 0.1],
    ["T", 3, 2, 0.1, True], ["T", float("nan"), 2, 0.1, 0.1],
])
def test_grid_point_at_loader_rejects_malformed_args(args):
    with pytest.raises(ValueError, match="grid_point_at"):
        sc._validate_scenarios([{
            "id": "s", "prompt": "p",
            "expected_properties": [{"name": "g", "type": "grid_point_at", "args": args}],
        }])


# --- what the drawing checks see: every construction the renderers draw ------------------------

def count(diagram, circle, straight):
    return run("object_count", {"circle": circle, "straight": straight}, diagram)["passed"]


def reader_counts(diagram, circle, straight):
    """Whether the drawing reader's counts fall in the ranges (what object_count compares, for
    figures object_count itself declines to grade)."""
    from evals.structural_drawing import _count_problems, read_drawing
    return not _count_problems({"circle": tuple(circle), "straight": tuple(straight)}, read_drawing(diagram))


def prism_figure(w=4, h=3, d=2, unit_cubes=False, **extra):
    return {
        "define": [pt("O", 0, 0), {"id": "P", "kind": "rectangular_prism", "origin": "O",
                                   "length": w, "width": d, "height": h,
                                   "unit_cubes": unit_cubes, **extra}],
        "render": [draw("P")], "checks": [],
    }


def stack_figure(heights):
    return {
        "define": [pt("O", 0, 0), {"id": "S", "kind": "block_stack", "origin": "O", "heights": heights}],
        "render": [draw("S")], "checks": [],
    }


def exterior_figure(fill=True):
    d = triangle_figure(define=[
        {"id": "sq", "kind": "polygon_exterior", "a": "A", "b": "B", "ref": "C", "sides": 4,
         "vertex_names": ["A", "B", "D", "E"]},
    ], render=[draw("sq")] + ([{"kind": "fill", "obj": "sq"}] if fill else []))
    return d


def test_polygon_exterior_is_drawn_filled_and_counted():
    d = exterior_figure()
    assert run("polygon_drawn", {"points": ["A", "B", "D", "E"]}, d)["passed"]
    assert run("shaded", {"points": ["A", "B", "D", "E"]}, d)["passed"]
    # AB is shared and the square's side EA continues the triangle's AC: 7 sides, 5 runs
    assert count(d, [0, 0], [5, 5])


def test_polygon_exterior_defined_but_not_drawn_is_not_seen():
    d = triangle_figure(define=[
        {"id": "sq", "kind": "polygon_exterior", "a": "A", "b": "B", "ref": "C", "sides": 4,
         "vertex_names": ["A", "B", "D", "E"]}])
    assert not run("polygon_drawn", {"points": ["A", "B", "D", "E"]}, d)["passed"]


def test_polygon_on_edge_is_drawn():
    d = triangle_figure(define=[
        {"id": "q", "kind": "polygon_on_edge", "a": "A", "b": "B", "ref": "C",
         "vertex_names": ["A", "B", "F", "G"], "side_lengths": [3, 4, 3], "angles": [90, 90, 90, 90]},
    ], render=[draw("q")])
    assert run("polygon_drawn", {"points": ["A", "B", "F", "G"]}, d)["passed"]


def test_circle_through3_is_a_drawn_circle():
    d = triangle_figure(define=[{"id": "w", "kind": "circle_through3", "a": "A", "b": "B", "c": "C"}],
                        render=[draw("w")])
    mid = {"id": "M", "kind": "point_midpoint", "p": "B", "q": "C"}
    d["define"].append(mid)
    assert run("object_exists", {"object": "circle", "points": ["M"]}, d)["passed"]
    assert not run("object_exists", {"object": "circle", "points": ["A"]}, d)["passed"]
    assert count(d, [1, 1], [3, 3])


def test_prism_edges_faces_and_hidden_dashes():
    d = prism_figure(4, 3, 2)
    assert reader_counts(d, [0, 0], [12, 12])  # 12 wireframe edges, none merging
    assert run("dashed", {"points": ["P_v001", "P_v101"]}, d)["passed"]  # hidden edge
    assert not run("dashed", {"points": ["P_v000", "P_v100"]}, d)["passed"]  # visible edge
    assert run("polygon_drawn", {"points": ["P_v000", "P_v100", "P_v110", "P_v010"]}, d)["passed"]


def test_prism_hidden_edges_stay_dashed_under_a_named_style():
    d = prism_figure(4, 3, 2)
    d["styles"] = {"blue": {"color": "blue"}}
    d["render"] = [draw("P", "blue")]
    assert run("dashed", {"points": ["P_v001", "P_v101"]}, d)["passed"]
    assert not run("dashed", {"points": ["P_v000", "P_v100"]}, d)["passed"]


def test_prism_dimension_label_adds_no_straight_and_names_its_edge():
    plain = prism_figure(4, 3, 2)
    labelled = prism_figure(4, 3, 2, height_label="h")
    assert reader_counts(labelled, [0, 0], [12, 12])
    assert run("line_name", {"points": ["P_v000", "P_v010"], "name": "h"}, labelled)["passed"]
    assert not run("line_name", {"points": ["P_v000", "P_v010"], "name": "h"}, plain)["passed"]


def test_unit_cube_prism_counts_its_gridlines_and_has_no_dashed_edge():
    d = prism_figure(3, 2, 2, unit_cubes=True)
    assert reader_counts(d, [0, 0], [17, 17])
    assert not run("dashed", {"points": ["P_v001", "P_v101"]}, d)["passed"]


def test_block_stack_counts_merged_runs_and_draws_no_dashes_or_shading():
    d = stack_figure([[2, 1], [1, 0]])
    assert reader_counts(d, [0, 0], [19, 19])
    assert reader_counts(stack_figure([[1, 1, 1]]), [0, 0], [13, 13])
    assert not run("dashed", {"points": ["__S_l0_0_0", "__S_l1_0_0"]}, d)["passed"]
    top = ["__S_l0_2_0", "__S_l1_2_0", "__S_l1_2_1", "__S_l0_2_1"]
    assert run("polygon_drawn", {"points": top}, d)["passed"]  # the top face is drawn ...
    assert not run("shaded", {"points": top}, d)["passed"]  # ... but not as a Fill


def sector_figure(radii=False):
    d = {
        "define": [pt("O", 0, 0), pt("A", 3, 0), pt("B", 0, 3),
                   {"id": "sec", "kind": "sector_center_start_end", "center": "O", "start": "A", "end": "B"}],
        "render": [draw("sec")], "checks": [],
    }
    if radii:
        d["define"] += [{"id": "oa", "kind": "segment", "a": "O", "b": "A"},
                        {"id": "ob", "kind": "segment", "a": "O", "b": "B"}]
        d["render"] += [draw("oa"), draw("ob")]
    return d


def test_sector_is_not_a_circle_and_its_radii_are_not_straight_unless_drawn():
    assert count(sector_figure(), [0, 0], [0, 0])
    assert count(sector_figure(radii=True), [0, 0], [2, 2])


# --- line_name through a segment label ---------------------------------------------------------

def line_figure(text="m", seg="l", draw_it=True, third=True):
    d = {
        "define": [pt("A", 0, 0), pt("B", 4, 0), pt("C", 8, 0), pt("D", 0, 6),
                   {"id": "l", "kind": "line_through", "p": "A", "q": "B"},
                   {"id": "other", "kind": "segment", "a": "A", "b": "D"}],
        "render": ([draw("l")] if draw_it else []) + [draw("other"),
                  {"kind": "label_segment", "seg": seg, "text": text}],
        "checks": [],
    }
    return d


def test_line_name_by_segment_label_on_a_line_through_the_named_points():
    d = line_figure()
    assert run("line_name", {"points": ["A", "B"], "name": "m"}, d)["passed"]
    assert run("line_name", {"points": ["A", "C"], "name": "m"}, d)["passed"]  # C is on the line too
    assert run("line_name", {"points": ["A", "B"], "name": "$m$"}, line_figure("$m$"))["passed"]
    assert run("line_name", {"points": ["A", "B"], "name": "$m$"}, d)["passed"]


def test_line_name_by_segment_label_fails_on_another_line_or_undrawn_or_other_text():
    on_other = line_figure(seg="other")
    assert not run("line_name", {"points": ["A", "B"], "name": "m"}, on_other)["passed"]
    assert not run("line_name", {"points": ["A", "B"], "name": "m"}, line_figure(draw_it=False))["passed"]
    assert not run("line_name", {"points": ["A", "B"], "name": "n"}, line_figure())["passed"]


def test_line_name_label_on_an_arc_does_not_pass():
    d = sector_figure()
    d["define"] += [{"id": "arc", "kind": "arc_center_start_end", "center": "O", "start": "A", "end": "B"}]
    d["render"] += [draw("arc"), {"kind": "label_segment", "seg": "arc", "text": "m"}]
    assert not run("line_name", {"points": ["O", "A"], "name": "m"}, d)["passed"]


def test_line_name_free_text_fallback_still_works():
    d = line_figure(text="x")
    d["render"].append({"kind": "label_free_text", "text": "m", "at": [2, 0.3]})
    assert run("line_name", {"points": ["A", "B"], "name": "m"}, d)["passed"]
    assert not run("line_name", {"points": ["A", "B"], "name": "m"}, line_figure(text="x"))["passed"]


def test_open_polyline_is_a_chain_without_a_closing_side():
    d = {"define": [pt("A", 0, 0), pt("B", 4, 0), pt("C", 4, 3),
                    {"id": "pl", "kind": "polyline_open", "points": ["A", "B", "C"]}],
         "render": [draw("pl")], "checks": []}
    assert run("object_exists", {"object": "segment", "points": ["A", "B"]}, d)["passed"]
    assert not run("object_exists", {"object": "segment", "points": ["A", "C"]}, d)["passed"]
    assert count(d, [0, 0], [2, 2])


def test_a_figure_that_does_not_compile_fails_the_check_with_the_error():
    d = triangle_figure(define=[{"id": "bad", "kind": "segment", "a": "A", "b": "nope"}])
    result = run("object_count", {"circle": [0, 5], "straight": [0, 5]}, d)
    assert result["passed"] is False and result["message"].startswith("Error")


def test_object_count_skips_a_figure_that_authors_a_solid():
    """The reader counts a prism as 12 edges and a stack as its painted cube edges, which no
    scenario means: the check is skipped, not graded (solid_count/stack_* are the checks)."""
    for fig in (prism_figure(), stack_figure([[1, 1, 1]])):
        r = run("object_count", {"circle": [0, 0], "straight": [12, 12]}, fig)
        assert r["passed"] is None and r["skipped"] and "solid_count" in r["message"]
    assert count(sector_figure(), [0, 0], [0, 0]) is True   # a figure without a solid is still graded


# --- on_drawn_circle / tangent_to_drawn_circle --------------------------------------------

def circle_figure(extra_defs=(), extra_render=(), draw_circle=True):
    """Centre O(0,0), circle c radius 5; N(0,5) E(5,0) S(0,-5) W(-5,0) on it, Q(3,4) too,
    X(0,7) off it."""
    pts = [pt("O", 0, 0), pt("N", 0, 5), pt("E", 5, 0), pt("S", 0, -5), pt("W", -5, 0),
           pt("Q", 3, 4), pt("X", 0, 7)]
    return {
        "define": [*pts, {"id": "c", "kind": "circle_center_radius", "center": "O", "radius": 5},
                   *extra_defs],
        "render": [*([draw("c")] if draw_circle else []), *extra_render],
        "checks": [],
    }


def arc_def(i, start, end, reflex=False, center="O"):
    return {"id": i, "kind": "arc_center_start_end", "center": center, "start": start, "end": end,
            "reflex": reflex}


def test_on_drawn_circle_passes_for_four_points_on_a_full_circle():
    args = {"points": ["N", "E", "S", "W"]}
    assert run("on_drawn_circle", args, circle_figure())["passed"] is True


def test_on_drawn_circle_names_the_stray_point():
    res = run("on_drawn_circle", {"points": ["N", "E", "S", "X"]}, circle_figure())
    assert res["passed"] is False and "X" in res["message"]


def test_on_drawn_circle_arc_sweep_is_honoured():
    # minor arc N -> E counter-clockwise is E to N: the quarter in the first quadrant
    d = circle_figure(extra_defs=[arc_def("a", "E", "N")], extra_render=[draw("a")], draw_circle=False)
    assert run("on_drawn_circle", {"points": ["E", "N", "Q"]}, d)["passed"] is True
    res = run("on_drawn_circle", {"points": ["E", "N", "S"]}, d)  # S is on the hidden part
    assert res["passed"] is False and "S" in res["message"]


def test_on_drawn_circle_reflex_arc_covers_the_long_way():
    d = circle_figure(extra_defs=[arc_def("a", "E", "N", reflex=True)], extra_render=[draw("a")],
                      draw_circle=False)
    assert run("on_drawn_circle", {"points": ["N", "W", "S", "E"]}, d)["passed"] is True
    assert run("on_drawn_circle", {"points": ["E", "Q"]}, d)["passed"] is False  # Q in the gap


def test_on_drawn_circle_arcs_of_one_circle_act_together():
    d = circle_figure(
        extra_defs=[arc_def("a", "E", "N"), arc_def("b", "W", "S")],
        extra_render=[draw("a"), draw("b")], draw_circle=False,
    )
    assert run("on_drawn_circle", {"points": ["Q", "W"]}, d)["passed"] is True


def test_on_drawn_circle_concentric_rings_do_not_combine():
    d = circle_figure(
        extra_defs=[pt("R", 0, 9), {"id": "c2", "kind": "circle_center_radius", "center": "O", "radius": 9}],
        extra_render=[draw("c2")],
    )
    assert run("on_drawn_circle", {"points": ["N", "E"]}, d)["passed"] is True
    assert run("on_drawn_circle", {"points": ["N", "R"]}, d)["passed"] is False


def test_on_drawn_circle_counts_circle_through3_and_tangent_circles():
    d = circle_figure(draw_circle=False,
                      extra_defs=[{"id": "k", "kind": "circle_through3", "a": "N", "b": "E", "c": "S"}],
                      extra_render=[draw("k")])
    assert run("on_drawn_circle", {"points": ["N", "E", "S", "W"]}, d)["passed"] is True


def test_on_drawn_circle_counts_a_fill_but_not_an_undrawn_circle():
    d = circle_figure(draw_circle=False, extra_render=[{"kind": "fill", "obj": "c"}])
    assert run("on_drawn_circle", {"points": ["N", "E"]}, d)["passed"] is True
    res = run("on_drawn_circle", {"points": ["N", "E"]}, circle_figure(draw_circle=False))
    assert res["passed"] is False and "no circle is drawn" in res["message"]


def test_on_drawn_circle_ellipses_never_count():
    ell = [{"id": "e", "kind": "ellipse_center_axes", "center": "O", "hradius": 5, "vradius": 5}]
    d = circle_figure(draw_circle=False, extra_defs=ell, extra_render=[draw("e")])
    assert run("on_drawn_circle", {"points": ["N", "E"]}, d)["passed"] is False
    earc = [{"id": "ea", "kind": "elliptical_arc_center_start_end", "center": "O", "hradius": 5,
             "vradius": 5, "start": "E", "end": "N"}]
    d = circle_figure(draw_circle=False, extra_defs=earc, extra_render=[draw("ea")])
    assert run("on_drawn_circle", {"points": ["E", "N"]}, d)["passed"] is False


def test_on_drawn_circle_fails_on_prism_only_and_skips_without_ir():
    res = run("on_drawn_circle", {"points": ["O", "P_v100"]}, prism_figure())
    assert res["passed"] is False and "no circle" in res["message"]
    assert run("on_drawn_circle", {"points": ["A", "B"]}, None)["passed"] is None


def test_on_drawn_circle_resolution_and_opaque_ids():
    res = run("on_drawn_circle", {"points": ["N", "Zed"]}, circle_figure())
    assert res["passed"] is False and res["resolution"] == "unresolved"
    d = opaque(circle_figure(extra_render=[label(p) for p in "NEWS"]))
    assert run("on_drawn_circle", {"points": ["N", "E", "S", "W"]}, d)["passed"] is True


def tangent_figure():
    """Circle c about O(0,0) r=5; tangent line at N(0,5) through A(-3,5) B(4,5); circle d about
    D(10,5) r=4 has N2(6,5) on it; T2=N-aligned secant points."""
    return circle_figure(
        extra_defs=[pt("A", -3, 5), pt("B", 4, 5), pt("D", 10, 5), pt("M", 6, 5),
                    {"id": "d", "kind": "circle_center_radius", "center": "D", "radius": 4},
                    pt("Y", 0, 4.9)],
        extra_render=[draw("d")],
    )


def test_tangent_passes_for_a_true_tangent_either_order():
    d = tangent_figure()
    assert run("tangent_to_drawn_circle", {"line": ["A", "B"], "at": "N"}, d)["passed"] is True
    assert run("tangent_to_drawn_circle", {"line": ["B", "A"], "at": "N"}, d)["passed"] is True


def test_tangent_fails_for_a_tilted_secant_through_t():
    # the line U1U2 cuts c at N(0,5) with its far chord end inside the tolerance of |dist - r|
    # being irrelevant: the radius ON is not perpendicular to it (about 8.5 degrees off)
    d = tangent_figure()
    d["define"] += [pt("U1", -4, 4.4), pt("U2", 4, 5.6)]
    res = run("tangent_to_drawn_circle", {"line": ["U1", "U2"], "at": "N"}, d)
    assert res["passed"] is False and "perpendicular" in res["message"]


def test_tangent_at_a_point_of_another_circle_fails():
    d = tangent_figure()
    res = run("tangent_to_drawn_circle", {"line": ["A", "B"], "at": "M"}, d)
    assert res["passed"] is False  # M is on circle d only, and not on the line's tangent geometry


def test_tangent_to_circle_one_at_a_point_of_circle_two_only_fails():
    # y=5 is tangent to c at N, and passes through M(6,5), which is only on circle d (whose
    # radius DM lies along the line): the claim at M holds for neither circle
    d = tangent_figure()
    assert run("tangent_to_drawn_circle", {"line": ["A", "B"], "at": "N"}, d)["passed"] is True
    res = run("tangent_to_drawn_circle", {"line": ["A", "B"], "at": "M"}, d)
    assert res["passed"] is False and "perpendicular" in res["message"]


def test_tangent_line_not_through_t_fails():
    d = tangent_figure()
    res = run("tangent_to_drawn_circle", {"line": ["A", "B"], "at": "E"}, d)
    assert res["passed"] is False and "not on the line" in res["message"]


def test_tangent_on_an_arc_needs_the_point_inside_the_sweep():
    d = circle_figure(draw_circle=False, extra_defs=[arc_def("a", "E", "N"), pt("A", -3, 5), pt("B", 4, 5),
                                                    pt("G", 5, -3), pt("H", 5, 3)],
                      extra_render=[draw("a")])
    assert run("tangent_to_drawn_circle", {"line": ["G", "H"], "at": "E"}, d)["passed"] is True
    d["define"] += [pt("I", -3, -5), pt("J", 3, -5)]  # tangent at S, which is off the arc
    res = run("tangent_to_drawn_circle", {"line": ["I", "J"], "at": "S"}, d)
    assert res["passed"] is False and "on no drawn circle" in res["message"]


def test_tangent_resolution_skip_and_no_circle():
    res = run("tangent_to_drawn_circle", {"line": ["A", "B"], "at": "Nope"}, tangent_figure())
    assert res["passed"] is False and res["resolution"] == "unresolved"
    assert run("tangent_to_drawn_circle", {"line": ["A", "B"], "at": "N"}, None)["passed"] is None
    res = run("tangent_to_drawn_circle", {"line": ["A", "B"], "at": "N"}, tangent_figure_no_circle())
    assert res["passed"] is False and "no circle" in res["message"]


def tangent_figure_no_circle():
    d = tangent_figure()
    d["render"] = []
    return d


def test_arcs_do_not_change_view_circles_or_object_count():
    from evals.structural_drawing import read_drawing
    d = circle_figure(extra_defs=[arc_def("a", "E", "N")], extra_render=[draw("a")])
    view = read_drawing(d)
    assert len(view.circles) == 1 and len(view.circle_likes) == 2
    assert run("object_count", {"circle": [1, 1], "straight": [0, 0]}, d)["passed"] is True
    arc_only = circle_figure(extra_defs=[arc_def("a", "E", "N")], extra_render=[draw("a")], draw_circle=False)
    assert read_drawing(arc_only).circles == [] and len(read_drawing(arc_only).circle_likes) == 1


@pytest.mark.parametrize("ctype,args", [
    ("on_drawn_circle", {"points": ["A"]}),
    ("on_drawn_circle", {"points": ["A", "A"]}),
    ("on_drawn_circle", {"points": ["A", "B"], "x": 1}),
    ("tangent_to_drawn_circle", {"line": ["A", "A"], "at": "T"}),
    ("tangent_to_drawn_circle", {"line": ["A"], "at": "T"}),
    ("tangent_to_drawn_circle", {"line": ["A", "B"]}),
])
def test_new_types_reject_malformed_args(ctype, args):
    with pytest.raises(ValueError):
        ct.structural_type(ctype).validate_args(args, "w")


# --- mark_group count: two groups told apart by their exact mark count --------------------------

def test_mark_group_count_requires_that_exact_tick_or_arc_count():
    d = marked()   # ab, ac carry 1 tick; bc 2 ticks; angles BAC and ABC carry 2 arcs
    ticks = {"mark": "tick", "members": [["A", "B"], ["A", "C"]]}
    assert run("mark_group", {**ticks, "count": 1}, d)["passed"] is True
    res = run("mark_group", {**ticks, "count": 2}, d)
    assert res["passed"] is False and "2 tick" in res["message"] and "[1]" in res["message"]
    arcs = {"mark": "angle", "members": [["B", "A", "C"], ["A", "B", "C"]]}
    assert run("mark_group", {**arcs, "count": 2}, d)["passed"] is True
    assert run("mark_group", {**arcs, "count": 1}, d)["passed"] is False
    assert run("mark_group", {"mark": "tick", "members": [["B", "C"]], "count": 2}, d)["passed"] is True


def test_mark_group_parallel_count_reads_the_group_name():
    d = marked()   # ab and bc carry the group parallel1: one chevron
    par = {"mark": "parallel", "members": [["A", "B"], ["B", "C"]]}
    assert run("mark_group", {**par, "count": 1}, d)["passed"] is True
    res = run("mark_group", {**par, "count": 2}, d)
    assert res["passed"] is False and "2 chevron" in res["message"]


@pytest.mark.parametrize("args", [
    {"mark": "parallel", "members": [["A", "B"], ["B", "C"]], "count": 0},
    {"mark": "tick", "members": [["A", "B"], ["A", "C"]], "count": 0},
    {"mark": "tick", "members": [["A", "B"], ["A", "C"]], "count": "2"},
    {"mark": "tick", "members": [["A", "B"], ["A", "C"]], "count": True},
])
def test_mark_group_count_is_validated(args):
    with pytest.raises(ValueError, match="count"):
        ct.structural_type("mark_group").validate_args(args, "x")


# --- polygon_count square: a polygon counts only if its corners form a square ------------------

def quad(pts, kind="polygon"):
    names = ["P0", "P1", "P2", "P3"]
    return {"define": [pt(n, x, y) for n, (x, y) in zip(names, pts)] + [{"id": "q", "kind": kind, "points": names}],
            "render": [draw("q")], "checks": []}


@pytest.mark.parametrize("pts, expected", [
    ([(0, 0), (4, 0), (4, 4), (0, 4)], True),                 # a square
    ([(0, 0), (3, 4), (-1, 7), (-4, 3)], True),                # a tilted square
    ([(0, 0), (4, 0), (4, 2), (0, 2)], False),                 # a rectangle
    ([(0, 0), (4, 1), (8, 0), (4, -1)], False),                # a rhombus
    ([(4, 0), (0, 0), (4, 4), (0, 4)], False),                 # a bowtie: the square's corners in the wrong order
    ([(0, 4), (3, 0), (-4, 1), (-1, -3)], False),              # malformed
])
def test_polygon_count_square(pts, expected):
    res = run("polygon_count", {"min": 1, "sides": 4, "square": True}, quad(pts))
    assert res["passed"] is expected
    assert run("polygon_count", {"min": 1, "sides": 4}, quad(pts))["passed"] is True      # without it any quadrilateral counts


def test_polygon_count_square_reads_a_polygon_exterior_and_is_validated():
    d = {"define": [pt("A", 0, 0), pt("B", 3, 0), pt("C", 0, 4),
                    {"id": "sq", "kind": "polygon_exterior", "a": "A", "b": "B", "ref": "C", "sides": 4}],
         "render": [draw("sq")], "checks": []}
    assert run("polygon_count", {"min": 1, "sides": 4, "square": True}, d)["passed"] is True
    for bad in ({"square": True}, {"sides": 4, "square": "yes"}, {"sides": 3, "square": True}, {"colour": 1}):
        with pytest.raises(ValueError):
            ct.structural_type("polygon_count").validate_args(bad, "x")


def test_read_drawing_sees_both_arcs_of_a_resolved_angle_pair():
    """The pipeline stores the resolved IR; its synthesized arm points must be defined on a recompile,
    or the second arc of a mark_angle_pair silently disappears from what the structural checks read."""
    from geometry_diagrams.ir.angle_pairs import resolve_angle_pairs
    from geometry_diagrams.ir.ir import DiagramIR, PendingAnglePair, PointFixed
    from geometry_diagrams.ir.to_sympy import compile_defs
    diagram = DiagramIR(
        define=[PointFixed(id=n, x=x, y=y) for n, x, y in (
            ("A", 0, 0), ("B", 4, 0), ("C", 0, 2), ("D", 4, 2), ("G", 2.25, 0), ("H", 2.75, 2))],
        pending_angle_pairs=[PendingAnglePair(
            v1="G", v2="H", relation="corresponding", ray_ref_v1="B", ray_ref_v2="D", group="1")],
    )
    resolved = resolve_angle_pairs(diagram, compile_defs(diagram))
    from evals.structural_drawing import read_drawing
    view = read_drawing(resolved.model_dump(mode="json"))
    assert len(view.angle_marks) == 2


def _parallel_groups(*groups, styles=None):
    segs = ["ab", "ac", "bc"]
    figure = triangle_figure(
        define=[{"id": "ab", "kind": "segment", "a": "A", "b": "B"},
                {"id": "ac", "kind": "segment", "a": "A", "b": "C"},
                {"id": "bc", "kind": "segment", "a": "B", "b": "C"}],
        render=[{"kind": "mark_segments", "segs": [segs[i]], "group": g} for i, g in enumerate(groups)],
    )
    if styles:
        figure["styles"] = styles
    return figure


def _chevrons(figure, member, count):
    return run("mark_group", {"mark": "parallel", "members": [member], "count": count}, figure)["passed"]


def test_parallel_count_follows_the_renderers_encounter_order_for_unnumbered_group_names():
    d = _parallel_groups("parallel_1", "parallel_2")   # what the recipe lowerer and mark_parallel() name them
    assert _chevrons(d, ["A", "B"], 1) is True and _chevrons(d, ["A", "B"], 2) is False
    assert _chevrons(d, ["A", "C"], 2) is True and _chevrons(d, ["A", "C"], 1) is False


def test_parallel_count_of_a_numbered_name_is_its_digit_and_other_names_their_encounter_index():
    d = _parallel_groups("parallel2", "parallel_1")    # drawn with 2 chevrons, then the first unnumbered group: 1
    assert _chevrons(d, ["A", "B"], 2) is True and _chevrons(d, ["A", "C"], 1) is True
    d = _parallel_groups("parallel_1", "parallel2", "parallel")   # the renderers draw 1, 2, 2
    assert [_chevrons(d, m, n) for m, n in ((["A", "B"], 1), (["A", "C"], 2), (["B", "C"], 2))] == [True] * 3


def test_parallel_count_has_no_cap_because_chevrons_are_raw_strokes():
    d = _parallel_groups("parallel5")
    assert _chevrons(d, ["A", "B"], 5) is True and _chevrons(d, ["A", "B"], 3) is False


def test_a_styled_parallel_group_is_skipped_by_the_encounter_count_and_draws_one():
    d = _parallel_groups("parallel_s", "parallel_1", styles={"parallel_s": {"color": "red"}})
    assert _chevrons(d, ["A", "B"], 1) is True    # skipped by the index, draws one
    assert _chevrons(d, ["A", "C"], 1) is True    # so the next group is the FIRST in encounter order


def _tick_groups(*groups, ticks=None, styles=None):
    segs = ["ab", "ac", "bc"]
    ops = []
    for i, g in enumerate(groups):
        op = {"kind": "mark_segments", "segs": [segs[i]], "group": g}
        if ticks and ticks[i] is not None:
            op["ticks"] = ticks[i]
        ops.append(op)
    figure = triangle_figure(
        define=[{"id": "ab", "kind": "segment", "a": "A", "b": "B"},
                {"id": "ac", "kind": "segment", "a": "A", "b": "C"},
                {"id": "bc", "kind": "segment", "a": "B", "b": "C"}], render=ops)
    if styles:
        figure["styles"] = styles
    return figure


def _ticks(figure, member, count):
    return run("mark_group", {"mark": "tick", "members": [member], "count": count}, figure)["passed"]


def test_tick_count_has_no_cap_for_an_explicit_ticks_field():
    d = _tick_groups("equal_1", ticks=[4])
    assert _ticks(d, ["A", "B"], 4) is True and _ticks(d, ["A", "B"], 3) is False


def test_tick_count_of_an_unnumbered_group_is_its_encounter_index_like_the_renderers():
    d = _tick_groups("equal_1", "equal_2", "equal_3")   # a pydsl mark_equal() without ticks=
    assert [_ticks(d, m, n) for m, n in ((["A", "B"], 1), (["A", "C"], 2), (["B", "C"], 3))] == [True] * 3
    d = _tick_groups("2", "tick1")   # a bare digit is NOT honoured: the first unnumbered group is encounter 1
    assert _ticks(d, ["A", "B"], 1) is True and _ticks(d, ["A", "B"], 2) is False
    assert _ticks(d, ["A", "C"], 1) is True        # tickN IS honoured


def test_tick_groups_past_the_third_palette_entry_are_slash_glyphs_without_a_tick_count():
    d = _tick_groups("tick4")
    assert _ticks(d, ["A", "B"], 4) is False
    res = run("mark_group", {"mark": "tick", "members": [["A", "B"]], "count": 4}, d)
    assert "'s'" in res["message"]


def test_read_drawing_repairs_a_figure_stored_before_the_arm_points_were_kept():
    from geometry_diagrams.ir.angle_pairs import resolve_angle_pairs
    from geometry_diagrams.ir.ir import DiagramIR, PendingAnglePair, PointFixed
    from geometry_diagrams.ir.to_sympy import compile_defs
    from evals.structural_drawing import read_drawing
    diagram = DiagramIR(
        define=[PointFixed(id=n, x=x, y=y) for n, x, y in (
            ("A", 0, 0), ("B", 4, 0), ("C", 0, 2), ("D", 4, 2), ("G", 2.25, 0), ("H", 2.75, 2))],
        pending_angle_pairs=[PendingAnglePair(
            v1="G", v2="H", relation="alternate_exterior", ray_ref_v1="B", ray_ref_v2="D", group="1")],
    )
    resolved = resolve_angle_pairs(diagram, compile_defs(diagram))
    legacy = resolved.model_copy(update={"define": [d for d in resolved.define if not d.id.startswith("__pair")]})
    assert len(read_drawing(legacy.model_dump(mode="json")).angle_marks) == 2
