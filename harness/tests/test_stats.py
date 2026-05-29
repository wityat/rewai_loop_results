"""Bootstrap CI and paired bootstrap test."""

from __future__ import annotations

from harness.stats import bootstrap_ci, paired_bootstrap


def _mean(xs):
    return sum(xs) / len(xs) if xs else 0.0


def test_bootstrap_ci_returns_reasonable_interval():
    samples = [1.0, 1.0, 1.0, 1.0, 1.0]
    ci = bootstrap_ci(samples, _mean, n_iter=200, seed=1)
    assert ci.point == 1.0
    assert ci.low == 1.0
    assert ci.high == 1.0


def test_bootstrap_ci_empty():
    ci = bootstrap_ci([], _mean)
    assert ci.point == 0.0


def test_paired_bootstrap_obvious_improvement():
    # B uniformly higher than A.
    a = [0.0] * 30
    b = [1.0] * 30
    result = paired_bootstrap(a, b, _mean, n_iter=500, seed=7)
    assert result.delta == 1.0
    assert result.p_value < 0.05


def test_paired_bootstrap_no_difference():
    a = [0.5] * 30
    b = [0.5] * 30
    result = paired_bootstrap(a, b, _mean, n_iter=500, seed=7)
    assert result.delta == 0.0
    # Two samples equal -> p_value forced to 1.0
    assert result.p_value == 1.0


def test_paired_bootstrap_length_mismatch_raises():
    import pytest

    with pytest.raises(ValueError):
        paired_bootstrap([1.0], [1.0, 2.0], _mean)
