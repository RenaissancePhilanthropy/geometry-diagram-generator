"""Offline display-width comparison on the ten oversized Luna examples.

Run with python -m evals.display_review from the project root. The leader
prototype patches internal helpers for one render at a time in this process.
"""
import csv
import itertools
import json
import math
import statistics
from html import escape
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree as ET

from geometry_diagrams.ir import to_svg as svg
from geometry_diagrams.ir.label_bounds import find_out_of_bounds_labels
from .label_report import measure_svg
from .stored_ir import compiled_diagram

RUNS = [Path(f"evals/results/luna-{run}-20261231") for run in ("holdout", "short")]
OUTPUT = RUNS[-1] / "display-size"
CASES = (73, 225, 226, 309, 378, 443, 492, 537, 568, 647)
WIDTHS = (400, 500, 700)
PLACE = svg._place_free_text
DRAW = svg._draw_leader


def _findings(obs):
    """Inspect placements before serialization loses the intended note anchors."""
    for label in obs.labels:
        box = svg._label_bbox(label)
        overlap = any(other is not label and svg._bboxes_overlap(box, svg._label_bbox(other))
                      for other in obs.labels)
        reasons = ["label overlap"] if overlap else []
        if any(svg._box_hits_segment(box, seg) for seg in obs.segments):
            reasons.append("stroke through text box")
        if label.free_origin is not None and not label.leader:
            if svg._crosses_boundary(label.free_origin, label.x, label.y, obs):
                reasons.append("crossed boundary")
            if not reasons and not svg._free_slot_clear(label, label.x, label.y, obs):
                reasons.append("tight clearance")
        if reasons:
            yield dict(text=label.text, box=box, anchor=label.free_origin, reasons=reasons)


def _compact(diagram, sym):
    findings = []

    def inspect(obs, polygons, *, retry):
        score = PLACE(obs, polygons, retry=retry)
        findings.extend(_findings(obs))
        return score

    with patch.object(svg, "_place_free_text", inspect):
        data, _ = svg._ir_to_svg_impl(diagram, sym, factor=1.5)
    return data, findings


def _overlay(data, findings):
    viewbox = ET.fromstring(data).attrib["viewBox"]
    parts = [f'<svg class="audit" viewBox="{viewbox}" aria-label="Compact label warnings">']
    for finding in findings:
        l, t, r, b = finding["box"]
        reasons = finding["reasons"]
        color = {"tight clearance": "#2265ad", "crossed boundary": "#a85a00"}.get(
            reasons[0], "#c21846")
        title = escape(finding["text"] + " — " + ", ".join(reasons))
        parts.append(f'<g stroke="{color}" fill="{color}"><title>{title}</title>')
        if "crossed boundary" in reasons:
            x, y = finding["anchor"]
            parts.append(f'<line x1="{x}" y1="{y}" x2="{(l+r)/2}" y2="{(t+b)/2}" '
                         f'stroke-dasharray="3 2"/><circle cx="{x}" cy="{y}" r="3"/>')
        parts.append(f'<rect x="{l}" y="{t}" width="{r-l}" height="{b-t}" '
                     'stroke-width="1.5" fill-opacity=".12"/></g>')
    return "".join(parts) + "</svg>"


def _leaders(obs, polygons, *, retry):
    score = PLACE(obs, polygons, retry=retry)
    routes = []
    for label in obs.labels:
        if label.free_origin is None or svg._free_slot_clear(label, label.x, label.y, obs):
            continue
        ox, oy = label.free_origin
        for radius, i in itertools.product(range(12, 121, 4), range(24)):
            x = ox + radius * math.cos(i * math.pi / 12)
            y = oy + radius * math.sin(i * math.pi / 12)
            if not svg._segment_slot_clear(label, x, y, obs):
                continue
            box = svg._label_box_at(label, x, y, label.anchor)
            if any(svg._box_hits_segment(box, seg, shrink=-2) for seg in routes):
                continue
            if any(svg._bbox_gap_to_point(box, *p) < 5 for p in obs.drawn_points):
                continue
            l, t, r, b = box
            ex, ey = min(max(l, ox), r), min(max(t, oy), b)
            if math.hypot(ex - ox, ey - oy) < 6:
                continue
            route = (ox, oy, ex, ey)
            if any(svg._box_hits_segment(svg._label_bbox(other), route, shrink=-1)
                   for other in obs.labels if other is not label):
                continue
            label.x, label.y, label.leader = x, y, route
            label.attrs["data-guide"] = str(len(routes))
            routes.append(route)
            break
    return score


def _draw(root, label):
    if "data-guide" not in label.attrs:
        return DRAW(root, label)
    coords = dict(zip(("x1", "y1", "x2", "y2"), map(str, label.leader)))
    ET.SubElement(root, "line", {
        **coords, "data-guide": label.attrs["data-guide"], "data-role": "note-leader",
        "stroke": "#405C72", "stroke-dasharray": "3 2", "stroke-width": "1",
    })


def _inside(box, face):
    for x, y in itertools.product(box[::2], box[1::2]):
        turns = [(bx-ax)*(y-ay)-(by-ay)*(x-ax)
                 for (ax, ay), (bx, by) in zip(face, face[1:] + face[:1])]
        if min(turns) <= 0 <= max(turns):
            return False
    return True


def _measure(data, width):
    root = ET.fromstring(data)
    labels = root.findall(".//*[@data-bbox]")
    scale = min(width, float(root.get("width"))) / float(root.get("viewBox").split()[2])
    sizes = [float(el.get("font-size", "14")) * scale for el in labels]
    segments, faces, guides = [], [], {}
    for el in root:
        if el.tag.endswith("line"):
            seg = tuple(float(el.get(k)) for k in ("x1", "y1", "x2", "y2"))
            if el.get("data-guide"):
                guides[el.get("data-guide")] = seg[:2]
            else:
                segments.append(seg)
        if el.tag.endswith("polygon"):
            pts = [tuple(map(float, p.split(","))) for p in el.get("points").split()]
            segments.extend(a+b for a, b in zip(pts, pts[1:] + pts[:1]))
            # The stored polygon panels are fans from A, with labels in
            # vertex order. Fail loudly if a new record breaks that assumption.
            for j in range(1, len(pts)-1):
                expected = ("△" + str(j), "△A" + chr(65+j) + chr(66+j))
                faces.append((expected, [pts[0], pts[j], pts[j+1]]))
    hits = correct = names = 0
    for el in labels:
        box = tuple(map(float, el.get("data-bbox").split(",")))
        hits += any(svg._box_hits_segment(box, seg) for seg in segments)
        if el.get("data-label-text").startswith("△"):
            anchor = guides.get(el.get("data-guide"))
            expected, face = faces[names]
            assert el.get("data-label-text") in expected
            correct += _inside(anchor * 2 if anchor else box, face)
            names += 1
    assert names in (0, 9)
    assert not find_out_of_bounds_labels(data)
    return dict(font_min=min(sizes), font_median=statistics.median(sizes),
                overlaps=measure_svg(data)["label_overlaps"], stroke_hits=hits,
                leaders=len(guides), correct=correct, names=names,
                height=round(scale * float(root.get("viewBox").split()[3])))


def main():
    rows = [json.loads(line) for run in RUNS for line in (run / "records.jsonl").read_text().splitlines()]
    OUTPUT.mkdir(exist_ok=True)
    stats = []
    warnings = {}
    html = ['''<!doctype html><meta charset="utf-8"><title>Diagram layout review</title>
<style>body{font:16px system-ui;margin:24px;color:#17324a;background:#eef2f6}
nav{position:sticky;top:0;background:#17324a;color:white;padding:12px;z-index:1}
article{display:grid;gap:16px;justify-content:start}section{background:white;padding:10px}
h3{margin:4px}p{font-size:14px}img{display:block;margin:auto}button{padding:6px 12px}
figure{margin:0;position:relative}.audit{position:absolute;inset:0;width:100%;height:100%}
.hide .audit{display:none}.key{font-size:14px;margin-top:8px}</style>
<nav>Display width　<button onclick="show(400)">400 px</button>
<button onclick="show(500)">500 px</button> <button onclick="show(700)">700 px</button>
<label><input type="checkbox" checked onchange="document.body.classList.toggle('hide',!this.checked)">
Show compact warnings</label>
<div class="key">Red = overlap or stroke through box · Amber = crossed boundary · Blue = tight clearance
· Dot = intended anchor · Hover over boxes for details</div></nav>
<script>function show(w){document.querySelectorAll('main').forEach(m=>m.hidden=m.id!=w)}</script>''']
    pages = {w: [] for w in WIDTHS}
    for i in CASES:
        d, sym = compiled_diagram(rows[i]["diagram_ir"])
        normal = svg.ir_to_svg(d, sym)
        compact, warnings[i] = _compact(d, sym)
        with patch.object(svg, "_place_free_text", _leaders), patch.object(svg, "_draw_leader", _draw):
            leaders = svg._ir_to_svg_impl(d, sym, factor=1.5)[0]
        for width, page in pages.items():
            page.append(f'<h2>Case {i} · {width} px</h2><article style="grid-template-columns:repeat(2,{width+20}px)">')
            for mode, data in [("Current", normal), ("Compact", compact), ("Leaders", leaders),
                               ("Reflow", svg.ir_to_svg(d, sym, display_width_px=width))]:
                filename = f"{i}-{width}-{mode}.svg"
                (OUTPUT / filename).write_text(data)
                m = _measure(data, width)
                stats.append(dict(case=i, width=width, mode=mode, **m))
                overlay = _overlay(data, warnings[i]) if mode == "Compact" else ""
                page.append(f'''<section><h3>{mode}</h3>
<p>Median {m["font_median"]:.1f} px · {m["overlaps"]} overlaps · {m["stroke_hits"]} stroke hits</p>
<figure><img style="max-width:{width}px" src="{filename}" alt="Case {i} {mode}">{overlay}</figure></section>''')
            page.append("</article>")
        print(i, flush=True)
    for w in WIDTHS:
        for mode in ("Current", "Compact", "Leaders", "Reflow"):
            subset = [r for r in stats if r["width"] == w and r["mode"] == mode]
            print(w, mode, "median px", round(statistics.median(r["font_median"] for r in subset), 2),
                  "median height", statistics.median(r["height"] for r in subset),
                  {k: sum(r[k] for r in subset)
                   for k in ("overlaps", "stroke_hits", "leaders", "correct", "names")})
    for w, page in pages.items():
        html.extend([f'<main id="{w}" {"" if w == 500 else "hidden"}>', *page, "</main>"])
    (OUTPUT / "index.html").write_text("\n".join(html))
    (OUTPUT / "compact-findings.json").write_text(json.dumps(warnings, indent=2, ensure_ascii=False))
    with (OUTPUT / "results.csv").open("w") as f:
        writer = csv.DictWriter(f, fieldnames=stats[0])
        writer.writeheader()
        writer.writerows(stats)


if __name__ == "__main__":
    main()
