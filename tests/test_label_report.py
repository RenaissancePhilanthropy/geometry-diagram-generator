"""evals/label_report.py: the SVG-only label measurements, figure sampling and the comparison."""
from __future__ import annotations

import json
import sys

import pytest

from evals import label_report as lr
from geometry_diagrams.ir import ir

SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 300">
<circle data-ir-id="O" data-type="point" cx="100.00" cy="100.00" r="2.5" fill="black" />
<line data-ir-id="s" data-type="segment" data-endpoints="A,B" x1="0.00" y1="200.00" x2="200.00" y2="200.00" stroke="black" />
<circle data-ir-id="c" data-type="circle" data-center="Z" cx="300.00" cy="100.00" r="40" fill="none" />
{labels}
</svg>"""


def _label(role, for_, bbox, text="x"):
    b = ",".join(str(v) for v in bbox)
    return f'<text data-role="{role}" data-for="{for_}" data-bbox="{b}" data-label-text="{text}" x="0" y="0">{text}</text>'


def _measure(*labels):
    return lr.measure_svg(SVG.format(labels="\n".join(labels)))


def test_a_point_label_on_its_dot_far_from_it_and_beside_it():
    on = _measure(_label("label-point", "O", (98, 98, 106, 106)))
    far = _measure(_label("label-point", "O", (150, 90, 160, 110)))
    ok = _measure(_label("label-point", "O", (108, 94, 118, 106)))
    assert (on["point_on_dot"], on["point_far"]) == (1, 0)
    assert (far["point_on_dot"], far["point_far"]) == (0, 1)
    assert (ok["point_on_dot"], ok["point_far"]) == (0, 0) and ok["labels"][0]["gap"] == 8.0


def test_a_segment_label_beside_far_from_and_past_the_end_of_its_line():
    beside = _measure(_label("label-segment", "s", (90, 180, 110, 192)))   # centre 13 px above the line, mid
    far = _measure(_label("label-segment", "s", (90, 120, 110, 140)))      # 70 px above
    past = _measure(_label("label-segment", "s", (260, 188, 280, 198)))    # beside the line but at t = 1.35
    assert [m["segment_far"] for m in (beside, far, past)] == [0, 1, 1]
    assert beside["labels"][0]["drift"] == 14.0 and beside["labels"][0]["t"] == 0.5


def test_a_circle_centre_locates_a_point_that_is_not_drawn_and_unlocatable_labels_are_unmeasured():
    by_circle = _measure(_label("label-point", "Z", (298, 98, 306, 106)))
    unknown = _measure(_label("label-point", "nowhere", (0, 0, 10, 10)), _label("label-segment", "arc9", (0, 0, 10, 10)))
    assert by_circle["point_on_dot"] == 1 and unknown["unmeasured"] == 2 and unknown["point_far"] == 0


def test_overlapping_label_boxes_are_counted_once_per_pair():
    m = _measure(_label("label-point", "O", (108, 94, 118, 106)), _label("label-angle", "a", (112, 98, 130, 110)),
                 _label("label-free-text", "", (200, 10, 210, 20)))
    assert m["label_overlaps"] == 1 and len(m["labels"]) == 3


# --- angle, arc and radius labels ----------------------------------------------------------

KINDS_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 600 400">
<circle data-ir-id="V" data-type="point" cx="100.00" cy="300.00" r="2.5" />
<line data-ir-id="ra" data-type="segment" data-endpoints="V,A" x1="100" y1="300" x2="300" y2="300" />
<line data-ir-id="rb" data-type="segment" data-endpoints="V,B" x1="100" y1="300" x2="241.42" y2="158.58" />
<path data-role="mark-angle" data-angle="A,V,B" d="M 120.00 300.00 A 20.00 20.00 0 0 0 114.14 285.86" />
<path data-ir-id="arc1" data-type="arc" d="M 450.00 100.00 A 100.00 100.00 0 0 0 350.00 200.00" />
<circle data-ir-id="c" data-type="circle" data-center="Z" cx="450.00" cy="200.00" r="100" fill="none" />
<circle data-ir-id="Z" data-type="point" cx="450.00" cy="200.00" r="2.5" />
<circle data-ir-id="Y" data-type="point" cx="550.00" cy="200.00" r="2.5" />
<line data-ir-id="rad" data-type="segment" data-endpoints="Z,Y" x1="450" y1="200" x2="550" y2="200" />
{labels}
</svg>"""


def _kinds(*labels):
    return lr.measure_svg(KINDS_SVG.format(labels="\n".join(labels)))


def test_an_angle_label_beside_far_from_on_a_line_and_on_the_mark_of_its_angle():
    beside = _kinds(_label("label-angle", "A,V,B", (125, 284, 145, 296)))     # inside the wedge, clear of both rays
    far = _kinds(_label("label-angle", "A,V,B", (400, 20, 420, 32)))          # 300+ px away
    on_line = _kinds(_label("label-angle", "A,V,B", (122, 292, 140, 308)))    # across the horizontal ray
    on_mark = _kinds(_label("label-angle", "A,V,B", (112, 290, 126, 302)))    # covers the r=20 arc's start
    ms = (beside, far, on_line, on_mark)
    assert [m["angle_far"] for m in ms] == [0, 1, 0, 0]
    assert [m["angle_on_line"] for m in ms] == [0, 0, 1, 1]
    assert [m["angle_on_mark"] for m in ms] == [0, 0, 0, 1]
    assert beside["labels"][0]["gap"] > 0


def test_an_arc_label_beside_far_from_and_on_its_curve():
    beside = _kinds(_label("label-segment", "arc1", (390, 85, 420, 97)))     # just outside the arc
    far = _kinds(_label("label-segment", "arc1", (500, 300, 540, 312)))
    on = _kinds(_label("label-along-arc", "arc1", (366, 120, 392, 138)))     # covers the curve
    assert [m["arc_far"] for m in (beside, far, on)] == [0, 1, 0]
    assert [m["arc_on_curve"] for m in (beside, far, on)] == [0, 0, 1]
    assert far["labels"][0]["arc_gap"] > lr.ARC_MAX_GAP


def test_a_radius_label_is_one_whose_segment_joins_a_circle_centre_to_its_ring():
    inside = _kinds(_label("label-segment", "rad", (480, 180, 500, 192)))    # beside the radius, inside the circle
    astride = _kinds(_label("label-segment", "rad", (540, 180, 560, 192)))   # beside its end, across the ring
    plain = _kinds(_label("label-segment", "ra", (190, 280, 210, 292)))      # not a radius
    assert [m["radius_on_circle"] for m in (inside, astride, plain)] == [0, 1, 0]
    assert inside["labels"][0].get("radius") and not plain["labels"][0].get("radius")
    far = _kinds(_label("label-segment", "rad", (480, 100, 500, 112)))
    assert (far["radius_far"], far["segment_far"]) == (1, 1)


# --- sampling ----------------------------------------------------------------------------

def _record(sid, x, **extra):
    d = ir.DiagramIR(canvas=ir.Canvas(xmin=0, xmax=5, ymin=0, ymax=5), define=[ir.PointFixed(id="A", x=x, y=1.0)],
                     render=[ir.LabelPoint(p="A", text=None)])
    return {"scenario_id": sid, "strategy": "recipe", "svg_rendered": True, "diagram_ir": d.model_dump(mode="json"), **extra}


def test_load_figures_dedups_by_content_skips_records_without_a_figure_and_samples_by_seed(tmp_path):
    rows = [_record("a", 1.0), _record("a-again", 1.0), _record("b", 2.0), _record("c", 3.0),
            {"scenario_id": "no-ir"}, _record("d", 4.0, svg_rendered=False)]
    f = tmp_path / "r.jsonl"
    f.write_text("\n".join(json.dumps(r) for r in rows) + "\nnot json\n")
    allf = lr.load_figures(f, 100, 0)
    assert len(allf) == 3 and {x["scenario"] for x in allf} <= {"a", "a-again", "b", "c"}
    assert [x["key"] for x in lr.load_figures(tmp_path, 2, 7)] == [x["key"] for x in lr.load_figures(tmp_path, 2, 7)]
    assert len(lr.load_figures(tmp_path, 2, 7)) == 2


def test_run_report_renders_and_measures_a_stored_figure():
    fig = {"key": "k1", "scenario": "s", "strategy": "recipe", "diagram_ir": _record("s", 2.0)["diagram_ir"]}
    report = lr.run_report([fig], progress=False)
    row = report["figures"]["k1"]
    assert "error" not in row and row["labels"][0]["role"] == "label-point" and report["failed"] == 0
    assert lr.totals(report)["labels"] == 1


def test_a_stored_figure_that_cannot_render_is_recorded_not_raised():
    report = lr.run_report([{"key": "bad", "scenario": "s", "strategy": "x", "diagram_ir": {"nonsense": 1}}], progress=False)
    assert "error" in report["figures"]["bad"] and report["failed"] == 1 and lr.totals(report)["figures"] == 0


# --- comparison and code root --------------------------------------------------------------

def _report(code, **per_figure):
    figs = {k: {"scenario": k, "strategy": "s", "labels": [], "unmeasured": 0,
                **{m: 0 for m in lr._MEASURES}, **v} for k, v in per_figure.items()}
    return {"code": code, "figures": figs, "failed": 0}


def test_compare_reports_totals_and_which_figures_got_worse():
    before = _report("old", a={"point_on_dot": 2}, b={"segment_far": 1}, c={})
    after = _report("new", a={"point_on_dot": 0}, b={"segment_far": 3}, c={"label_overlaps": 1})
    text = lr.compare(before, after)
    assert "figures compared: 3" in text
    assert "point_on_dot" in text and "2 ->     0  (-2)" in text
    assert "segment_far" in text and "1 ->     3  (+2)" in text
    assert "worse on segment_far: b[b] +2" in text and "worse on label_overlaps: c[c] +1" in text
    assert "worse on point_on_dot" not in text


def test_code_root_must_actually_supply_geometry_diagrams(tmp_path):
    before = list(sys.path)
    try:
        with pytest.raises(SystemExit, match="geometry_diagrams was imported from"):
            lr._use_code_root(str(tmp_path))  # a directory with no such package: the repo's copy is already loaded
    finally:
        sys.path[:] = before
    lr._use_code_root(None)  # no root: nothing to do


def test_cli_all_failed_keeps_diagnostics_and_exits_nonzero(tmp_path, capsys):
    source = tmp_path / "bad.jsonl"
    source.write_text(json.dumps(_record("bad", 1, diagram_ir={"nonsense": True})))
    out = tmp_path / "out.json"
    with pytest.raises(SystemExit, match="No figures measured"):
        lr.main(["run", "--results", str(source), "--out", str(out)])
    assert "0/1 figures measured, 1 failed" in capsys.readouterr().out
    report = json.loads(out.read_text())
    assert report["failed"] == 1 and "error" in next(iter(report["figures"].values()))
    with pytest.raises(SystemExit, match="No figures measured"):
        lr.main(["merge", "--out", str(tmp_path / "merged.json"), str(out)])
    with pytest.raises(SystemExit, match="in common"):
        lr.main(["compare", str(out), str(out)])


def test_recursive_sampling_and_shard_provenance(tmp_path):
    nested = tmp_path / "nested"
    nested.mkdir()
    (tmp_path / "a.jsonl").write_text(json.dumps(_record("a", 1)))
    (nested / "b.jsonl").write_text(json.dumps(_record("b", 2)))
    assert len(lr.load_figures(tmp_path, 2, 1)) == 1
    shards = [str(tmp_path / f"shard{k}.json") for k in range(2)]
    for k, path in enumerate(shards):
        lr.main(["run", "--recursive", "--results", str(tmp_path), "--shard", f"{k}/2",
                 "--seed", "7", "--sample", "2", "--out", path])
    out = tmp_path / "merged.json"
    lr.main(["merge", "--out", str(out), *shards])
    merged = json.loads(out.read_text())
    assert len(merged["figures"]) == 2 and merged["failed"] == 0
    assert merged["inputs"]["seed"] == 7 and "revision" in merged["inputs"]
    assert len(merged["inputs"]["files"]) == 2
    with pytest.raises(SystemExit):
        lr.main(["merge", "--out", str(out), shards[0], shards[0]])


def test_compare_identifies_lost_coverage_even_when_failure_counts_match():
    before = _report("old", a={}, b={"error": "old"}, c={}, d={})
    after = _report("new", a={"error": "new"}, b={}, d={})
    text = lr.compare(before, after)
    assert "new render failures (1): a[a]" in text
    assert "previously measured figures absent (1): c" in text


def test_competing_dots_are_visible_only_and_coincident_owners_do_not_compete():
    # A is located by the segment. Only O has a drawn dot.
    nearer = _measure(_label("label-point", "A", (90, 96, 95, 104)))
    assert nearer["point_nearer_dot"] == 1 and nearer["label_on_other_dot"] == 0
    assert nearer["labels"][0]["nearer_dot"] == "O"
    assert _measure(_label("label-point", "O", (0, 190, 10, 210)))["point_nearer_dot"] == 0
    dot = '<circle data-type="point" data-ir-id="{}" cx="{}" cy="100" r="3" />'
    hit = _measure(dot.format("alias", 100), dot.format("B", 108), dot.format("C", 112),
                   _label("label-point", "O", (98, 95, 110, 105)))
    assert hit["label_on_other_dot"] == 1
    assert hit["labels"][0]["covered_dots"] == ["B", "C"]
    assert hit["point_nearer_dot"] == 0


def test_stroke_and_dot_metrics_include_notes_and_count_once_per_label():
    result = _measure('<polygon points="95,90 105,90 105,110 95,110"/>',
                      _label("label-free-text", "", (92, 97, 108, 103)),
                      _label("label-segment", "s", (80, 195, 120, 205)))
    assert result["label_on_line"] == 2
    assert result["label_on_other_dot"] == 1
    assert result["label_overlaps"] == result["segment_far"] == 0


def test_comparison_does_not_invent_zero_for_an_older_report():
    old = _report("old", a={})
    del old["figures"]["a"]["label_on_line"]
    text = lr.compare(old, _report("new", a={"label_on_line": 3}))
    assert "label_on_line: unavailable" in text
    assert "worse on label_on_line" not in text


@pytest.mark.parametrize("x,ambiguous,nearer", [
    (121, 0, 1), (122, 1, 0), (126, 1, 0), (128, 0, 0),
])
def test_a_small_ownership_margin_is_distinct_from_the_wrong_dot(x, ambiguous, nearer):
    dot = f'<circle data-type="point" data-ir-id="B" cx="{x}" cy="100" r="2.5" />'
    row = _measure(dot, _label("label-point", "O", (106, 95, 116, 105)))
    assert row["point_ambiguous"] == ambiguous
    assert row["point_nearer_dot"] == nearer
    if ambiguous:
        assert row["labels"][0]["competing_dot"] == "B"
        assert row["labels"][0]["lead"] == x - 122
