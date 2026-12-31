# evals/

Benchmark harness for the generation strategies. The commands you will use most are in the top-level [README](../README.md#development); this file is the map of what lives here.

## Quick runs

```bash
# Fast regression check, no renderer container needed
uv run python -m evals.run --scenarios evals/scenarios_smoke.yaml --strategies recipe \
  --model anthropic:claude-sonnet-4-6 --renderer svg --output evals/results

# Compare two result files (flags regressions)
uv run python -m evals.compare --baseline evals/results/<old>.jsonl evals/results/<new>.jsonl
```

`--scenarios` defaults to `scenarios_core.yaml`; `--renderer` defaults to `tikz` (needs the container on :8001), so pass `--renderer svg` to run without it. Results are appended as JSONL under `--output` (gitignored); every record carries the gate verdict (`gate_status`, `gate_failures`), token counts, latency and pipeline `warnings`. Run `python -m evals.run --help` for the full flag list.

## Scenario sets

| File | What it is |
|---|---|
| `scenarios_smoke.yaml` | A handful of scenarios for quick regressions |
| `scenarios_core.yaml` | The curated default benchmark |
| `scenarios.yaml` | Combined tiered set (Basic / Intermediate / Advanced) |
| `scenarios_generalization.yaml` | Tier 3: combining recipes and novel constructions no single recipe covers |
| `scenarios_stress.yaml` | Broader, harder coverage |
| `scenarios_query.yaml` | Render, then answer follow-up questions through `query_diagram` |
| `scenarios_solids.yaml` | Rectangular prisms and block stacks; skipped unless run with `--features solids` |
| `scenarios_pilot.yaml`, `scenarios_pilot_t3.yaml` | Pilot sets behind the leaderboard and paper results |
| `scenarios_geometry_curriculum.yaml` | Prompts derived from textbook curriculum structure (see [`curriculum/`](../curriculum/README.md)) |
| `scenarios_generated.yaml` | Template-generated scenarios (`generate_scenarios.py`; exports in `scenarios_generated_exports/`) |
| `scenarios_editing_chains.yaml` | Multi-turn edit chains, a different schema from the rest (see below) |
| `scenarios_locality_judgment.yaml` | Fixture bank for `eval_locality_retry_judgment.py` |

Scenario fields (gates, property checks, `requires_features`, `fail_on_warnings`, `forbidden_labels`) are validated by `scenarios.py`; the semantics are described under "Evals" in [CLAUDE.md](../CLAUDE.md).

## Scripts

| Script | Purpose |
|---|---|
| `run.py` | Main runner: scenarios x strategies x repeats |
| `compare.py` | Diff results across runs |
| `regrade.py` | Re-grade stored records against the current verifier, without regenerating: TikZ checks, expected properties and `expected_points` (both recomputed from the stored `diagram_ir`) and the gate; `--no-property-gate`, `--keep-recorded-properties`; a record whose stored figure no longer compiles is marked stale (properties skipped), an id defined differently in several files is graded only by a matching `benchmark`, and a changed prompt is tagged `regrade_prompt_drift` |
| `sample_scenarios.py` | Deterministic stratified sample from a scenarios YAML |
| `generate_scenarios.py` | Build `scenarios_generated.yaml` from templates (see [docs/templated-scenarios.md](../docs/templated-scenarios.md)) |
| `ir_diagnostics.py` | Static analysis of a `DiagramIR` to classify failure modes |
| `gate.py` | The gate: which checks fail a record or are skipped, and the pass / soft_pass / fail status, plus the `verification` tag (`compiled` / `structural` / `tikz_static` / `none`: how much of the verdict rests on an evaluated geometric check) (pure; shared by `run.py` and `regrade.py`) |
| `scenario_audit.py` | Report on the scenario files: properties or required labels naming something the prompt never mentions (`unnamed-helper`, `unnamed-center`, `unnamed-label`) and properties true of every figure (`vacuous`); `python -m evals.scenario_audit [files] [--verbose]`, a report, not a gate |
| `label_report.py` | Label-placement regression report: re-renders stored figures (no model calls) and measures point labels on their dot or far from it, segment labels far from their line, angle labels far from their vertex or on a line or an angle mark's arc, circular arc/sector labels far from or on their curve and radius labels far from their radius or astride their circle (reading only the SVG), for this checkout or another (`--code-root`); `--shard K/N` splits a run across processes, `merge` joins the shards, `compare` diffs two reports |
| `check_types.py` | The registry of check types (properties and structural): arguments, tolerance dimension and evaluator in one place; add a type here; includes the layout-independent `concyclic` (points on one circle, centre unnamed) and `line_angle` (an angle or its supplement) |
| `property_names.py` | Resolves a scenario's point names ("A") to figure ids: id, label text, primed spelling, `variable_ids` |
| `structural_lines.py` | The layout-independent drawn-line structural checks (`drawn_lines`, `lines_parallel`, `lines_perpendicular`, `lines_crossed_by`, `line_direction`, `lines_marked`, `right_angle_marked`): a line is a *run* of drawn straight spans, picked by a selector (a name written on it, `through`/`not_through` points, or `direction`); selectors bind jointly to distinct runs, and an unmatched or doubly-readable selector fails as `unresolved`/`ambiguous`. Eval-only |
| `structural_angles.py` | Angle labels inside a named minor angle, including segment endpoints (`angle_label_in_wedge` with `label` and `points: [A, O, B]`), and labels read by position on a transversal figure (`angle_label_position`: the label's wedge at the crossing of two selected lines, by screen sides (`by: lines`) or by the screen quadrant of the wedge (`by: wedge`); `angle_labels_related`: corresponding / alternate / same-side / vertical / linear-pair by textbook definition; `angle_labels_marked`: the labelled wedge carries an arc mark, with a common arc count; `angle_label_measure`: the labelled wedge measures a stated number of degrees within a tolerance). Builds on `structural_lines.py`. Eval-only |
| `structural_drawing.py` | The drawing-reading structural checks (`dashed`, `shaded`, `concentric_circles`, `line_name`, `mark_group`, `polygon_drawn`, `object_exists`, `length_ratios`, `object_count`, and the label-free `on_drawn_circle` / `tangent_to_drawn_circle`, which also read arcs, sectors and circle fills), registered in `check_types.py`; they read what the renderers draw (the lowered render list by compiled object type: regular polygons, circles through 3 points, open polylines, prism edges and block-stack cube edges count; arcs, sectors and ellipses are not circles), and `line_name` accepts a `label_segment` on a drawn line through the named points as well as nearby free text; eval-only, never shown to a generating model. Their point names resolve like a property's (`structural:<name>:unresolved`/`:ambiguous` in the gate) |
| `sympy_checks.py` | Property validation used by the gate: tolerances, name resolution, prism/stack queries |
| `reporting.py` | Result formatting and JSONL I/O |
| `leaderboard_launch.sh`, `leaderboard_analyze.py`, `leaderboard_plot.py` | Run, tabulate (including a pass-rate-by-verification-level table and `--verified-only`) and plot the model x strategy leaderboard ([docs/headline_run_plan.md](../docs/headline_run_plan.md)) |
| `run_edit_chains.py`, `edit_chain_metrics.py`, `scenarios_editing_chains.py` | Multi-turn pydsl edit-chain reliability eval |
| `eval_locality_retry_judgment.py` | Isolated eval of the locality-violation retry's judgment call |
| `eval_viewer.py` | Backend for browsing and re-rendering results (frontend in [`eval-viewer-ui/`](../eval-viewer-ui)) |
| `human_study/` | Rating study for the paper; see its [README](human_study/README.md) |

## Regrading and label coverage

Regrading reuses compiled geometry for up to 128 recently seen stored diagrams within a run.
Each record still resolves its own names and evaluates its own checks.

```bash
python -m evals.label_report run --results evals/results --recursive --sample 300 --seed 0 --out after.json
python -m evals.label_report compare before.json after.json
```

Directory sampling reads top-level JSONL files by default. Use `--recursive` to include nested
runs. Reports record input paths, sample settings, figure keys and the measured checkout's HEAD
when available. Local edits are outside that revision. A run or merge with zero successful renders
writes diagnostics and exits unsuccessfully. Comparison lists newly failed and missing figures
and exits unsuccessfully when there are no shared successful renders.

## Cost and concurrency

Each concurrent `evals.run` process pays a sandbox cold-start for python_full scripts, so keep the number of simultaneous runs at or below the core count.
