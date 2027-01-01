"""The reviewed experiment never breaks locked symbol counts."""
from evals.mark_disambiguation import assign


def test_preserve_explicit_counts_or_decline():
    assert assign([1, 1, 2], [7, 6, 4], {1, 2}) == (3, 1, 2)
    assert assign([1, 1, 2], [7, 6, 4], {0, 1, 2}) is None
    assert assign([1, 1], [6, 4], {0, 1}) is None


def test_prefer_fewer_changes_then_put_more_ticks_on_longer_side():
    assert assign([1, 1, 2], [7, 6, 4], set()) == (3, 1, 2)
    assert assign([1, 1, 1, 1], [4, 3, 2, 1], set()) == (4, 3, 2, 1)
    assert assign([2, 1], [2, 6], set()) == (2, 1)
