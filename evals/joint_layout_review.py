"""Compare new fixed-width placement with the archived display review.

Run python -m evals.joint_layout_review with the original display-size
gallery (commit 2326586) available. Never regenerate its baseline in place.
"""
import json

from .display_review import CASES, RUNS, OUTPUT, _measure, compiled_diagram, svg


def main():
    rows = [json.loads(line) for run in RUNS for line in (run / "records.jsonl").read_text().splitlines()]
    out = OUTPUT / "joint"
    out.mkdir(exist_ok=True)
    results = {}
    page = ['''<!doctype html><meta charset="utf-8"><title>Joint placement at 730 px</title>
<style>body{margin:24px;font:16px system-ui;background:#edf2f6;color:#15334b}
main{display:grid;grid-template-columns:repeat(auto-fit,760px);gap:16px}
article{background:white;padding:15px;border-radius:10px}h3{margin:0}
nav{position:sticky;top:0;background:#15334b;padding:14px}a{color:white;margin:8px}
section{scroll-margin-top:64px}</style>
<h1>Joint placement at 730 px</h1>
<p>Each drawing uses the same geometry and type size. Dashed lines connect external labels to their anchors.</p>''']
    page.append("<nav>Jump to case " + "".join(f'<a href="#c{i}">{i}</a>' for i in CASES) + "</nav>")
    for i in CASES:
        diagram, sym = compiled_diagram(rows[i]["diagram_ir"])
        results[i] = {}
        page.append(f'<section id="c{i}"><h2>Case {i}</h2><main>')
        for label, mode in (("Compact", "Compact"), ("Original callouts", "Leaders"),
                            ("Intermediate placement without callouts", "Joint"), ("Joint placement with callouts", "Guided")):
            if mode in ("Compact", "Leaders"):
                data = (OUTPUT / f"{i}-500-{mode}.svg").read_text()
            else:
                data, score = svg._ir_to_svg_impl(
                    diagram, sym, factor=1.5, allow_leaders=mode == "Guided")
                if mode == "Guided":
                    assert score == (0, 0), (i, score)
            name = f"{i}-{mode}.svg"
            (out / name).write_text(data)
            m = results[i][mode] = _measure(data, 730)
            if mode == "Guided":
                assert m["correct"] == m["names"] and not m["overlaps"] and not m["stroke_hits"], (i, m)
            faces = f' · {m["correct"]}/{m["names"]} triangles' if m["names"] else ""
            page.append(f'''<article><h3>{label}</h3><p>{m["leaders"]} callouts · {m["overlaps"]} overlaps
 · {m["stroke_hits"]} stroke hits{faces}</p><img alt="{label} for {i}" src="{name}"></article>''')
        page.append("</main></section>")
    for mode in ("Compact", "Leaders", "Joint", "Guided"):
        print(mode, {k: sum(r[mode][k] for r in results.values())
                     for k in ("leaders", "overlaps", "stroke_hits", "correct", "names")})
    (out / "index.html").write_text("\n".join(page))
    (out / "results.json").write_text(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
