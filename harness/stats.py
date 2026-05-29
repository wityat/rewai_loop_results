"""Bootstrap confidence intervals and paired bootstrap test for comparing agents.

Deliberately minimal: no scipy dependency. Sufficient for thesis reporting
of "agent A beats agent B by +X% Precision, p=Y" on a 30-PR golden dataset.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Callable, Sequence, TypeVar

T = TypeVar("T")

Metric = Callable[[Sequence[T]], float]


@dataclass
class BootstrapCI:
    point: float
    low: float
    high: float
    alpha: float


def bootstrap_ci(
    samples: Sequence[T],
    metric: Metric,
    n_iter: int = 1000,
    alpha: float = 0.05,
    seed: int = 42,
) -> BootstrapCI:
    """Compute a bootstrap CI for metric(samples).

    samples: per-PR items (e.g. PerPRResult). metric aggregates them to a float.
    """
    if not samples:
        return BootstrapCI(point=0.0, low=0.0, high=0.0, alpha=alpha)

    rng = random.Random(seed)
    n = len(samples)
    point = metric(samples)

    boot_values: list[float] = []
    for _ in range(n_iter):
        resample = [samples[rng.randrange(n)] for _ in range(n)]
        boot_values.append(metric(resample))
    boot_values.sort()
    lo_idx = int(alpha / 2 * n_iter)
    hi_idx = int((1 - alpha / 2) * n_iter) - 1
    return BootstrapCI(
        point=point,
        low=boot_values[lo_idx],
        high=boot_values[hi_idx],
        alpha=alpha,
    )


@dataclass
class PairedBootstrapResult:
    delta: float  # metric(B) - metric(A)
    low: float
    high: float
    p_value: float  # proportion of resamples where the delta has opposite sign
    alpha: float


def paired_bootstrap(
    samples_a: Sequence[T],
    samples_b: Sequence[T],
    metric: Metric,
    n_iter: int = 1000,
    alpha: float = 0.05,
    seed: int = 42,
) -> PairedBootstrapResult:
    """Paired bootstrap: samples_a[i] and samples_b[i] correspond to the same PR.

    Returns CI of the delta metric(B) - metric(A) and a two-sided p-value
    (share of resamples whose delta sign disagrees with the observed delta).
    """
    if len(samples_a) != len(samples_b):
        raise ValueError("samples_a and samples_b must have equal length (same PRs)")
    if not samples_a:
        return PairedBootstrapResult(delta=0.0, low=0.0, high=0.0, p_value=1.0, alpha=alpha)

    rng = random.Random(seed)
    n = len(samples_a)
    delta_point = metric(samples_b) - metric(samples_a)

    deltas: list[float] = []
    wrong_sign = 0
    for _ in range(n_iter):
        idxs = [rng.randrange(n) for _ in range(n)]
        resample_a = [samples_a[i] for i in idxs]
        resample_b = [samples_b[i] for i in idxs]
        d = metric(resample_b) - metric(resample_a)
        deltas.append(d)
        if (delta_point > 0 and d <= 0) or (delta_point < 0 and d >= 0):
            wrong_sign += 1
    deltas.sort()
    lo_idx = int(alpha / 2 * n_iter)
    hi_idx = int((1 - alpha / 2) * n_iter) - 1
    p_value = (2 * wrong_sign / n_iter) if delta_point != 0 else 1.0
    return PairedBootstrapResult(
        delta=delta_point,
        low=deltas[lo_idx],
        high=deltas[hi_idx],
        p_value=min(p_value, 1.0),
        alpha=alpha,
    )
