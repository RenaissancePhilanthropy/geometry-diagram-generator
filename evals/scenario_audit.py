"""Audit scenario files for properties a model cannot be graded on fairly: a point name the prompt
never mentions, and a property that is true of every figure.

    python -m evals.scenario_audit                       # every evals/scenarios*.yaml
    python -m evals.scenario_audit evals/scenarios_geometry_curriculum.yaml --verbose

A report, not a gate: the loader rejects what no figure can satisfy
(``check_types._validate_point_roles``); these findings are judgement calls.

- ``unnamed``: a geometry property names a point (``top``, ``ref1``, ``axis_point``) that the
  prompt never asks the model to draw or label, so a model that follows the prompt cannot satisfy
  it by name. A single capital letter counts as named when it sits in a capital-letter run the
  prompt writes (``triangle ABC`` names A, B and C); any other name needs the prompt to say it as
  a word (primes and subscripts in any spelling).
- ``vacuous``: a property true by construction (``point_on_segment [A, A, C]``, an endpoint on its
  own segment; ``point_on_circle [P, O, P]``): it only checks that the point resolves, which is
  the same as asking for the label, and it inflates a pass rate.
"""
from __future__ import annotations

import argparse
import glob
import re
import sys
from pathlib import Path
from typing import Any, Iterator

import yaml

from evals import check_types as ct
from evals.property_names import _DIGIT_SUBSCRIPT, _SUBSCRIPT_DIGITS, PRIME_SPELLINGS, _bare

_WORD = r"(?<![A-Za-z0-9_'])%s(?![A-Za-z0-9_'])"
_CAPITAL_RUN = re.compile(r"(?<![A-Za-z0-9_'])[A-Z][A-Z']*(?![A-Za-z0-9_])")  # ABC, A'B'C', not O1


def _normalised_prompt(prompt: str) -> str:
    """The prompt with prime and subscript spellings read as ASCII (``A prime`` is ``A'``)."""
    text = prompt.translate(PRIME_SPELLINGS).translate(_SUBSCRIPT_DIGITS)
    text = re.sub(r"\b([A-Za-z]\d*)\s+prime\b", r"\1'", text)
    text = _DIGIT_SUBSCRIPT.sub(r"\1", text.replace("{", "").replace("}", "").replace("$", " "))
    return text


def prompt_names(prompt: str, name: str) -> bool:
    """Whether ``prompt`` names the point ``name`` (see the module docstring for the rule)."""
    bare = _bare(name)
    text = _normalised_prompt(prompt)
    if re.search(_WORD % re.escape(bare), text):
        return True
    if re.fullmatch(r"[A-Z]'*", bare):  # one capital letter, possibly primed: inside ABC, ABCD, A'B'C'
        pattern = re.escape(bare) + "(?!')"
        return any(re.search(pattern, run) for run in _CAPITAL_RUN.findall(text))
    return False


def _strings(args: Any) -> Iterator[str]:
    if isinstance(args, str):
        yield args
    elif isinstance(args, list):
        for a in args:
            yield from _strings(a)


def vacuous_reason(ptype: str, args: list) -> str | None:
    """Why a property is true of every figure, or None. Only the argument patterns the loader
    allows and that cannot fail (an endpoint on its own segment, a point on the circle through it)."""
    if ptype in ("point_on_segment", "point_on_line") and len(args) == 3 and args[0] in args[1:]:
        return f"{args[0]} is one of the two points that define the {ptype.split('_')[-1]}"
    if ptype == "point_on_circle" and len(args) == 3 and args[0] == args[2]:
        return f"the circle's radius point is {args[0]} itself"
    return None


def audit_scenario(scenario: dict) -> list[dict]:
    """Findings for one scenario: ``{"property", "kind", "detail"}`` per problem."""
    prompt = scenario.get("prompt", "")
    findings: list[dict] = []
    for prop in scenario.get("expected_properties") or []:
        ptype, args = prop.get("type"), prop.get("args", [])
        if ptype not in ct.property_type_names("geometry"):
            continue
        missing = sorted({n for n in _strings(args) if not prompt_names(prompt, n)})
        if missing:
            findings.append({"property": prop["name"], "kind": "unnamed", "detail": ", ".join(missing)})
        reason = vacuous_reason(ptype, args)
        if reason:
            findings.append({"property": prop["name"], "kind": "vacuous", "detail": reason})
    return findings


def audit_file(path: str | Path) -> dict[str, list[dict]]:
    """scenario id -> findings, for the scenarios of one YAML file that have any."""
    data = yaml.safe_load(Path(path).read_text())
    out: dict[str, list[dict]] = {}
    for scenario in data if isinstance(data, list) else []:
        found = audit_scenario(scenario)
        if found:
            out[scenario["id"]] = found
    return out


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("files", nargs="*", help="scenario YAMLs (default: evals/scenarios*.yaml)")
    ap.add_argument("--verbose", action="store_true", help="list every finding, not just the totals")
    args = ap.parse_args(argv)
    files = args.files or sorted(glob.glob("evals/scenarios*.yaml"))
    total = {"unnamed": 0, "vacuous": 0}
    for path in files:
        report = audit_file(path)
        counts = {k: sum(1 for fs in report.values() for f in fs if f["kind"] == k) for k in total}
        for k, n in counts.items():
            total[k] += n
        if not any(counts.values()):
            continue
        print(f"{path}: {len(report)} scenario(s); unnamed {counts['unnamed']}, vacuous {counts['vacuous']}")
        if args.verbose:
            for sid, findings in report.items():
                for f in findings:
                    print(f"  {sid}  {f['property']}  [{f['kind']}] {f['detail']}")
    print(f"total: unnamed {total['unnamed']}, vacuous {total['vacuous']}", file=sys.stderr)


if __name__ == "__main__":
    main()
