"""Re-grade existing pilot JSONL records against the *current* verifier.

Use this after a hardening pass that improves coordinate resolution or
predicate semantics, to quantify how many soft_pass / fail records now
promote to strict pass without re-running any LLM calls.

For each record we re-extract coordinates from the stored ``tikz_code``
(records with TikZ), re-evaluate every property in ``tikz_checks`` whose
predicate type is implemented by ``util.tikz_geometry.validate_geometric_property``,
re-run the scenario's ``expected_properties`` on the figure recompiled from the
stored ``diagram_ir`` (every record, SVG-only ones included; point names resolve
through ``evals/property_names.py``, with the record's ``variable_ids`` when it has
them: records from before they were stored resolve by label only), and recompute ``gate_status`` with ``evals/run.py``'s own
``evals.gate.finalize_gate_status``. Edit-chain records are left alone.

Usage:
    python evals/regrade.py \\
        --input-dir evals/results/leaderboard_pilot \\
        --output-dir evals/results/leaderboard_pilot_hardened
"""
from __future__ import annotations

import argparse
import json
import shutil
import yaml
from collections import Counter
from pathlib import Path

from evals.point_checks import SOURCE_COMPILED, stale_expected_points, validate_expected_points_compiled
from evals.stored_ir import compilation_cache, compiled_diagram, load_stored_diagram
from evals.property_names import NameResolver
from evals.gate import _TIKZ_NON_PROPERTY_KEYS, drop_unevaluable_tikz_twins, finalize_gate_status
from evals.sympy_checks import _validate_properties_sympy
from geometry_diagrams.ir.ir import DiagramIR
from geometry_diagrams.ir.to_sympy import float_point_table
from geometry_diagrams.util.tikz_geometry import (
    SUPPORTED_PROPERTY_TYPES, resolve_all_coordinates, validate_geometric_property,
)

# Match the production tolerance from evals/run.py
_TIKZ_CHECK_TOLERANCE = 1e-2


# What grades a record: two definitions of one scenario id that agree on these are the same
# scenario (tags, tier or the run-time prompt wording do not change a verdict).
_GRADING_KEYS = (
    "prompt", "expected_properties", "required_labels", "structural_checks", "fail_on_warnings",
    "forbidden_labels", "required_entities", "required_canvas", "expected_points", "coordinate_tolerance",
)


class ScenarioIndex:
    """Scenario definitions by id. A record names its scenario by id and by ``benchmark`` (the
    stem of the scenario file the run used, or a custom ``--benchmark-name``); the same id in
    several files is fine when the definitions grade identically, otherwise only a record whose
    ``benchmark`` names one of the files can be graded (never a guess by file order)."""

    def __init__(self) -> None:
        self._defs: dict[str, dict[str, dict]] = {}  # id -> file stem -> scenario

    def add(self, stem: str, scenario: dict) -> None:
        self._defs.setdefault(scenario["id"], {})[stem] = scenario

    def ids(self) -> set[str]:
        return set(self._defs)

    def conflicting_ids(self) -> set[str]:
        return {sid for sid in self._defs if self._conflicts(self._defs[sid])}

    @staticmethod
    def _conflicts(defs: dict[str, dict]) -> bool:
        return len({json.dumps({k: d.get(k) for k in _GRADING_KEYS}, sort_keys=True, default=str)
                    for d in defs.values()}) > 1

    def lookup(self, scenario_id: str | None, benchmark: str | None) -> tuple[dict | None, str | None]:
        """(scenario, problem): the scenario to grade the record against, or None with why not
        (``"unknown"`` for an id in no file, ``"ambiguous"`` for an id defined differently in
        several files that the record's benchmark does not pick between)."""
        defs = self._defs.get(scenario_id or "")
        if not defs:
            return None, "unknown"
        if benchmark in defs:
            return defs[benchmark], None
        if self._conflicts(defs):
            return None, "ambiguous"
        return next(reversed(defs.values())), None


def _scenario_index(yaml_paths: list[Path]) -> ScenarioIndex:
    index = ScenarioIndex()
    for p in yaml_paths:
        scens = yaml.safe_load(p.read_text())
        if isinstance(scens, dict) and "scenarios" in scens:
            scens = scens["scenarios"]
        for s in scens or []:
            if isinstance(s, dict) and "id" in s:
                index.add(p.stem, s)
    return index


STALE_MESSAGE = "(stale: the stored diagram_ir no longer compiles, so this property was not re-checked)"


def _recompute_properties(rec: dict, scenario: dict | None) -> list[dict] | None:
    """The scenario's expected_properties re-run on the figure recompiled from the
    record's ``diagram_ir``; None when the record has no figure to re-check (the recorded
    results stay). A stored figure the current code cannot compile is *stale*: its properties
    come back skipped (``passed`` None, ``stale`` True), because the recorded verdicts were
    reached by an older verifier and gating on them would grade a figure nobody can re-check."""
    props = (scenario or {}).get("expected_properties") or []
    if not props or not rec.get("diagram_ir"):
        return None
    try:
        diagram, sym = compiled_diagram(rec["diagram_ir"])
    except Exception as exc:
        reason = f"{type(exc).__name__}: {str(exc)[:120]}"
        return [
            {"name": p.get("name"), "type": p.get("type"), "passed": None, "skipped": True, "stale": True,
             "message": STALE_MESSAGE, "stale_reason": reason}
            for p in props
        ]
    points = float_point_table(sym)
    return _validate_properties_sympy(
        props, points, resolver=NameResolver(points, diagram, rec.get("variable_ids")),
    )


def _recompute_expected_points(rec: dict, scenario: dict | None) -> bool:
    """The scenario's ``expected_points`` re-run on the figure recompiled from the record's
    ``diagram_ir`` into ``expected_point_checks`` (the compiled verdict decides; a TikZ-source
    result the run recorded moves to ``expected_point_checks_tikz``). Returns whether the verdict
    changed. A record with no stored figure keeps what it recorded. A stored figure that no longer
    compiles is stale: with no recorded TikZ verdict to fall back on the check is skipped (``stale``),
    never gated."""
    expected = (scenario or {}).get("expected_points") or {}
    if not expected or not rec.get("diagram_ir"):
        return False
    old = rec.get("expected_point_checks")
    recorded_tikz = old if isinstance(old, dict) and old.get("source") != SOURCE_COMPILED else None
    try:
        diagram, sym = compiled_diagram(rec["diagram_ir"])
        points = float_point_table(sym)
    except Exception as exc:
        rec["regrade_stale"] = True
        if recorded_tikz is None:
            rec["expected_point_checks"] = stale_expected_points(
                expected, f"{type(exc).__name__}: {str(exc)[:120]}")
        return False
    new = validate_expected_points_compiled(
        expected, points, (scenario or {}).get("coordinate_tolerance", 1e-4),
        NameResolver(points, diagram, rec.get("variable_ids")),
    )
    if recorded_tikz is not None:
        rec["expected_point_checks_tikz"] = recorded_tikz
    rec["expected_point_checks"] = new
    # nothing recorded counts as a pass, so a record newly failing is the change worth reporting
    return (old.get("passed") if isinstance(old, dict) else True) != new["passed"]


def _recompute_structural(rec: dict, scenario: dict | None) -> dict | None:
    """The scenario's structural_checks re-run on the record's stored figure (or its TikZ), the way
    the runner runs them; None when the scenario has none. A stored figure that no longer compiles
    is stale, as for properties: each check comes back skipped (``stale``), not failed. A record with
    neither a stored figure nor recorded structural results (an old TikZ-only run) gets none added."""
    defs = (scenario or {}).get("structural_checks") or []
    if not defs:
        return None
    diagram_ir = rec.get("diagram_ir")
    if not diagram_ir and not rec.get("structural_checks"):
        # No stored figure and no recorded verdict: all that is left is a regex over the TikZ source,
        # which was never run for this record, and it would manufacture failures (squares drawn with
        # \\tkzDrawSegments are not \\tkzDrawPolygon). A record is regraded on what it stored.
        return None
    if diagram_ir:
        try:
            compiled_diagram(diagram_ir)
        except Exception as exc:
            reason = f"{type(exc).__name__}: {str(exc)[:120]}"
            return {
                c["name"]: {"passed": None, "skipped": True, "stale": True, "message": STALE_MESSAGE.replace(
                    "this property", "this check"), "stale_reason": reason}
                for c in defs
            }
    from evals.run import _run_structural_checks  # lazy: the runner imports far more than regrade needs
    return _run_structural_checks(defs, diagram_ir, rec.get("tikz_code"), variable_ids=rec.get("variable_ids"))


def _forget_removed_checks(rec: dict, scenario: dict) -> None:
    """Drop the recorded result of a property the scenario no longer has. A record keeps the verdicts
    its run stored; once the scenario has dropped or renamed a property, that stored verdict is not
    graded any more (it would otherwise fail the gate on a check nobody defines)."""
    names = {p.get("name") for p in scenario.get("expected_properties") or []}
    if not scenario.get("expected_points"):
        rec.pop("expected_point_checks_tikz", None)
        if rec.get("expected_point_checks") is not None:
            rec["expected_point_checks"] = None
    if isinstance(rec.get("sympy_property_checks"), list):
        rec["sympy_property_checks"] = [r for r in rec["sympy_property_checks"] if r.get("name") in names]
    if isinstance(rec.get("tikz_checks"), dict):
        rec["tikz_checks"] = {
            k: v for k, v in rec["tikz_checks"].items() if k in names or k in _TIKZ_NON_PROPERTY_KEYS
        }


def _ir_label_texts(diagram: DiagramIR) -> list[str]:
    """The text of every label the stored figure draws: a point label's text (or the point's id when
    it has none, which is what a renderer shows), and the text of segment, angle, free-text and
    along-arc labels. The IR twin of the SVG's ``data-label-text`` attributes, which older stored
    SVGs do not carry."""
    texts: list[str] = []
    for op in diagram.render:
        kind = getattr(op, "kind", None)
        if kind == "label_point":
            texts.append(op.text or op.p)
        elif kind == "draw_brace" and op.label:
            texts.append(op.label)
        elif kind in ("label_segment", "label_angle", "label_free_text", "label_along_arc"):
            if getattr(op, "text", None):
                texts.append(op.text)
    return texts


def _stored_label_texts(rec: dict) -> list[str] | None:
    """Prefer visible labels. Legacy or missing SVGs need the authored approximation."""
    from evals.run import _svg_label_metadata

    if rec.get("svg_path"):
        try:
            texts = _svg_label_metadata(Path(rec["svg_path"]).read_text(encoding="utf-8"))
            if texts is not None:
                return texts
        except (OSError, ValueError):
            pass
    try:
        return _ir_label_texts(load_stored_diagram(rec["diagram_ir"]))
    except Exception:
        return None


def _recompute_label_checks(rec: dict, scenario: dict | None) -> None:
    """Re-evaluate the scenario's ``required_labels``/``forbidden_labels`` for an SVG-run record (no
    TikZ source) from the labels its stored figure draws, into ``tikz_checks`` where the runner puts
    them. Without this a record whose run never evaluated them (older SVGs have no label text), or
    whose scenario has since changed them, kept an unchecked or stale verdict."""
    if scenario is None or rec.get("tikz_code"):
        return
    required = scenario.get("required_labels") or []
    forbidden = scenario.get("forbidden_labels") or []
    checks = dict(rec.get("tikz_checks") or {})
    for key in ("required_labels", "forbidden_labels"):
        checks.pop(key, None)
    if required or forbidden:
        texts = _stored_label_texts(rec)
        if texts is None:
            return  # No reliable source, keep the recorded verdict.
        from evals.run import _forbidden_label_check, _required_label_check  # lazy, as for structural
        if required:
            checks["required_labels"] = _required_label_check(texts, required)
        if forbidden:
            checks["forbidden_labels"] = _forbidden_label_check(texts, forbidden)
    rec["tikz_checks"] = checks or None


@compilation_cache(maxsize=1)
def _regrade_record(
    rec: dict, scenario: dict | None, *, recompute_properties: bool = True, gate_properties: bool = True,
) -> tuple[dict, str]:
    """Return (new_record, change_summary)."""
    if "chain_id" in rec:
        return rec, "edit-chain"
    rec = dict(rec)
    promoted = demoted = 0
    if rec.get("tikz_code"):
        rec, promoted, demoted = _regrade_tikz_checks(rec, scenario)

    props_changed = 0
    new_props = _recompute_properties(rec, scenario) if recompute_properties else None
    if new_props is not None:
        old = {r.get("name"): r.get("passed") for r in rec.get("sympy_property_checks") or []}
        props_changed = sum(1 for r in new_props if old.get(r["name"]) != r["passed"])
        rec["sympy_property_checks"] = new_props
        rec["regrade_stale"] = any(r.get("stale") for r in new_props) or None
    points_changed = _recompute_expected_points(rec, scenario) if recompute_properties else False
    if recompute_properties:
        _recompute_label_checks(rec, scenario)
        new_structural = _recompute_structural(rec, scenario)
        if new_structural is not None:
            if not rec.get("structural_checks"):
                rec["regrade_structural_added"] = True  # the run predates (or lacked) these checks
            rec["structural_checks"] = new_structural
            if any(r.get("stale") for r in new_structural.values()):
                rec["regrade_stale"] = True
    if scenario and rec.get("user_prompt") and " ".join(rec["user_prompt"].split()) != " ".join(
            (scenario.get("prompt") or "").split()):
        rec["regrade_prompt_drift"] = True  # graded against a scenario whose prompt has changed since

    if scenario is not None:
        _forget_removed_checks(rec, scenario)
    drop_unevaluable_tikz_twins(rec, SUPPORTED_PROPERTY_TYPES)
    old_gate = rec.get("gate_status")
    finalize_gate_status(rec, (scenario or {}).get("fail_on_warnings") or [], gate_properties)
    new_gate = rec["gate_status"]

    summary = "stale " if rec.get("regrade_stale") else ""
    if old_gate != new_gate:
        summary += f"gate: {old_gate} -> {new_gate}"
    if promoted:
        summary += f" promoted={promoted}"
    if demoted:
        summary += f" demoted={demoted}"
    if props_changed:
        summary += f" properties_changed={props_changed}"
    if points_changed:
        summary += " expected_points_changed"
    return rec, summary.strip() or "unchanged"


def _regrade_tikz_checks(rec: dict, scenario: dict | None) -> tuple[dict, int, int]:
    """Re-evaluate the record's tikz_checks from its stored TikZ. Returns
    (record with the new tikz_checks, promoted, demoted)."""
    tikz = rec.get("tikz_code") or ""

    coords = resolve_all_coordinates(tikz)
    new_checks: dict[str, dict] = {}
    promoted = 0
    demoted = 0

    expected = (scenario or {}).get("expected_properties", []) if scenario else []
    expected_by_name = {p.get("name"): p for p in expected if p.get("name")}

    for name, old in (rec.get("tikz_checks") or {}).items():
        # Don't try to regrade structural checks (required_labels, required_entities)
        if name in {"required_labels", "required_entities"}:
            new_checks[name] = old
            continue

        prop = expected_by_name.get(name)
        if not prop:
            new_checks[name] = old
            continue

        try:
            new_result = validate_geometric_property(
                coords,
                prop["type"],
                prop["args"],
                tikz=tikz,
                tolerance=_TIKZ_CHECK_TOLERANCE,
            )
        except (ValueError, KeyError, TypeError) as exc:
            new_checks[name] = {
                "passed": None,
                "type": prop["type"],
                "skipped": True,
                "error": str(exc),
            }
            continue

        new_entry = {
            "passed": new_result,
            "type": prop["type"],
            "skipped": new_result is None,
        }
        new_checks[name] = new_entry

        old_pass = old.get("passed")
        new_pass = new_entry["passed"]
        if old_pass is None and new_pass is True:
            promoted += 1
        elif old_pass is True and new_pass is False:
            demoted += 1
        elif old_pass is None and new_pass is False:
            demoted += 1  # was skipped, now a real fail
        elif old_pass is False and new_pass is True:
            promoted += 1

    rec["tikz_checks"] = new_checks
    return rec, promoted, demoted


@compilation_cache()
def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument(
        "--scenarios",
        type=Path,
        nargs="+",
        default=[Path("evals/scenarios_pilot.yaml"), Path("evals/scenarios_pilot_t3.yaml")],
    )
    parser.add_argument(
        "--no-property-gate", action="store_true",
        help="record expected_properties failures without failing the gate (as before they gated)",
    )
    parser.add_argument(
        "--keep-recorded-properties", action="store_true",
        help="do not re-run expected_properties from the stored diagram_ir; keep the recorded verdicts",
    )
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()

    args.output_dir.mkdir(parents=True, exist_ok=True)
    scenario_index = _scenario_index(args.scenarios)

    transitions: Counter[tuple[str, str]] = Counter()
    n_total = 0
    problems: Counter[str] = Counter()  # records left as they were: scenario unknown / ambiguous
    n_stale = n_drift = n_added = 0
    conflicts = scenario_index.conflicting_ids()
    if conflicts:
        print(f"scenario ids defined differently in several files: {sorted(conflicts)} "
              f"(graded only for a record whose benchmark names one of the files)")

    for jsonl in sorted(args.input_dir.glob("*.jsonl")):
        out_path = args.output_dir / jsonl.name
        with out_path.open("w") as out_f:
            for line in jsonl.read_text().splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    out_f.write(line + "\n")
                    continue
                scenario, problem = scenario_index.lookup(rec.get("scenario_id"), rec.get("benchmark"))
                old_gate = rec.get("gate_status", "?")
                if problem == "ambiguous":
                    problems[problem] += 1
                    out_f.write(json.dumps({**rec, "regrade_skipped": "scenario id defined differently in "
                                            "several files and the record's benchmark picks none"}) + "\n")
                    continue
                new_rec, summary = _regrade_record(
                    rec, scenario,
                    recompute_properties=not args.keep_recorded_properties,
                    gate_properties=not args.no_property_gate,
                )
                new_gate = new_rec.get("gate_status", "?")
                transitions[(old_gate, new_gate)] += 1
                n_total += 1
                n_stale += bool(new_rec.get("regrade_stale"))
                n_drift += bool(new_rec.get("regrade_prompt_drift"))
                n_added += bool(new_rec.get("regrade_structural_added"))
                if args.verbose and old_gate != new_gate:
                    print(f"  {rec.get('scenario_id'):35} {summary}")
                out_f.write(json.dumps(new_rec) + "\n")
        print(f"wrote {out_path}")

    # Also copy non-jsonl artifacts (REPORT.md, csv, svg dirs) so the hardened
    # output dir stands alone for comparison.
    for child in args.input_dir.iterdir():
        if child.suffix == ".jsonl":
            continue
        if child.name.startswith("."):
            continue
        target = args.output_dir / child.name
        if child.is_dir() and not target.exists():
            shutil.copytree(child, target, dirs_exist_ok=True)

    print()
    print(f"Total records regraded: {n_total}")
    if problems["ambiguous"]:
        print(f"Left as recorded (scenario defined differently in several files, benchmark picks none): "
              f"{problems['ambiguous']}  (tagged regrade_skipped)")
    if n_stale:
        print(f"Stale (stored diagram_ir no longer compiles; properties skipped, not gated): {n_stale}")
    if n_added:
        print(f"Structural checks added by regrade (the run had none recorded; graded by the current "
              f"verifier, tagged regrade_structural_added): {n_added}")
    if n_drift:
        print(f"Prompt drift (the scenario's prompt differs from the record's user_prompt): {n_drift}")
    print()
    print("Gate transitions (old -> new):")
    for (old_g, new_g), n in sorted(transitions.items(), key=lambda x: -x[1]):
        marker = "" if old_g == new_g else "  *"
        print(f"  {old_g:10} -> {new_g:10}  n={n:4}{marker}")


if __name__ == "__main__":
    main()
