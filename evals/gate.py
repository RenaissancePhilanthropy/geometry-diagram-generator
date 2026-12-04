"""The gate: which of a record's deterministic checks fail it, are skipped, or pass.

Pure functions over the eval record dict (no model, renderer or geometry imports), shared by
the runner (``evals/run.py``) and ``evals/regrade.py``, so a regraded record is judged by the
same rule as a fresh one:

- ``collect_check_outcomes(record)`` -> ``(failures, skipped, had_checks)``;
- ``finalize_gate_status(record)`` sets ``deterministic_pass``, ``gate_failures`` and
  ``gate_status`` (``pass`` / ``soft_pass`` when a check was skipped / ``fail``);
- ``property_gate_failures(results)`` -> the ``property:<name>`` gate entries;
- ``verification_level(record)`` -> ``compiled`` / ``structural`` / ``tikz_static`` / ``none``, set by
  ``finalize_gate_status`` as ``record["verification"]``;
- ``drop_unevaluable_tikz_twins(record, supported_types)`` -> no skipped TikZ entry for a property the
  compiled geometry already decided.
"""
from __future__ import annotations


def property_gate_failures(
    results: list[dict], already_failed: "set[str] | list[str]" = (), gate: bool = True,
) -> tuple[list[str], list[str]]:
    """The ``(failures, skipped)`` gate entries of a record's ``sympy_property_checks``.

    A skipped check (``passed`` None, e.g. an unsupported type) is never a pass. With
    ``gate`` a failed one is ``property:<name>``, plus ``:unresolved`` / ``:ambiguous``
    when a point name was the problem (kept apart from a geometry failure), unless
    ``already_failed`` has the same property's name (the tikz check of it failed too).
    """
    failures: list[str] = []
    skipped: list[str] = []
    for r in results or []:
        name = r.get("name", "")
        if r.get("passed") is None:
            skipped.append(f"property:{name}")
        elif gate and r.get("passed") is False and name not in already_failed:
            failures.append(f"property:{name}" + (f":{r['resolution']}" if r.get("resolution") else ""))
    return failures, skipped


def drop_unevaluable_tikz_twins(record: dict, supported_types: "frozenset[str] | set[str]") -> None:
    """Remove the TikZ-side entries of properties the TikZ check cannot evaluate (a type outside
    ``supported_types``) when the compiled-geometry check has a verdict for the same property.
    Such an entry is recorded as skipped, and a skipped check holds the record at ``soft_pass``
    although the property was checked: the compiled geometry's verdict alone decides. A property
    the compiled geometry did not evaluate either keeps its skipped entry (not verified)."""
    tikz = record.get("tikz_checks")
    if not isinstance(tikz, dict):
        return
    decided = {
        r.get("name") for r in record.get("sympy_property_checks") or []
        if isinstance(r, dict) and r.get("passed") in (True, False)
    }
    for name in [n for n, r in tikz.items()
                 if isinstance(r, dict) and r.get("type") and r["type"] not in supported_types
                 and r.get("passed") is None and n in decided]:
        del tikz[name]


def collect_check_outcomes(
    record: dict, gate_properties: bool = True
) -> tuple[list[str], list[str], bool]:
    """Return (failures, skipped, had_checks) across deterministic checks.

    ``gate_properties``: a failed ``expected_properties`` check on the compiled
    geometry (``sympy_property_checks``) adds a ``property:<name>`` failure;
    off, such a failure is recorded but does not gate (the behaviour before the
    flag, used to compare old runs)."""
    failures: list[str] = []
    skipped: list[str] = []
    had_checks = False

    for name, result in (record.get("tikz_checks") or {}).items():
        if not isinstance(result, dict):
            continue
        had_checks = True
        passed = result.get("passed")
        if passed is False:
            failures.append(name)
        elif passed is not True and result.get("error"):
            # The check could not be evaluated (it raised): a broken check is
            # not a deliberate skip, so it must not soft-pass the gate.
            failures.append(f"{name}:error")
        elif result.get("skipped") is True or passed is None:
            skipped.append(name)

    canvas_checks = record.get("canvas_checks")
    if isinstance(canvas_checks, dict):
        had_checks = True
        if not canvas_checks.get("passed", False):
            missing = canvas_checks.get("missing") or ["required_canvas"]
            failures.extend(f"canvas:{name}" for name in missing)

    expected_point_checks = record.get("expected_point_checks")
    # Compiled-source points are graded like expected_properties: --no-property-gate records them
    # without gating, so a run before that check existed regrades to its old verdict.
    if isinstance(expected_point_checks, dict) and (
        gate_properties or expected_point_checks.get("source") != "compiled"
    ):
        had_checks = True
        failures.extend(f"point:{name}:missing" for name in expected_point_checks.get("missing", []))
        failures.extend(f"point:{name}:unresolved" for name in expected_point_checks.get("unresolved") or [])
        failures.extend(f"point:{name}:ambiguous" for name in expected_point_checks.get("ambiguous") or [])
        if expected_point_checks.get("passed") is None:
            skipped.append("expected_points")  # a stale stored figure: not re-checked, never a pass
        failures.extend(
            f"point:{name}:mismatch"
            for name in sorted((expected_point_checks.get("mismatches") or {}).keys())
        )

    structural_checks = record.get("structural_checks")
    if isinstance(structural_checks, dict):
        had_checks = True
        for name, result in structural_checks.items():
            if isinstance(result, dict) and result.get("passed") is False:
                failures.append(f"structural:{name}" + (f":{result['resolution']}" if result.get("resolution") else ""))
            elif isinstance(result, dict) and result.get("passed") is None:
                skipped.append(f"structural:{name}")

    # Property checks of an unsupported type: not evaluated, so never a pass.
    property_results = record.get("sympy_property_checks") or []
    prop_failures, prop_skipped = property_gate_failures(property_results, set(failures), gate_properties)
    failures.extend(prop_failures)
    skipped.extend(prop_skipped)
    if property_results and (gate_properties or prop_skipped):
        had_checks = True

    prism_checks = record.get("prism_property_checks")
    if prism_checks:
        had_checks = True
        failures.extend(f"prism:{r['name']}" for r in prism_checks if r.get("passed") is False)

    stack_checks = record.get("stack_property_checks")
    if stack_checks:
        had_checks = True
        failures.extend(f"stack:{r['name']}" for r in stack_checks if r.get("passed") is False)

    query_results = record.get("query_results", [])
    if query_results:
        had_checks = True
        for qidx, qr in enumerate(query_results):
            if qr.get("error"):
                failures.append(f"query:{qidx}:error")
            elif not qr.get("tool_called"):
                failures.append(f"query:{qidx}:tool_not_called")
            elif qr.get("query_type_match") is False:
                failures.append(f"query:{qidx}:wrong_query_type")

    return failures, skipped, had_checks


# Property types a check "evaluates" only in the sense of looking for a label or a mark in the output.
_RENDER_ONLY_TYPES = frozenset({"label_present", "mark_present"})
_TIKZ_NON_PROPERTY_KEYS = frozenset({"required_labels", "forbidden_labels", "required_entities"})

VERIFICATION_LEVELS = ("compiled", "structural", "tikz_static", "none")


def verification_level(record: dict) -> str:
    """How much of a record's verdict rests on a geometric check that was actually evaluated (passed
    or failed, not skipped), strongest first:

    - ``compiled``: an ``expected_properties`` check on the compiled geometry (``sympy_property_checks``)
      or the scenario's ``expected_points`` compared with the compiled points (``source: compiled``);
    - ``structural``: a structural check (drawing, polygon or solid count) on the stored figure;
    - ``tikz_static``: a property check, or an ``expected_points`` check, on coordinates read by regex from the TikZ source (weaker:
      no compiled geometry, absolute tolerance, a subset of the property types);
    - ``none``: only rendering, label and judge results, so a ``pass`` says the figure rendered and
      carries the right labels, nothing about its geometry.

    A tag, not a gate: it says how far to trust a verdict (a ``pass`` at ``none`` or ``tikz_static``
    is the likeliest false pass), and applies to a failing record as well."""
    def evaluated(r: object) -> bool:
        return isinstance(r, dict) and r.get("passed") in (True, False)

    if any(evaluated(p) and p.get("type") not in _RENDER_ONLY_TYPES
           for p in record.get("sympy_property_checks") or []):
        return "compiled"
    points = record.get("expected_point_checks")
    if evaluated(points) and points.get("source") == "compiled":
        return "compiled"
    if any(evaluated(v) for v in (record.get("structural_checks") or {}).values()):
        return "structural"
    if (evaluated(points) and points.get("source") != "compiled") or any(
            evaluated(v) and k not in _TIKZ_NON_PROPERTY_KEYS and v.get("type") not in _RENDER_ONLY_TYPES
            for k, v in (record.get("tikz_checks") or {}).items()):
        return "tikz_static"
    return "none"


def finalize_gate_status(
    record: dict, fail_on_warnings: list[str] | None = None, gate_properties: bool = True,
) -> None:
    """Populate deterministic_pass, gate_status, and gate_failures.

    ``fail_on_warnings``: scenario substrings; each one found (case-sensitive)
    in any recorded warning adds one ``warning:<substring>`` gate failure.
    ``gate_properties``: see ``collect_check_outcomes``.
    """
    failures, skipped, had_checks = collect_check_outcomes(record, gate_properties)

    if failures:
        record["deterministic_pass"] = False
    elif skipped:
        record["deterministic_pass"] = None
    else:
        record["deterministic_pass"] = True if had_checks or record.get("tikz_code") else None

    gate_failures: list[str] = []
    if not record.get("generation_success"):
        gate_failures.append("generation")
    if not record.get("svg_rendered"):
        gate_failures.append("svg_render")
    svg_checks = record.get("svg_checks")
    if svg_checks and not svg_checks.get("passed", False):
        for failure in svg_checks.get("failures", []):
            gate_failures.append(f"svg:{failure}")
    gate_failures.extend(failures)
    recorded = record.get("warnings") or []
    for sub in fail_on_warnings or []:
        if any(sub in w for w in recorded):
            gate_failures.append(f"warning:{sub}")
    record["gate_failures"] = gate_failures
    record["verification"] = verification_level(record)

    if gate_failures:
        record["gate_status"] = "fail"
    elif skipped:
        record["gate_status"] = "soft_pass"
    elif record.get("svg_rendered"):
        record["gate_status"] = "pass"
    else:
        record["gate_status"] = "fail"
