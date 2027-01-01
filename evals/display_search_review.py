"""Replay the compact polygon layouts with different search and reservation rules.

Run python -m evals.display_search_review after evals.display_review. This is
an offline ablation of the final repair pass. Keep the normal SVG renderer
and the four original gallery variants unchanged.
"""
import json
from dataclasses import replace
from unittest.mock import patch

from . import display_review as review
from .display_review import PLACE, OUTPUT, RUNS, compiled_diagram, svg

FINE = sorted(((x, y) for x in range(-48, 49) for y in range(-48, 49)
               if x*x + y*y <= 48**2), key=lambda p: p[0]**2 + p[1]**2)


def _repair(obs, polygons, *, retry, fine, release, rank):
    score = PLACE(obs, polygons, retry=retry)
    blocked = [lp for lp in obs.labels
               if lp.free_origin and lp.text.startswith(("△", "Δ"))
               and not svg._free_slot_clear(lp, lp.x, lp.y, obs)]
    if release:
        pending = {id(lp) for lp in blocked}
        reserved = replace(obs, labels=[lp for lp in obs.labels if id(lp) not in pending])
    else:
        reserved = obs
    offsets = FINE if fine else svg._FREE_OFFSETS
    for lp in sorted(blocked, key=lambda item: -item.width_est):
        ox, oy = lp.free_origin
        candidates = []
        for dx, dy in offsets:
            if svg._free_slot_clear(lp, ox + dx, oy + dy, reserved):
                candidates.append((ox + dx, oy + dy))
                if not rank:
                    break
        if candidates:
            def clearance(point):
                box = svg._label_box_at(lp, *point, lp.anchor)
                # Count half-pixel padding steps before encountering a stroke.
                # The candidate order breaks ties by distance to the anchor.
                for step in range(1, 9):
                    if any(svg._box_hits_segment(box, seg, shrink=-step/2)
                           for seg in obs.segments):
                        return step - 1
                return 8

            lp.x, lp.y = max(candidates, key=clearance) if rank else candidates[0]
            if release:
                reserved.labels.append(lp)
    # The existing leader prototype uses the resulting placements and ignores
    # this intermediate score. Measure the final SVG independently below.
    return score


def _render(diagram, sym, fine, release, rank):
    def repair(obs, polygons, *, retry):
        return _repair(obs, polygons, retry=retry, fine=fine, release=release, rank=rank)

    with patch.object(review, "PLACE", repair), patch.object(svg, "_place_free_text", review._leaders), \
            patch.object(svg, "_draw_leader", review._draw):
        return svg._ir_to_svg_impl(diagram, sym, factor=1.5)[0]


def main():
    rows = [json.loads(line) for run in RUNS for line in (run / "records.jsonl").read_text().splitlines()]
    OUTPUT.mkdir(exist_ok=True)
    results = {}
    for i in review.CASES:
        if "polygon-diagonals" not in rows[i]["scenario_id"]:
            continue
        diagram, sym = compiled_diagram(rows[i]["diagram_ir"])
        results[i] = {}
        for mode, fine, release in [("baseline", False, False), ("repeat", False, False),
                                    ("fine", True, False),
                                    ("release", False, True), ("both", True, True),
                                    ("ranked", True, True)]:
            if mode == "baseline":
                data = (OUTPUT / f"{i}-500-Leaders.svg").read_text()
            else:
                data = _render(diagram, sym, fine, release, mode == "ranked")
                (OUTPUT / f"{i}-search-{mode}.svg").write_text(data)
            results[i][mode] = review._measure(data, 500)
        print(i, {mode: m["leaders"] for mode, m in results[i].items()}, flush=True)
    (OUTPUT / "search.json").write_text(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
