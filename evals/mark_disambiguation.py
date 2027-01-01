"""Offline experiment on nine reviewed prompts, without changing the renderer.

Run python -m evals.mark_review first, then python -m evals.mark_disambiguation.
The two SVG emission hooks are patched only for the spacing experiment.
"""
from __future__ import annotations

import base64
import itertools
import json
import math
import re
from collections import Counter
from html import escape
from unittest.mock import patch
from xml.etree import ElementTree as ET

from geometry_diagrams.ir import ir, to_svg
from geometry_diagrams.ir.mark_audit import audit_marks
from .mark_review import OUTPUT, RUNS, marks, review
from .stored_ir import compiled_diagram

# These particular requests specify which objects correspond. None fixes
# numeric symbol counts. Do not infer that from the generated script.
REVIEWED = {87, 237, 239, 382, 388, 389, 478, 498, 573}


def assign(counts, lengths, locked):
    """One distinct count per independent call. Minimize edits first, then
    put denser marks on longer segments. Return None if locks prevent repair."""
    def score(plan):
        return (sum(a != b for a, b in zip(plan, counts)),
                sum(n / length for n, length in zip(plan, lengths)), plan)

    # Each audited family has at most four calls.
    assert len(counts) <= 4
    choices = sorted(set(counts) | set(range(1, len(counts) + 1)))
    plans = (plan for plan in itertools.permutations(choices, len(counts))
             if all(plan[i] == counts[i] for i in locked))
    return min(plans, key=score, default=None)


def reassign(diagram, sym, items, preserve):
    render = list(diagram.render)
    edits = []
    for parallel in (False, True):
        ops = [(i, op) for i, op in enumerate(render) if isinstance(op, ir.MarkSegments)
               and op.group.startswith("parallel") == parallel]
        counts, lengths, locked = [], [], set()
        for j, (_, op) in enumerate(ops):
            assert not op.style and op.group not in (diagram.styles or {})
            actual = {m["symbol"][0] for m in items if m["group"] == op.group and m["target"] in op.segs}
            count, = actual
            counts.append(count)
            lengths.append(min(float(sym[k].length) for k in op.segs))
            if preserve and (op.ticks is not None or re.fullmatch(r"(parallel|tick)\d+", op.group)):
                locked.add(j)
        if len(set(counts)) == len(counts):
            continue
        plan = assign(counts, lengths, locked)
        if plan is None:
            return None, []
        for (i, op), old, new in zip(ops, counts, plan):
            # Freeze the whole family. Changing one automatic group can
            # otherwise renumber subsequent groups in encounter order.
            update = {"group": f"parallel{new}"} if parallel else {"ticks": new}
            render[i] = op.model_copy(update=update)
            if old != new:
                edits.append(dict(symbol="chevron" if parallel else "tick", objects=op.segs,
                                  before=old, after=new))
    return diagram.model_copy(update={"render": render}), edits


def render_trial(diagram, sym, crowded=()):
    """Record actual screen-space centers and optionally separate coincident sets."""
    centers = []
    def wrap(emit, direction):
        def draw(svg, a, b, pt, *args, **kwargs):
            p, q = sorted((pt(a), pt(b)))
            center = tuple(round((x+y)/2, 3) for x, y in zip(p, q))
            point = pt
            if center in crowded:
                # Opposite offsets on one side, or displace both crossing
                # diagonals away from their intersection.
                length = math.dist(p, q)
                ratio = direction * min(.16, 22 / length)
                delta = tuple((y-x)*ratio for x, y in zip(p, q))
                def shifted(pid):
                    return tuple(x+d for x, d in zip(pt(pid), delta))
                point = shifted
                center = tuple(x+d for x, d in zip(center, delta))
            centers.append(center)
            emit(svg, a, b, point, *args, **kwargs)
        return draw
    with patch.object(to_svg, "_append_seg_ticks", wrap(to_svg._append_seg_ticks, -1)), \
            patch.object(to_svg, "_append_seg_chevrons", wrap(to_svg._append_seg_chevrons, 1)):
        data = to_svg.ir_to_svg(diagram, sym)
    return data, {c for c, n in Counter(centers).items() if n > 1}


def check(data, sym, original):
    items = list(marks(data, sym, {}))
    assert Counter((m["target"], m["kind"]) for m in items) == Counter(
        (m["target"], m["kind"]) for m in original)
    assert not any(bad for _, _, _, bad in review(items))
    root = ET.fromstring(data)
    boxes = [tuple(map(float, e.get("data-bbox").split(","))) for e in root.findall(".//*[@data-bbox]")]
    strokes = []
    for line in root.findall(".//*[@data-role='mark-segment']"):
        seg = tuple(float(line.get(k)) for k in ("x1", "y1", "x2", "y2"))
        assert not any(to_svg._box_hits_segment(box, seg, shrink=0) for box in boxes)
        strokes.append(((line.get("data-segment"), line.get("data-group")), seg))
    # Ignore strokes of the same glyph (the two arms of a chevron meet).
    # Count pairs of distinct mark sets whose ink meets within 2 SVG units.
    collisions = set()
    for (key, a), (other, b) in itertools.combinations(strokes, 2):
        if key == other:
            continue
        if to_svg._routes_cross(a, b) or any(
            to_svg._point_to_segment_distance(*pt, *line)[0] <= 2
            for pt, line in ((a[:2], b), (a[2:], b), (b[:2], a), (b[2:], a))
        ):
            collisions.add((key, other))
    return len(collisions)


def unmarked(data):
    root = ET.fromstring(data)
    return [ET.tostring(e) for e in root if e.get("data-role") != "mark-segment"]


def main():
    records = [json.loads(line) for run in RUNS for line in (run / "records.jsonl").read_text().splitlines()]
    cases = [json.loads(line) for line in (OUTPUT / "findings.jsonl").read_text().splitlines()]
    cases = [case for case in cases if case["category"] == "Symbol reuse"]
    assert {case["case"] for case in cases} == REVIEWED
    page = ['''<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Mark disambiguation</title><style>body{font:16px system-ui;background:#eff3f6;color:#16334c;margin:24px}
nav{position:sticky;top:0;background:#16334c;padding:14px}a{color:white;margin-right:14px}
article{scroll-margin-top:68px}section{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(360px,100%),1fr));gap:12px}
figure{margin:0;background:white;border-radius:10px;padding:14px}img{width:100%}summary{cursor:pointer}
figcaption{font-weight:600}</style><h1>Mark disambiguation</h1>
<p>Same geometry and labels in each column. Counts are reassigned only after checking the original request.</p>''']
    page.append("<nav>" + "".join(f'<a href="#c{i}">{i}</a>' for i in sorted(REVIEWED)) + "</nav>")
    results = {}
    for case in cases:
        i = case["case"]
        row = records[i]
        assert row["user_prompt"] == case["prompt"]
        diagram, sym = compiled_diagram(row["diagram_ir"])
        before = diagram.model_dump()
        assert {f.kind for f in audit_marks(diagram, sym)} == {"symbol_reuse"}
        strict, _ = reassign(diagram, sym, case["items"], preserve=True)
        if strict:
            assert not audit_marks(strict, sym)
        revised, edits = reassign(diagram, sym, case["items"], preserve=False)
        assert not audit_marks(revised, sym)
        assert diagram.model_dump() == before
        original, centers = render_trial(diagram, sym)
        counts, _ = render_trial(revised, sym)
        spaced, remaining = render_trial(revised, sym, centers)
        assert unmarked(original) == unmarked(counts) == unmarked(spaced)
        collisions = check(counts, sym, case["items"])
        assert check(spaced, sym, case["items"]) == 0
        assert not remaining
        results[i] = dict(strict=strict is not None, edits=edits, crowded=len(centers),
                          collisions_before_spacing=collisions)
        page.append(f'<article id="c{i}"><h2>Case {i}</h2><details><summary>Request</summary>'
                    f'<p>{escape(case["prompt"])}</p></details><section>')
        for label, data in [("Original", original), ("Distinct counts", counts),
                            ("Distinct counts and spacing", spaced)]:
            encoded = base64.b64encode(data.encode()).decode()
            page.append(f'<figure><figcaption>{label}</figcaption>'
                        f'<img alt="{label} case {i}" src="data:image/svg+xml;base64,{encoded}"></figure>')
        page.append("</section></article>")
    (OUTPUT / "disambiguation.html").write_text("\n".join(page))
    (OUTPUT / "disambiguation.json").write_text(json.dumps(results, indent=2))
    print("Cases, locked solution, changes, shared centers")
    for i, result in results.items():
        print(i, result["strict"], len(result["edits"]), result["crowded"])


if __name__ == "__main__":
    main()
