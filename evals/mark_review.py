"""Offline audit of mark claims and matching visible symbols in saved Luna SVGs."""
from __future__ import annotations

import base64
import itertools
import json
import math
from collections import Counter, defaultdict
from html import escape
from pathlib import Path
from xml.etree import ElementTree as ET

from geometry_diagrams.ir.angle_audit import _drawn_angle
from geometry_diagrams.ir.ir import AnglePoints
from geometry_diagrams.ir.to_sympy import arc_param_frame
from .stored_ir import compilation_cache, compiled_diagram

RUNS = [Path(f"evals/results/luna-{name}-20261231") for name in ("holdout", "short")]
OUTPUT = RUNS[-1] / "mark-review"
DEGREES = 1.0
RELATIVE = .005


def marks(data, sym, names):
    """Read symbols from actual strokes, with one entry per marked object."""
    strokes = Counter()
    for el in ET.fromstring(data).iter():
        a = el.attrib
        role = a.get("data-role", "")
        if role not in ("mark-right-angle", "mark-angle", "mark-segment", "mark-arc"):
            continue
        target = a.get("data-angle") or a.get("data-segment") or a.get("data-arc")
        strokes[role, target, a.get("data-group"), a.get("stroke")] += 1
    for (role, target, group, color), count in strokes.items():
        ids = target.split(",")
        # The frozen corpus has plain ticks only (no slash palette),
        # interior angles and circular arcs. Do not generalize stroke
        # counts to custom symbols or reflex angles in other collections.
        if role in ("mark-right-angle", "mark-angle"):
            kind = "right" if role == "mark-right-angle" else "angle"
            degrees = _drawn_angle(sym, AnglePoints(a=ids[0], o=ids[1], b=ids[2]))
            if degrees is None:
                raise ValueError(f"Undefined angle {target}")
            value = [degrees]
        elif role == "mark-arc":
            kind = "arc"
            _, _, r, ry, start, end = arc_param_frame(sym[target])
            if not math.isclose(r, ry):
                raise ValueError("This audit expects circular arcs")
            value = [r, math.degrees(end - start)]
        else:
            p, q = sym[target].points
            dx, dy = float(q.x - p.x), float(q.y - p.y)
            if group and group.startswith("parallel"):
                kind = "parallel"
                assert count % 2 == 0
                count //= 2
                value = [math.degrees(math.atan2(dy, dx)) % 180]
            else:
                kind = "length"
                value = [math.hypot(dx, dy)]
        yield dict(kind=kind, target=target, name=",".join(names.get(k, k) for k in ids),
                   group=group, symbol=(count, color), value=value)


def mismatch(kind, a, b):
    if kind == "parallel":
        return abs((a[0] - b[0] + 90) % 180 - 90) > DEGREES
    if kind in ("right", "angle"):
        return abs(a[0] - b[0]) > DEGREES
    return (not math.isclose(a[0], b[0], rel_tol=RELATIVE)
            or (kind == "arc" and abs(a[1] - b[1]) > DEGREES))


def review(items):
    """A pair is compared once, even if both group and appearance match."""
    for a in items:
        if a["kind"] == "right":
            yield "claim", a, None, mismatch("right", a["value"], [90])
    for a, b in itertools.combinations(items, 2):
        kind = a["kind"]
        if kind != b["kind"] or kind == "right" or a["target"] == b["target"]:
            continue
        # Explicit chevron counts can produce the same group name in two
        # distinct mark_parallel calls. Compare within and across calls separately.
        same_call = kind != "parallel" or a.get("op") == b.get("op")
        if same_call and a["group"] and a["group"] == b["group"]:
            scope = "proportional" if a["group"].startswith("proportional") else "claim"
        elif a["symbol"] == b["symbol"]:
            scope = "appearance"
        else:
            continue
        yield scope, a, b, mismatch(kind, a["value"], b["value"])


def audit(rows):
    for i, row in enumerate(rows):
        if not row["svg_path"]:
            continue
        data = Path(row["svg_path"]).read_text()
        ops = [op for op in row["diagram_ir"]["render"] if op["kind"].startswith("mark_")]
        items = []
        if ops or 'data-role="mark-' in data:
            assert all(op.get("which", "interior") == "interior" for op in ops)
            _, sym = compiled_diagram(row["diagram_ir"])
            names = {v: k for k, v in (row.get("variable_ids") or {}).items()}
            items = list(marks(data, sym, names))
        expected = sum(len(op.get("angles") or op.get("segs") or op.get("arcs")) for op in ops)
        if expected != len(items):
            raise ValueError(f"Case {i} has {expected} authored marks and {len(items)} visible targets")
        for item in items:
            if item["kind"] == "parallel":
                item["op"], = [j for j, op in enumerate(ops) if op.get("group") == item["group"]
                               and item["target"] in op.get("segs", [])]
        yield dict(case=i, scenario=row["scenario_id"], arm=row["arm"], repeat=row["repeat_index"],
                   gate=row["gate_status"],
                   prompt=row["user_prompt"], svg=row["svg_path"], expected=expected, items=items)


def summarize(records):
    counts, cases, issues = Counter(), defaultdict(set), defaultdict(set)
    for r in records:
        for scope, a, b, bad in review(r["items"]):
            key = scope, a["kind"]
            counts[key] += 1
            cases[key].add(r["case"])
            if bad:
                issues[key].add(r["case"])
    print(len(records), "figures,", sum(bool(r["items"]) for r in records), "marked")
    for key in sorted(counts):
        print(*key, counts[key], "checks in", len(cases[key]), "figures. Flagged", sorted(issues[key]))


# Manual review of the prompts and scripts in the two frozen runs.
NOTES = {
    112: "All three squares use two rays along the same altitude. Each needs one arm on the opposite side.",
    320: "The right angle is at A. The request and the square put it at C.",
    506: "The two marked angles are congruent, but neither is a right angle.",
    559: "Two constructed sides differ from the source segments whose ticks and length labels they share.",
    662: "BD misses the center. D is at 210° instead of 240°, so both pairs of arc sweeps differ.",
    237: "Both parallel calls are individually correct. The same chevron count is reused on perpendicular sides. Single ticks also connect unequal lengths.",
    674: "The same vertical segment receives both one and two chevrons. All three segments are parallel.",
}


def disposition(record, failures):
    i = record["case"]
    if "sas-similarity-included-angle" in record["scenario"] and failures:
        return "Requested correspondence", "The prompt explicitly asks for matching ticks on sides in a 1:2 ratio."
    if any(scope == "claim" for scope, _, _ in failures):
        return "Incorrect geometry", NOTES.get(i, "Inspect the marked group.")
    if any(a["kind"] in ("length", "parallel") for _, a, _ in failures):
        return "Symbol reuse", NOTES.get(i, "Distinct equal-length groups use identical tick counts on unequal segments.")
    if failures:
        return "Ungrouped angle arcs", "These arcs identify angles. The prompt does not assert pairwise equality."
    return "Overprinted marks", NOTES.get(i, "Ticks and chevrons share segment midpoints. Their geometric relations hold.")


def describe(m):
    unit = "°" if m["kind"] in ("angle", "right", "parallel") else ""
    v = m["value"]
    measure = f"{v[0]:.2f}{unit}" if len(v) == 1 else f"radius {v[0]:.2f}, sweep {v[1]:.2f}°"
    return f'{m["name"]} ({measure})'


def write_gallery(records):
    by_category = defaultdict(list)
    flagged = 0
    with (OUTPUT / "findings.jsonl").open("w") as out:
        for r in records:
            failures = [(scope, a, b) for scope, a, b, bad in review(r["items"]) if bad]
            targets = Counter(m["target"] for m in r["items"] if m["kind"] in ("length", "parallel"))
            stacked = [name for name, n in targets.items() if n > 1]
            if not failures and not stacked:
                continue
            flagged += bool(failures)
            category, note = disposition(r, failures)
            out.write(json.dumps(dict(**r, category=category, note=note, failures=failures,
                                      stacked=stacked), ensure_ascii=False) + "\n")
            image = base64.b64encode(Path(r["svg"]).read_bytes()).decode()
            details = []
            for scope, a, b in failures:
                other = describe(b) if b else "90°"
                details.append(f'{scope} · {a["kind"]} · {describe(a)} versus {other}')
            if stacked:
                details.append(f"Multiple mark sets on {len(stacked)} segment(s)")
            i = r["case"]
            by_category[category].append(f'''<article id="c{i}"><h3>Case {i} · {escape(r["arm"])} · gate {r["gate"]}</h3>
<p>{escape(note)}</p><img src="data:image/svg+xml;base64,{image}" alt="Diagram {i}">
<details open><summary>Measurements</summary><ul>{"".join(f"<li>{escape(d)}</li>" for d in details)}</ul></details>
<details><summary>Original request</summary><p>{escape(r["prompt"])}</p></details></article>''')
    count = sum(map(len, by_category.values()))
    marked = sum(bool(r["items"]) for r in records)
    page = ['''<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Mark audit</title><style>body{font:16px/1.5 system-ui;margin:24px;background:#eef3f6;color:#142e44}
section{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,440px),1fr));gap:18px}
article{background:white;border-radius:12px;padding:20px;overflow-wrap:anywhere}
img{width:100%;max-height:460px;object-fit:contain}summary{cursor:pointer;color:#12567a}
a{color:#12567a;margin-right:18px}h3{margin-top:0}</style>
<h1>Mark audit · Luna</h1>''',
            f"<p>{len(records)} saved drawings · {marked} marked · {flagged} flagged by measurement · "
            f"{count-flagged} additional examples of overprinting</p>",
            '''
<p>Angles and segment directions use degrees. Lengths use construction units. The gate is the original benchmark result.</p>''']
    for j, category in enumerate(sorted(by_category)):
        page.append(f'<a href="#s{j}">{category} ({len(by_category[category])})</a>')
    for j, category in enumerate(sorted(by_category)):
        page.extend([f'<h2 id="s{j}">{category}</h2><section>', *by_category[category], "</section>"])
    (OUTPUT / "index.html").write_text("\n".join(page))


def main():
    rows = [json.loads(line) for run in RUNS for line in (run / "records.jsonl").read_text().splitlines()]
    OUTPUT.mkdir(exist_ok=True)
    with compilation_cache(), (OUTPUT / "marks.jsonl").open("w") as out:
        for record in audit(rows):
            out.write(json.dumps(record, ensure_ascii=False) + "\n")
    records = [json.loads(line) for line in (OUTPUT / "marks.jsonl").read_text().splitlines()]
    summarize(records)
    write_gallery(records)


if __name__ == "__main__":
    main()
