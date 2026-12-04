"""The leaderboard report breaks pass rates down by verification level and can keep only verified records."""
from __future__ import annotations

from evals.leaderboard_analyze import _VERIFIED_LEVELS, _by_level, _level, _markdown_report, _aggregate

OK = {"passed": True}


def rec(gate, **extra):
    return {"model": "m", "strategy": "s", "gate_status": gate, **extra}


def test_level_is_read_from_the_tag_or_derived_from_the_checks():
    assert _level(rec("pass", verification="tikz_static")) == "tikz_static"
    assert _level(rec("pass", sympy_property_checks=[{"name": "x", "type": "midpoint", **OK}])) == "compiled"
    assert _level(rec("pass")) == "none"


def test_pass_rate_by_level_counts_graded_records_only():
    recs = [rec("pass", verification="compiled"), rec("fail", verification="compiled"),
            rec("soft_pass", verification="none"), rec(None, verification="none")]
    assert _by_level(recs) == {"compiled": (1, 2), "structural": (0, 0), "tikz_static": (0, 0), "none": (1, 1)}


def test_the_report_has_a_level_table_and_the_verified_levels_are_compiled_and_structural():
    recs = [rec("pass", verification="compiled"), rec("pass", verification="none")]
    md = _markdown_report(_aggregate(recs), recs)
    assert "## Pass rate by verification level" in md and "| `m` | `s` | 1/1 | — | — | 1/1 |" in md
    assert _VERIFIED_LEVELS == {"compiled", "structural"}


def test_an_unresolved_expected_point_is_a_naming_failure_not_a_point_failure():
    from evals import leaderboard_analyze as la, leaderboard_plot as lp
    rec = {"gate_status": "fail", "gate_failures": ["point:A:unresolved", "point:B:mismatch"]}
    modes = la._failure_modes([rec])
    assert modes["property:naming"] == 1 and modes["point"] == 1
    assert lp._failure_bucket(rec, "point", "point:A:unresolved") == "point naming"
