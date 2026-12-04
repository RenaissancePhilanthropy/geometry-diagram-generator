"""Audit scenario files for properties a model cannot be graded on fairly: a point name the prompt
never mentions, and a property that is true of every figure.

    python -m evals.scenario_audit                       # every evals/scenarios*.yaml
    python -m evals.scenario_audit evals/scenarios_geometry_curriculum.yaml --verbose

A report, not a gate: the loader rejects what no figure can satisfy
(``check_types._validate_point_roles``); these findings are judgement calls.

- ``unnamed-helper``: a geometry property names a point (``top``, ``ref1``, ``axis_point``) that
  the prompt never asks the model to draw or label, so a model that follows the prompt cannot
  satisfy it by name. A single capital letter counts as named when it sits in a capital-letter run
  the prompt writes (``triangle ABC`` names A, B and C), but not inside an all-caps word or
  acronym (``NOT``, ``SAS``), and a bare ``I`` only beside punctuation or "incenter"/"point"; any
  other name needs the prompt to say it as a word (primes and subscripts in any spelling). A lowercase
  word or snake_case id (``top``, ``l_left``) never counts as named, since prose uses the same words.
- ``unnamed-center``: the same, for a circle or sphere centre (``O``, ``O1``, ``C``) when the
  prompt talks about a circle, sphere or centre without naming it: the fix there is dropping the
  property (the prompt is not edited), not a different name.
- ``unnamed-label``: a ``required_labels`` entry the prompt never asks for (a label text the
  prompt does not contain at all).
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

KINDS = ("unnamed-helper", "unnamed-center", "unnamed-label", "vacuous")
_WORD = r"(?<![A-Za-z0-9_'])%s(?![A-Za-z0-9_'])"
_CAPITAL_RUN = re.compile(r"(?<![A-Za-z0-9_'])[A-Z][A-Z']*(?![A-Za-z0-9_])")  # ABC, A'B'C', not O1
# All-caps words and congruence acronyms that are not strings of point names.
_NOT_POINT_RUNS = frozenset({
    "NOT", "AND", "OR", "ON", "AT", "IN", "OF", "TO", "IS", "IF", "AS", "BY", "ALL", "ONE", "TWO", "FOR", "THE",
    "SAS", "SSS", "SSA", "ASA", "AAS", "HL", "LL", "LA", "LEG", "CPCTC", "CPCT", "SA", "AA", "SAA",
})
_QUOTED_NAME = re.compile(
    r"""(?<![A-Za-z0-9'"])['"\u2018\u201c]([^'"\s\u2019\u201d]{1,8})['"\u2019\u201d](?![A-Za-z0-9'"])"""
)
# A lowercase word of two or more letters, or with an underscore: a made-up helper id. Prose uses the
# same words ("the top of the cylinder"), so they must not count as named by the prompt.
_HELPER_ID = re.compile(r"^(?:[a-z]{2,}[a-z0-9]*|[a-z][a-z0-9]*(?:_[a-z0-9]+)+)$")
_CENTRE_NAME = re.compile(r"^[OC]\d*$")
_CENTRE_WORDS = re.compile(r"(?i)\b(circle|circles|sphere|spheres|center|centre|radius|radii|hemisphere)\b")


def _normalised_prompt(prompt: str) -> str:
    """The prompt with prime and subscript spellings read as ASCII (``A prime`` is ``A'``)."""
    text = prompt.translate(PRIME_SPELLINGS).translate(_SUBSCRIPT_DIGITS)
    text = re.sub(r"\b([A-Za-z]\d*)\s+prime\b", r"\1'", text)
    text = _DIGIT_SUBSCRIPT.sub(r"\1", text.replace("{", "").replace("}", "").replace("$", " "))
    return _QUOTED_NAME.sub(r"\1", text)  # 'm' and "n" are the names m and n, not primes


def prompt_names(prompt: str, name: str) -> bool:
    """Whether ``prompt`` names the point ``name`` (see the module docstring for the rule)."""
    bare = _bare(name)
    if _HELPER_ID.match(bare):  # `top`, `l_left`: an id the scenario author made up, never a point name
        return False
    text = _normalised_prompt(prompt)
    if bare == "I":  # the pronoun: only as a point (in a run such as GHI, beside punctuation, "point I", "incenter")
        if any("I" in run for run in _CAPITAL_RUN.findall(text) if len(run) > 1 and run not in _NOT_POINT_RUNS):
            return True
        return bool(re.search(r"(?i)incent(er|re)|\bpoint I\b|\bI\s*[,)=:]|[(,]\s*I\b", text))
    if re.search(_WORD % re.escape(bare), text):
        return True
    if re.fullmatch(r"[A-Z]'*", bare):  # one capital letter, possibly primed: inside ABC, ABCD, A'B'C'
        pattern = re.escape(bare) + "(?!')"
        return any(re.search(pattern, run) for run in _CAPITAL_RUN.findall(text) if run not in _NOT_POINT_RUNS)
    return False


def label_in_prompt(prompt: str, label: str) -> bool:
    """Whether a ``required_labels`` text appears in the prompt (as a point name, or as plain text)."""
    if prompt_names(prompt, label):
        return True
    text = " ".join(label.split())
    if len(text) < 2:  # a one-letter label is a point name: a substring match would be noise
        return False
    return bool(re.search(r"(?<![A-Za-z0-9])" + re.escape(text) + r"(?![A-Za-z0-9])", " ".join(prompt.split()), re.I))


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
        centres = [n for n in missing if _CENTRE_NAME.match(_bare(n)) and _CENTRE_WORDS.search(prompt)]
        helpers = [n for n in missing if n not in centres]
        if helpers:
            findings.append({"property": prop["name"], "kind": "unnamed-helper", "detail": ", ".join(helpers)})
        if centres:
            findings.append({"property": prop["name"], "kind": "unnamed-center", "detail": ", ".join(centres)})
        reason = vacuous_reason(ptype, args)
        if reason:
            findings.append({"property": prop["name"], "kind": "vacuous", "detail": reason})
    unnamed_points = sorted(n for n in scenario.get("expected_points") or {} if not prompt_names(prompt, n))
    if unnamed_points:   # a position the model cannot give a name it was never told
        findings.append({"property": "expected_points", "kind": "unnamed-helper", "detail": ", ".join(unnamed_points)})
    unlabelled = [
        t for t in scenario.get("required_labels") or []
        if isinstance(t, str) and not re.fullmatch(r"[\d.,/+\-\s]+", t) and not label_in_prompt(prompt, t)
    ]  # a number is a computed answer the prompt may ask for, not a name
    if unlabelled:
        findings.append({"property": "required_labels", "kind": "unnamed-label", "detail": ", ".join(unlabelled)})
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
    total = dict.fromkeys(KINDS, 0)
    for path in files:
        report = audit_file(path)
        counts = {k: sum(1 for fs in report.values() for f in fs if f["kind"] == k) for k in total}
        for k, n in counts.items():
            total[k] += n
        if not any(counts.values()):
            continue
        print(f"{path}: {len(report)} scenario(s); " + ", ".join(f"{k} {n}" for k, n in counts.items()))
        if args.verbose:
            for sid, findings in report.items():
                for f in findings:
                    print(f"  {sid}  {f['property']}  [{f['kind']}] {f['detail']}")
    print("total: " + ", ".join(f"{k} {n}" for k, n in total.items()), file=sys.stderr)


if __name__ == "__main__":
    main()
