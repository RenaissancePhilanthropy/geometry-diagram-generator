"""Luna free-text pilot. Preview with python -m evals.shape_association.
Pass --run for all missing arms, --refined-only for just the new arm,
or --report to review saved results without API calls.
"""
import argparse
import asyncio
from contextvars import ContextVar
from html import escape
import json
import math
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree as ET

import yaml

from . import run
from .label_report import measure_svg
from geometry_diagrams.ir.renderer import SVGRenderer
from geometry_diagrams.strategies.llm import register_model_options

MODEL = "openai-responses:gpt-6-luna"
OUTPUT = Path("evals/results/luna-shape-association")
BASE = ("Derive dependent points from the objects they lie on using intersections, transformations, "
        "or exact ratios. Only assert requested relationships the construction does not already "
        "guarantee. Preserve requested labels and marks on retry.")
GUIDANCE = ("For text naming a shape, region or face, use label_text(text, centroid_of=shape). "
            "For a subdivision or projected face, use a triangle or polygon of its existing vertices "
            "without drawing it again. Keep dimensions on their segments and use at= for captions "
            "or explicitly positioned text.")
REFINED = ("Only add requested labels and captions. For a requested shape, region or face name, "
           "use label_text(text, centroid_of=shape). For a subdivision or projected face, use its "
           "existing vertices in boundary order to define an undrawn triangle or polygon. "
           "Keep dimensions on their segments. Use at= for captions, explicit positions and a "
           "plane's name, placing the latter just inside a clear corner away from lines and points.")
ARMS = {"short": BASE, "shape": BASE + "\n" + GUIDANCE, "refined": BASE + "\n" + REFINED}
ARM = ContextVar("arm")
CURRICULUM = [
    "geo-m1-t1-l1-tt-labeled-diagram-1",
    "geo-m2-t2-l3-a32-polygon-diagonals-1",
    "geo-m4-t2-l1-a13-right-oblique-prisms-1",
    "geo-m4-t2-l1-a11-rotation-solids-1",
    "geo-m4-t2-l3-a34-composite-solids-1",
]
FRESH = [
    dict(id="split", required_labels=["Orchard", "Meadow"],
         prompt="Draw a long rectangle ABCD with diagonal AC. Label triangle ABC Orchard and "
                "triangle ACD Meadow. Label all four vertices."),
    dict(id="faces", required_labels=["Front", "Top", "Side"],
         prompt="Draw a rectangular box in perspective showing the front, top and right faces. "
                "Label these faces Front, Top and Side respectively. Use dashed lines for hidden edges."),
    dict(id="sectors", required_labels=["Blue", "Gold", "Green"],
         prompt="Divide a circle into three sectors of 60°, 120° and 180°. Label the sectors "
                "Blue, Gold and Green respectively. Write Key below the circle as a caption."),
]


def selection():
    suite = yaml.safe_load(Path("evals/scenarios_geometry_curriculum.yaml").read_text())
    by_id = {s["id"]: s for s in run._validate_scenarios(suite, strict=True)}
    return [by_id[key] for key in CURRICULUM] + FRESH


def records():
    path = OUTPUT / "records.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


async def generate(cases, arms=None):
    arms = tuple(ARMS if arms is None else arms)

    class Pilot(run._STRATEGY_MAP["python_full"]):
        async def run(self, *args, **kwargs):
            return await super().run(*args, extra_instructions=ARMS[ARM.get()], **kwargs)

    register_model_options(MODEL, kwargs=dict(use_responses_api=True, reasoning_effort="low", max_tokens=8192))
    previous = records()
    done = {(r["scenario_id"], r["repeat_index"], r["arm"]) for r in previous}
    spent = sum(r["cost_usd"] for r in previous)
    limit = asyncio.Semaphore(4)

    async def trial(case, repeat, arm):
        nonlocal spent
        async with limit:
            if (case["id"], repeat, arm) in done or spent >= .07:
                return
            ARM.set(arm)
            row = await run.run_scenario(case, "python_full", MODEL, repeat, OUTPUT / arm,
                                         "geometry_curriculum" if case["id"] in CURRICULUM else "association",
                                         renderer=SVGRenderer(), enable_cache=True)
            if not row.get("cost_usd"):
                raise RuntimeError(str(row.get("error"))[:350] or "Unpriced generation")
            row.update(arm=arm, extra_instructions=ARMS[arm])
            spent += row["cost_usd"]
            with (OUTPUT / "records.jsonl").open("a") as f:
                print(json.dumps(row), file=f)
            print(arm, case["id"], repeat, row["gate_status"], spent, flush=True)

    OUTPUT.mkdir(parents=True, exist_ok=True)
    with patch.dict(run._STRATEGY_MAP, python_full=Pilot):
        await asyncio.gather(*(trial(case, repeat, arm) for repeat in (1, 2, 3)
                               for i, case in enumerate(cases)
                               for arm in (arms if (repeat+i) % 2 else reversed(arms))))


def metrics(row):
    svg = Path(row["svg_path"]).read_text() if row["svg_path"] else ""
    root = ET.fromstring(svg) if svg else ET.Element("svg")
    notes = root.findall(".//*[@data-role='label-free-text']")
    return dict(passed=int(row["gate_status"] == "pass"), rendered=int(bool(svg)),
                retries=row["retries"] or 0, notes=len(notes),
                owners=sum("data-centroid-of" in n.attrib or "data-shape" in n.attrib for n in notes),
                guides=sum("data-guide" in n.attrib for n in notes),
                overlaps=measure_svg(svg)["label_overlaps"] if svg else 0,
                wide=int(float(root.get("width", 0)) > 730),
                cost=row["cost_usd"])


def references(row):
    """Show which vertices a label actually names, including hidden helper faces."""
    diagram = row.get("diagram_ir") or {}
    ops = diagram.get("render", [])
    names = {op["p"]: op["text"] for op in ops if op["kind"] == "label_point" and op.get("text")}
    definitions = {obj["id"]: obj for obj in diagram.get("define", [])}
    for note in ops:
        if note["kind"] != "label_free_text":
            continue
        owner = definitions.get(note.get("corner_of") or note.get("centroid_of"))
        if owner:
            vertices = owner.get("points", [])
            if owner["kind"] == "triangle":
                vertices = [owner[k] for k in ("a", "b", "c")]
            target = ("corner of " if note.get("corner_of") else "") + owner["kind"]
            if vertices:
                target += " " + " ".join(names.get(v, v) for v in vertices)
        else:
            target = str(note.get("at"))
        yield f'{note["text"]} → {target}'


def report(cases):
    rows = {(r["scenario_id"], r["repeat_index"], r["arm"]): r for r in records()}
    page = ['''<!doctype html><meta charset="utf-8"><title>Shape label pilot</title>
<style>body{margin:2em;font:16px system-ui;background:#edf2f6;color:#15334b}
section{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:14px}article{background:white;padding:16px}
@media(max-width:900px){section{grid-template-columns:1fr}}
img{max-width:100%;display:block;margin:auto}nav a{margin-right:1em;line-height:2}</style>
<h1>Shape label pilot</h1><p>Short control, original shape guidance and refined guidance.
Click a drawing for its natural size. Each repeat uses independent samples.</p>''',
            f"<b>Shape</b><blockquote>{escape(GUIDANCE)}</blockquote>",
            f"<b>Refined</b><blockquote>{escape(REFINED)}</blockquote><nav>"]
    page.extend(f'<a href="#c{i}">{c["id"]}</a>' for i, c in enumerate(cases))
    page.append("</nav>")
    summaries = {k: [] for k in ARMS}
    for i, case in enumerate(cases):
        page.append(f'<h2 id="c{i}">{case["id"]}</h2><p>{escape(case["prompt"])}</p>')
        for repeat in (1, 2, 3):
            page.append(f'<h3>Repeat {repeat}</h3><section>')
            for arm in ARMS:
                row = rows.get((case["id"], repeat, arm))
                if not row:
                    page.append("<article>Pending</article>")
                    continue
                m = metrics(row)
                summaries[arm].append(m)
                page.append(f'<article><b>{arm} · {row["gate_status"]}</b> · '
                            f'{m["owners"]}/{m["notes"]} notes with owners · {m["guides"]} guides')
                if row["svg_path"]:
                    name = Path(row["svg_path"]).relative_to(OUTPUT)
                    page.append(f'<a href="{name}"><img src="{name}" alt="{arm}"></a>')
                labels = [escape(line) for line in references(row)]
                if labels:
                    page.append("<details><summary>Label anchors</summary>" + "<br>".join(labels) + "</details>")
                page.append("</article>")
            page.append("</section>")
    for arm, values in summaries.items():
        if values:
            print(arm, len(values), {k: sum(m[k] for m in values) for k in values[0]})
    (OUTPUT / "index.html").write_text("\n".join(page))


def corner_review():
    """Replay the saved plane drawings with only the P anchor changed."""
    from geometry_diagrams.ir.label_bounds import find_out_of_bounds_labels
    from geometry_diagrams.ir.to_svg import ir_to_svg
    from .stored_ir import compiled_diagram

    out = OUTPUT / "corners"
    out.mkdir(parents=True, exist_ok=True)
    page = ["""<!doctype html><meta charset="utf-8"><title>Plane labels</title>
<style>body{font:16px system-ui;background:#eef2f5;margin:2em}
div{display:grid;grid-template-columns:1fr 1fr;gap:10px}article{background:white;padding:1em}
img{max-width:100%;display:block;margin:auto}</style>
<h1>Plane P</h1><p>Same geometry in each pair. Distances run from the center of P
to the nearest corner in SVG pixels.</p>"""]
    planes = [r for r in records() if r["scenario_id"] == CURRICULUM[0] and r["svg_path"]]
    for row in sorted(planes, key=lambda r: (r["arm"], r["repeat_index"])):
        data = row["diagram_ir"]
        owner, = [o["id"] for o in data["define"] if o["kind"] == "polygon"]
        note, = [o for o in data["render"] if o["kind"] == "label_free_text" and o["text"] == "P"]
        note.update(at=None, centroid_of=None, corner_of=owner)
        diagram, sym = compiled_diagram(data)
        after = ir_to_svg(diagram, sym)
        name = f'{row["arm"]}{row["repeat_index"]}'
        assert not find_out_of_bounds_labels(after) and not measure_svg(after)["label_overlaps"], name
        page.append(f"<h2>{name}</h2><div>")
        for mode, svg in [("Saved", Path(row["svg_path"]).read_text()), ("Corner", after)]:
            path = out / f"{name}-{mode}.svg"
            path.write_text(svg)
            tree = ET.fromstring(svg)
            poly = tree.find(".//*[@data-type='polygon']")
            vertices = [tuple(map(float, p.split(","))) for p in poly.get("points").split()]
            note_el = tree.find(".//*[@data-label-text='P']")
            l, t, r, b = map(float, note_el.get("data-bbox").split(","))
            distance = min(math.dist(((l+r)/2, (t+b)/2), v) for v in vertices)
            if mode == "Corner":
                assert note_el.get("data-shape") == owner
                for x in (l, r):
                    for y in (t, b):
                        turns = [(u-a)*(y-c) - (v-c)*(x-a) for (a, c), (u, v)
                                 in zip(vertices, vertices[1:] + vertices[:1])]
                        assert min(turns) > 0 or max(turns) < 0, name
            page.append(f'<article>{mode} · {distance:.1f} px<img src="{path.name}"></article>')
        page.append("</div>")
    (out / "index.html").write_text("\n".join(page))
    print(f"Reviewed {len(planes)} plane drawings in {out}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--run", action="store_true")
    mode.add_argument("--refined-only", action="store_true", help="Generate only the refined arm")
    mode.add_argument("--report", action="store_true")
    mode.add_argument("--corners", action="store_true", help="Replay saved plane labels offline")
    args = parser.parse_args()
    cases = selection()
    if args.run or args.refined_only:
        asyncio.run(generate(cases, ("refined",) if args.refined_only else None))
    if args.corners:
        corner_review()
    elif args.run or args.refined_only or args.report:
        report(cases)
    else:
        print(ARMS, [case["id"] for case in cases], "3 repeats each")
