"""Label-placement regression report: re-render stored figures and measure how well each label
stays attached to what it labels, so a change to the label placement (or a comparison of two
commits) is judged on real figures, not only on hand-made ones. No model calls: every record in
the eval results carries its ``diagram_ir``.

    # measure with the code in this checkout
    python -m evals.label_report run --results evals/results --sample 300 --out after.json
    # measure with another checkout's geometry_diagrams (a `git worktree add` of the old commit)
    python -m evals.label_report run --results evals/results --sample 300 --out before.json \\
        --code-root /path/to/old/worktree
    python -m evals.label_report compare before.json after.json

The measurement reads only the SVG (``measure_svg``): a label's ``data-bbox``/``data-for``/
``data-role`` and, for what it labels, the drawn lines' ``data-endpoints`` and pixel ends, the
circles' ``data-center`` and the drawn points. So it works on the output of any version of the
renderer. A label is *unmeasured* when what it labels has no drawn pixel position (an undrawn
point with no incident drawn line, an arc).

Measures per figure:

- ``point_on_dot``: a point label whose box is closer to its point than the dot plus a hair;
- ``point_nearer_dot``: a point label closer to another drawn dot than to its owner
  (ties within SVG rounding tolerance ignored);
- ``point_ambiguous``: a tie or a lead of less than 6 px over another drawn dot,
  counted separately from ``point_nearer_dot``. Review these visually since a
  wide coordinate label can be centered on its owner and span other points;
- ``label_on_other_dot``: a label box intersecting a drawn dot other than its own,
  counted once per label regardless of the number of dots;
- ``label_on_line``: a label crossed by a straight stroke, including polygon edges,
  counted once per label (includes ``angle_on_line``);
- ``point_far``: a point label whose box is more than ``POINT_MAX_GAP`` px from its point;
- ``segment_far``: a straight segment's label whose centre is more than ``SEGMENT_MAX_DRIFT`` px
  from the segment's line, or whose projection falls well past either end;
- ``angle_far``: an angle label whose box is more than ``ANGLE_MAX_GAP`` px from its vertex;
- ``angle_on_line``: an angle label whose box is crossed by a drawn straight line;
- ``angle_on_mark``: an angle label whose box covers the stroke of a drawn angle-mark arc;
- ``arc_far``: an arc's or sector's label (``label-segment``/``label-along-arc`` naming a drawn
  circular arc or sector) whose box is more than ``ARC_MAX_GAP`` px from the arc's curve;
- ``arc_on_curve``: such a label whose box covers the arc's curve;
- ``radius_far``: a label on a radius (a drawn segment from a circle's centre to the circle) that
  fails the ``segment_far`` test (a subset of ``segment_far``, counted separately);
- ``radius_on_circle``: a radius label whose box straddles the circle's ring;
- ``label_overlaps``: pairs of label boxes that overlap.

These thresholds are the ones ``to_svg`` uses to re-attach a label (``_POINT_LABEL_MIN_GAP``,
``_POINT_LABEL_MAX_GAP``, ``_SEGMENT_LABEL_MAX_DRIFT``); they are repeated here so the report does
not depend on the code under test.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

POINT_MIN_GAP = 4.0       # px, box to point: closer covers the dot (radius 2.5)
POINT_MAX_GAP = 20.0
POINT_LABEL_LEAD = 6.0
SEGMENT_MAX_DRIFT = 20.0
SEGMENT_T_RANGE = (-0.15, 1.15)
ANGLE_MAX_GAP = 45.0      # px, box to vertex: the label stand-off is at most ~30 px from the vertex
ARC_MAX_GAP = 20.0        # px, box to the arc's curve
_RADIUS_TOL = 1.5         # px: a segment is a radius when it joins a circle's centre to a point this near the ring
_MEASURES = ("point_on_dot", "point_far", "segment_far", "angle_far", "angle_on_line", "angle_on_mark",
             "arc_far", "arc_on_curve", "radius_far", "radius_on_circle", "label_overlaps",
             "point_nearer_dot", "point_ambiguous", "label_on_other_dot", "label_on_line")


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _gap_to_point(box: tuple[float, float, float, float], px: float, py: float) -> float:
    return math.hypot(max(box[0] - px, 0.0, px - box[2]), max(box[1] - py, 0.0, py - box[3]))


def _box_hits_segment(box: tuple[float, float, float, float], seg: tuple[float, float, float, float],
                      shrink: float = 0.5) -> bool:
    """Does the segment cross the box (shrunk by ``shrink`` px a side)? Liang-Barsky clipping."""
    x0, y0, x1, y1 = box[0] + shrink, box[1] + shrink, box[2] - shrink, box[3] - shrink
    if x1 <= x0 or y1 <= y0:
        return False
    ax, ay, bx, by = seg
    t0, t1 = 0.0, 1.0
    for p, q in ((ax - bx, ax - x0), (bx - ax, x1 - ax), (ay - by, ay - y0), (by - ay, y1 - ay)):
        if abs(p) < 1e-12:
            if q < 0:
                return False
            continue
        t = q / p
        if p < 0:
            t0 = max(t0, t)
        else:
            t1 = min(t1, t)
        if t0 > t1:
            return False
    return True


def _arc_samples(cx: float, cy: float, r: float, a0: float, extent: float, sweep: int) -> list[tuple[float, float]]:
    """Points about every 2 px along an arc from angle ``a0`` (screen atan2) through ``extent`` radians
    (sweep flag 0: angle decreases, 1: increases)."""
    n = max(2, int(abs(extent) * r / 2.0) + 1)
    sgn = 1.0 if sweep else -1.0
    return [(cx + r * math.cos(a0 + sgn * extent * k / n), cy + r * math.sin(a0 + sgn * extent * k / n))
            for k in range(n + 1)]


_PATH_ARC = re.compile(
    r"^M\s*([-\d.]+)[ ,]([-\d.]+)\s*(?:L\s*([-\d.]+)[ ,]([-\d.]+)\s*)?"
    r"A\s*([-\d.]+)[ ,]([-\d.]+)\s+[-\d.]+\s+([01])[ ,]\s*([01])\s+([-\d.]+)[ ,]([-\d.]+)")


def _parse_arc_path(d: str, center: tuple[float, float] | None = None) -> list[tuple[float, float]] | None:
    """Sample points of the circular arc in a path ``d`` (``M s A r r 0 large sweep e``, or a sector's
    ``M c L s A ...``); ``center`` is the arc's centre when known (an angle mark's vertex). None when
    the path is not a circular arc this can read."""
    m = _PATH_ARC.match(d.strip())
    if m is None:
        return None
    mx, my, lx, ly, rx, ry, large, sweep, ex, ey = m.groups()
    rx, ry, large, sweep = float(rx), float(ry), int(large), int(sweep)
    if abs(rx - ry) > 0.05 or rx <= 0:
        return None
    start = (float(lx), float(ly)) if lx is not None else (float(mx), float(my))
    end = (float(ex), float(ey))
    if lx is not None:
        center = (float(mx), float(my))
    candidates: list[tuple[float, float]] = []
    if center is not None:
        candidates = [center]
    else:
        mid = ((start[0] + end[0]) / 2, (start[1] + end[1]) / 2)
        chord = math.hypot(end[0] - start[0], end[1] - start[1])
        if chord < 1e-9 or chord > 2 * rx + 1e-6:
            return None
        h = math.sqrt(max(rx * rx - (chord / 2) ** 2, 0.0))
        ux, uy = -(end[1] - start[1]) / chord, (end[0] - start[0]) / chord
        candidates = [(mid[0] + ux * h, mid[1] + uy * h), (mid[0] - ux * h, mid[1] - uy * h)]
    for c in candidates:
        a0 = math.atan2(start[1] - c[1], start[0] - c[0])
        a1 = math.atan2(end[1] - c[1], end[0] - c[0])
        extent = ((a1 - a0) if sweep else (a0 - a1)) % (2 * math.pi)
        if (extent > math.pi) == bool(large) or len(candidates) == 1:
            return _arc_samples(c[0], c[1], rx, a0, extent, sweep)
    return None


def _box_to_points_gap(box: tuple[float, float, float, float], pts: list[tuple[float, float]]) -> float:
    return min(_gap_to_point(box, x, y) for x, y in pts)


def _radius_ring(seg: str, seg_ends: dict[str, tuple[str, str]], circles: dict[str, tuple[float, float, float]],
                 points: dict[str, tuple[float, float]]) -> tuple[float, float, float] | None:
    """The (cx, cy, r) of the circle ``seg`` is a radius of (centre at one end, the other end on the
    ring), or None."""
    ends = seg_ends.get(seg)
    if ends is None:
        return None
    for c, p in (ends, ends[::-1]):
        if c in circles and p in points:
            cx, cy, r = circles[c]
            if abs(math.hypot(points[p][0] - cx, points[p][1] - cy) - r) <= _RADIUS_TOL:
                return cx, cy, r
    return None


def _box_straddles_ring(box: tuple[float, float, float, float], cx: float, cy: float, r: float) -> bool:
    near = _gap_to_point(box, cx, cy)
    far = max(math.hypot(x - cx, y - cy) for x in (box[0], box[2]) for y in (box[1], box[3]))
    return near < r < far


def measure_svg(svg: str) -> dict[str, Any]:
    """The label measurements of one rendered SVG (see the module docstring)."""
    root = ET.fromstring(svg)
    points: dict[str, tuple[float, float]] = {}
    dots: dict[str, float] = {}  # Only explicitly drawn points have a dot radius.
    lines: dict[str, tuple[float, float, float, float]] = {}
    labels: list[dict[str, Any]] = []
    seg_ends: dict[str, tuple[str, str]] = {}
    pix_lines: list[tuple[float, float, float, float]] = []
    arcs: dict[str, list[tuple[float, float]]] = {}
    circles: dict[str, tuple[float, float, float]] = {}   # centre point id -> (cx, cy, r)
    angle_marks: list[tuple[str, str]] = []                 # (data-angle, path d)
    for el in root.iter():
        tag, a = _local(el.tag), el.attrib
        role = a.get("data-role", "")
        if role.startswith("label-") and "data-bbox" in a:
            x0, y0, x1, y1 = (float(v) for v in a["data-bbox"].split(","))
            labels.append({"role": role, "for": a.get("data-for", ""), "text": a.get("data-label-text", ""),
                           "bbox": (x0, y0, x1, y1)})
        elif tag == "circle" and a.get("data-type") == "point":
            points[a["data-ir-id"]] = (float(a["cx"]), float(a["cy"]))
            dots[a["data-ir-id"]] = float(a.get("r", 0))
        elif tag == "circle" and "data-center" in a:
            points.setdefault(a["data-center"], (float(a["cx"]), float(a["cy"])))
        elif tag == "line" and a.get("data-type") == "segment" and "data-endpoints" in a:
            p, q = a["data-endpoints"].split(",")
            x1, y1, x2, y2 = (float(a[k]) for k in ("x1", "y1", "x2", "y2"))
            points.setdefault(p, (x1, y1))
            points.setdefault(q, (x2, y2))
            lines[a["data-ir-id"]] = (x1, y1, x2, y2)
            seg_ends[a["data-ir-id"]] = (p, q)
        if tag == "line" and a.get("data-type") in ("segment", "line", "ray") and "x1" in a:
            pix_lines.append(tuple(float(a[k]) for k in ("x1", "y1", "x2", "y2")))  # type: ignore[arg-type]
        elif tag == "polygon" and "points" in a and a.get("data-role") is None:
            nums = [float(v) for v in re.findall(r"[-\d.]+", a["points"])]
            pp = list(zip(nums[0::2], nums[1::2]))
            pix_lines.extend((*pp[i], *pp[(i + 1) % len(pp)]) for i in range(len(pp)))
        elif tag == "polyline" and "points" in a:
            nums = [float(v) for v in re.findall(r"[-\d.]+", a["points"])]
            pp = list(zip(nums[0::2], nums[1::2]))
            pix_lines.extend((*pp[i], *pp[i + 1]) for i in range(len(pp) - 1))
        if tag == "path" and a.get("data-type") in ("arc", "sector") and "d" in a:
            samples = _parse_arc_path(a["d"])
            if samples:
                arcs[a["data-ir-id"]] = samples
        elif tag == "path" and a.get("data-role") == "mark-angle" and "d" in a:
            angle_marks.append((a.get("data-angle", ""), a["d"]))
        if tag == "circle" and a.get("data-type") == "circle" and "data-center" in a:
            circles[a["data-center"]] = (float(a["cx"]), float(a["cy"]), float(a["r"]))

    out: list[dict[str, Any]] = []
    measured = {m: 0 for m in _MEASURES}
    unmeasured = 0
    for lab in labels:
        entry = {"role": lab["role"], "for": lab["for"], "text": lab["text"]}
        bb = lab["bbox"]
        cx, cy = (bb[0] + bb[2]) / 2, (bb[1] + bb[3]) / 2
        if any(_box_hits_segment(bb, s) for s in pix_lines):
            entry["on_line"] = True
            measured["label_on_line"] += 1
        owner = points.get(lab["for"]) if lab["role"] == "label-point" else None
        # A segment endpoint or circle center can locate the owner without
        # putting any ink there. Only actual dots can compete with that owner.
        gaps = {pid: _gap_to_point(bb, *points[pid]) for pid, radius in dots.items()
                if radius > 0 and points[pid] != owner}
        hits = sorted(pid for pid, distance in gaps.items() if distance < dots[pid])
        if hits:
            entry["covered_dots"] = hits
            measured["label_on_other_dot"] += 1
        if owner is not None:
            gap = _gap_to_point(bb, *owner)
            if gaps:
                nearest = min(gaps, key=gaps.get)
                lead = gaps[nearest] - gap
                if lead < -0.02:
                    entry["nearer_dot"] = nearest
                    measured["point_nearer_dot"] += 1
                elif lead < POINT_LABEL_LEAD - 0.02:
                    entry["competing_dot"] = nearest
                    entry["lead"] = round(lead, 2)
                    measured["point_ambiguous"] += 1
            entry["gap"] = round(gap, 1)
            measured["point_on_dot"] += gap < POINT_MIN_GAP
            measured["point_far"] += gap > POINT_MAX_GAP
        elif lab["role"] == "label-segment" and lab["for"] in lines:
            ax, ay, bx, by = lines[lab["for"]]
            length = math.hypot(bx - ax, by - ay) or 1.0
            drift = abs((cx - ax) * (by - ay) - (cy - ay) * (bx - ax)) / length
            t = ((cx - ax) * (bx - ax) + (cy - ay) * (by - ay)) / length ** 2
            entry["drift"] = round(drift, 1)
            entry["t"] = round(t, 2)
            far = drift > SEGMENT_MAX_DRIFT or not SEGMENT_T_RANGE[0] <= t <= SEGMENT_T_RANGE[1]
            measured["segment_far"] += far
            ring = _radius_ring(lab["for"], seg_ends, circles, points)
            if ring is not None:
                entry["radius"] = True
                measured["radius_far"] += far
                measured["radius_on_circle"] += _box_straddles_ring(bb, *ring)
        elif lab["role"] in ("label-segment", "label-along-arc") and lab["for"] in arcs:
            curve = arcs[lab["for"]]
            gap = _box_to_points_gap(bb, curve)
            entry["arc_gap"] = round(gap, 1)
            measured["arc_far"] += gap > ARC_MAX_GAP
            measured["arc_on_curve"] += gap < 0.5
        elif lab["role"] == "label-angle":
            parts = lab["for"].split(",")
            if len(parts) == 3 and parts[1] in points:
                vx, vy = points[parts[1]]
                gap = _gap_to_point(bb, vx, vy)
                entry["gap"] = round(gap, 1)
                measured["angle_far"] += gap > ANGLE_MAX_GAP
                measured["angle_on_line"] += entry.get("on_line", False)
                on_mark = False
                for ang, d in angle_marks:
                    ap = ang.split(",")
                    if len(ap) == 3 and ap[1] in points:
                        smp = _parse_arc_path(d, points[ap[1]])
                        on_mark = on_mark or (smp is not None and _box_to_points_gap(bb, smp) < 0.5)
                measured["angle_on_mark"] += on_mark
            else:
                unmeasured += 1
        elif lab["role"] in ("label-point", "label-segment"):
            unmeasured += 1
        out.append(entry)
    for i, a in enumerate(labels):
        for b in labels[:i]:
            if not (a["bbox"][2] <= b["bbox"][0] or b["bbox"][2] <= a["bbox"][0]
                    or a["bbox"][3] <= b["bbox"][1] or b["bbox"][3] <= a["bbox"][1]):
                measured["label_overlaps"] += 1
    return {"labels": out, "unmeasured": unmeasured, **measured}


def _use_code_root(code_root: str | None) -> None:
    """Import geometry_diagrams from ``code_root`` (another checkout), and refuse to go on if it
    does not: a stale PYTHONPATH silently measuring the wrong code is the failure to avoid."""
    if code_root is None:
        return
    root = str(Path(code_root).resolve())
    sys.path.insert(0, root)
    import geometry_diagrams
    where = str(Path(geometry_diagrams.__file__).resolve())
    if not Path(where).is_relative_to(root):
        raise SystemExit(f"--code-root {root}, but geometry_diagrams was imported from {where}")


def result_files(results: Path, recursive: bool) -> list[Path]:
    if results.is_file():
        return [results]
    return sorted(results.rglob("*.jsonl") if recursive else results.glob("*.jsonl"))


def load_figures(results: Path, sample: int, seed: int, *, recursive: bool = False) -> list[dict[str, Any]]:
    return _sample_files(result_files(results, recursive), sample, seed)


def _sample_files(files: list[Path], sample: int, seed: int) -> list[dict[str, Any]]:
    """Up to ``sample`` distinct stored figures from the eval result files (JSONL, or a directory
    of them): records that carry a ``diagram_ir``, deduplicated by content, a seeded sample."""
    seen: dict[str, dict[str, Any]] = {}
    for f in files:
        for line in f.read_text().splitlines():
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            ir = rec.get("diagram_ir")
            if not ir or not rec.get("svg_rendered", True):
                continue
            key = hashlib.sha1(json.dumps(ir, sort_keys=True).encode()).hexdigest()[:16]
            seen.setdefault(key, {"key": key, "scenario": rec.get("scenario_id"),
                                  "strategy": rec.get("strategy"), "diagram_ir": ir})
    figures = [seen[k] for k in sorted(seen)]
    random.Random(seed).shuffle(figures)
    return figures[:sample]


async def _render(diagram_ir: dict) -> str:
    from evals.stored_ir import load_stored_diagram
    from geometry_diagrams.ir.renderer import SVGRenderer
    from geometry_diagrams.strategies.ir_pipeline import run_ir_pipeline
    result = await run_ir_pipeline(load_stored_diagram(diagram_ir), SVGRenderer(embed_fonts=False))
    return result.svg


def run_report(figures: list[dict[str, Any]], progress: bool = True) -> dict[str, Any]:
    import asyncio
    import geometry_diagrams
    rows: dict[str, Any] = {}
    failed = 0
    for n, fig in enumerate(figures, 1):
        try:
            svg = asyncio.run(_render(fig["diagram_ir"]))
            rows[fig["key"]] = {"scenario": fig["scenario"], "strategy": fig["strategy"], **measure_svg(svg)}
        except Exception as exc:  # a stored figure the code cannot render is not a label finding
            failed += 1
            rows[fig["key"]] = {"scenario": fig["scenario"], "strategy": fig["strategy"], "error": str(exc)[:120]}
        if progress and n % 50 == 0:
            print(f"  {n}/{len(figures)}", file=sys.stderr)
    return {"code": str(Path(geometry_diagrams.__file__).resolve().parent), "figures": rows, "failed": failed}


def totals(report: dict[str, Any]) -> dict[str, int]:
    rows = [r for r in report["figures"].values() if "error" not in r]
    out = {m: sum(r.get(m, 0) for r in rows) for m in _MEASURES}
    out["figures"] = len(rows)
    out["labels"] = sum(len(r["labels"]) for r in rows)
    return out


def _measured_keys(report: dict) -> set[str]:
    return {key for key, row in report["figures"].items() if "error" not in row}


def compare(before: dict[str, Any], after: dict[str, Any], show: int = 8) -> str:
    """A text diff of two reports over the figures both rendered."""
    old, new = _measured_keys(before), _measured_keys(after)
    common = sorted(old & new)
    lines = [f"figures compared: {len(common)} (before: {before['code']}, after: {after['code']})"]
    movers: dict[str, list[tuple[int, str]]] = {m: [] for m in _MEASURES}
    for m in _MEASURES:
        if any(m not in report["figures"][k] for report in (before, after) for k in common):
            lines.append(f"  {m}: unavailable in one or both reports")
            continue
        b = sum(before["figures"][k].get(m, 0) for k in common)
        a = sum(after["figures"][k].get(m, 0) for k in common)
        better = sum(1 for k in common if after["figures"][k].get(m, 0) < before["figures"][k].get(m, 0))
        worse = sum(1 for k in common if after["figures"][k].get(m, 0) > before["figures"][k].get(m, 0))
        lines.append(f"  {m:15} {b:5} -> {a:5}  ({a - b:+d})   figures better {better}, worse {worse}")
        for k in common:
            d = after["figures"][k].get(m, 0) - before["figures"][k].get(m, 0)
            if d:
                movers[m].append((d, k))
    for m in _MEASURES:
        worst = sorted(movers[m], reverse=True)[:show]
        if worst and worst[0][0] > 0:
            lines.append(f"  worse on {m}: " + ", ".join(
                f"{after['figures'][k]['scenario']}[{k[:6]}] {d:+d}" for d, k in worst if d > 0))
    missing = old - after["figures"].keys()
    lost = old - new - missing
    if lost:
        lines.append(f"new render failures ({len(lost)}): " + ", ".join(
            f"{before['figures'][k]['scenario']}[{k[:6]}]" for k in sorted(lost)[:show]))
    if missing:
        lines.append(f"previously measured figures absent ({len(missing)}): " + ", ".join(sorted(missing)[:show]))
    only = len(set(before["figures"]) ^ set(after["figures"]))
    if only or before["failed"] or after["failed"]:
        lines.append(f"  not compared: {only} figure(s) in one report only; render failures before {before['failed']}, "
                     f"after {after['failed']}")
    return "\n".join(lines)


def _revision(code: str) -> str | None:
    try:
        return subprocess.check_output(
            ["git", "-C", code, "rev-parse", "HEAD"], text=True, stderr=subprocess.DEVNULL,
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def _write_report(report: dict, out: Path) -> None:
    out.write_text(json.dumps(report))
    counts = totals(report)
    print(f"{counts['figures']}/{len(report['figures'])} figures measured, {report['failed']} failed; "
          f"code {report['code']}; totals {counts}")
    if not counts["figures"]:
        raise SystemExit(f"No figures measured. See {out} for diagnostics.")


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    run = sub.add_parser("run", help="render stored figures and write a report")
    run.add_argument("--results", type=Path, default=Path("evals/results"))
    run.add_argument("--recursive", action="store_true", help="include JSONL files in nested directories")
    run.add_argument("--sample", type=int, default=300)
    run.add_argument("--seed", type=int, default=0)
    run.add_argument("--out", type=Path, required=True)
    run.add_argument("--shard", help="K/N: measure only every N-th sampled figure starting at K (merge the shards "
                                     "with `merge`), to use several cores")
    run.add_argument("--code-root", help="a checkout whose geometry_diagrams to measure instead of this one")
    merge = sub.add_parser("merge", help="combine shard reports into one")
    merge.add_argument("--out", type=Path, required=True)
    merge.add_argument("shards", type=Path, nargs="+")
    cmp_ = sub.add_parser("compare", help="diff two reports")
    cmp_.add_argument("before", type=Path)
    cmp_.add_argument("after", type=Path)
    args = ap.parse_args(argv)
    if args.cmd == "run":
        _use_code_root(args.code_root)
        if args.sample < 1:
            ap.error("--sample must be positive")
        files = result_files(args.results, args.recursive)
        figures = _sample_files(files, args.sample, args.seed)
        if args.shard:
            try:
                k, n = map(int, args.shard.split("/"))
                if not 0 <= k < n:
                    raise ValueError
            except ValueError:
                ap.error("--shard must be K/N with 0 <= K < N")
            figures = figures[k::n]
        report = run_report(figures)
        report["inputs"] = {
            "files": [str(f) for f in files], "seed": args.seed, "sample": args.sample,
            "recursive": args.recursive, "revision": _revision(report["code"]),
        }
        report["shard"] = args.shard
        _write_report(report, args.out)
    elif args.cmd == "merge":
        reports = [json.loads(p.read_text()) for p in args.shards]
        first = reports[0]
        rows = {}
        for report in reports:
            if report["code"] != first["code"] or report.get("inputs") != first.get("inputs"):
                ap.error("cannot merge reports from different inputs or code revisions")
            if rows.keys() & report["figures"].keys():
                ap.error("cannot merge overlapping shards")
            rows.update(report["figures"])
        merged = {"code": first["code"], "inputs": first.get("inputs"), "figures": rows,
                  "failed": sum("error" in row for row in rows.values())}
        _write_report(merged, args.out)
    else:
        before, after = (json.loads(path.read_text()) for path in (args.before, args.after))
        print(compare(before, after))
        if not _measured_keys(before) & _measured_keys(after):
            raise SystemExit("No successfully measured figures in common.")


if __name__ == "__main__":
    main()
