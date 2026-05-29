"""Metric computations: Precision, Recall, FPR, Severity Accuracy (strict + MAE).

All functions are pure and deterministic; no I/O.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Optional, Sequence

from harness.matching import Match, match_agent_to_ground_truth, real_defects
from harness.schemas import (
    AgentComment,
    AgentRun,
    Category,
    CategoryMetric,
    Finding,
    GroundTruth,
    MetricResult,
    Severity,
    SeverityMetric,
)


def precision(tp: int, fp: int) -> float:
    return tp / (tp + fp) if (tp + fp) > 0 else 0.0


def recall(tp: int, fn: int) -> float:
    return tp / (tp + fn) if (tp + fn) > 0 else 0.0


def false_positive_rate(tp: int, fp: int) -> float:
    """FP share of agent output — per labeling_protocol §2. 1 - precision."""
    return fp / (tp + fp) if (tp + fp) > 0 else 0.0


def severity_match_strict(
    gt: Severity, predicted: Severity, collapse_critical: bool = False
) -> bool:
    """Exact severity match. If collapse_critical is True, GT CRITICAL is mapped to MAJOR
    before comparison (used when comparing with 3-level agents like rewAI)."""
    gt_cmp = gt.collapse_to_3level() if collapse_critical else gt
    return gt_cmp == predicted


def severity_distance(gt: Severity, predicted: Severity) -> int:
    """Absolute distance on the ordinal scale (1..4)."""
    return abs(gt.level - predicted.level)


@dataclass
class PerPRResult:
    """Per-PR intermediate results aggregated into a final MetricResult."""

    pr_id: str
    tp: int
    fp: int
    fn: int
    severity_matches_strict: int
    severity_comparisons: int  # number of matched pairs (denominator for severity metrics)
    severity_distances: list[int]
    matched_pairs: list[tuple[AgentComment, Finding]]
    fp_comments: list[AgentComment]
    missed_defects: list[Finding]
    latencies_ms: list[int]


def evaluate_pr(
    agent_comments: Sequence[AgentComment],
    ground_truth_for_pr: GroundTruth,
    embedder=None,
    line_tolerance: int = 3,
    sim_threshold: float = 0.75,
    collapse_critical: bool = False,
) -> PerPRResult:
    """Compute TP/FP/FN and severity stats for one PR.

    Non-defect GT findings (is_defect=False, typically STYLE) are excluded from the
    matching target — they cannot be TP or FN. A match against them would be a hint
    about style noise; we ignore them here for the core metric, per §2 of protocol.
    """
    gt_defects = real_defects(ground_truth_for_pr.findings)
    result = match_agent_to_ground_truth(
        agent_comments, gt_defects, embedder, line_tolerance, sim_threshold
    )

    matched_pairs: list[tuple[AgentComment, Finding]] = []
    sev_matches_strict = 0
    sev_distances: list[int] = []
    for m in result.matched:
        agent_c = agent_comments[m.left_index]
        gt_f = gt_defects[m.right_index]
        matched_pairs.append((agent_c, gt_f))
        if severity_match_strict(gt_f.severity, agent_c.severity, collapse_critical):
            sev_matches_strict += 1
        # For MAE in 3-level mode we compare against collapsed GT too.
        gt_sev = gt_f.severity.collapse_to_3level() if collapse_critical else gt_f.severity
        sev_distances.append(severity_distance(gt_sev, agent_c.severity))

    fp_comments = [agent_comments[i] for i in result.unmatched_left]
    missed = [gt_defects[j] for j in result.unmatched_right]
    latencies = [c.latency_ms for c in agent_comments if c.latency_ms is not None]

    return PerPRResult(
        pr_id=ground_truth_for_pr.pr_id,
        tp=len(matched_pairs),
        fp=len(fp_comments),
        fn=len(missed),
        severity_matches_strict=sev_matches_strict,
        severity_comparisons=len(matched_pairs),
        severity_distances=sev_distances,
        matched_pairs=matched_pairs,
        fp_comments=fp_comments,
        missed_defects=missed,
        latencies_ms=latencies,
    )


def _percentile(values: Sequence[float], p: float) -> Optional[float]:
    if not values:
        return None
    s = sorted(values)
    k = (len(s) - 1) * p
    lo = int(k)
    hi = min(lo + 1, len(s) - 1)
    frac = k - lo
    return s[lo] * (1 - frac) + s[hi] * frac


def _breakdown_by_category(
    per_pr: Sequence[PerPRResult],
) -> dict[str, CategoryMetric]:
    """Precision/recall broken down by GT defect category.

    Agent comments without category are counted into an "UNCATEGORIZED" bucket for FP.
    """
    tp_by: dict[str, int] = defaultdict(int)
    fp_by: dict[str, int] = defaultdict(int)
    fn_by: dict[str, int] = defaultdict(int)

    for pr in per_pr:
        for agent_c, gt_f in pr.matched_pairs:
            tp_by[gt_f.category.value] += 1
        for gt_f in pr.missed_defects:
            fn_by[gt_f.category.value] += 1
        for agent_c in pr.fp_comments:
            bucket = agent_c.category.value if agent_c.category else "UNCATEGORIZED"
            fp_by[bucket] += 1

    keys = set(tp_by) | set(fp_by) | set(fn_by)
    return {
        k: CategoryMetric(
            precision=precision(tp_by[k], fp_by[k]),
            recall=recall(tp_by[k], fn_by[k]),
            tp=tp_by[k],
            fp=fp_by[k],
            fn=fn_by[k],
        )
        for k in keys
    }


def _breakdown_by_severity(
    per_pr: Sequence[PerPRResult],
    collapse_critical: bool,
) -> dict[str, SeverityMetric]:
    tp_by: dict[str, int] = defaultdict(int)
    fp_by: dict[str, int] = defaultdict(int)
    fn_by: dict[str, int] = defaultdict(int)

    for pr in per_pr:
        for agent_c, gt_f in pr.matched_pairs:
            key = gt_f.severity.collapse_to_3level().value if collapse_critical else gt_f.severity.value
            tp_by[key] += 1
        for gt_f in pr.missed_defects:
            key = gt_f.severity.collapse_to_3level().value if collapse_critical else gt_f.severity.value
            fn_by[key] += 1
        for agent_c in pr.fp_comments:
            fp_by[agent_c.severity.value] += 1

    keys = set(tp_by) | set(fp_by) | set(fn_by)
    return {
        k: SeverityMetric(
            precision=precision(tp_by[k], fp_by[k]),
            recall=recall(tp_by[k], fn_by[k]),
            tp=tp_by[k],
            fp=fp_by[k],
            fn=fn_by[k],
        )
        for k in keys
    }


def compute_metrics(
    agent_run: AgentRun,
    ground_truth_by_pr: dict[str, GroundTruth],
    embedder=None,
    line_tolerance: int = 3,
    sim_threshold: float = 0.75,
    collapse_critical: bool = False,
) -> MetricResult:
    """Top-level: evaluate an agent run against ground truth for a dataset."""
    per_pr_results: list[PerPRResult] = []
    for pr_id, gt in ground_truth_by_pr.items():
        comments = agent_run.comments_per_pr.get(pr_id, [])
        per_pr_results.append(
            evaluate_pr(
                comments, gt, embedder, line_tolerance, sim_threshold, collapse_critical
            )
        )

    tp = sum(p.tp for p in per_pr_results)
    fp = sum(p.fp for p in per_pr_results)
    fn = sum(p.fn for p in per_pr_results)

    sev_matches = sum(p.severity_matches_strict for p in per_pr_results)
    sev_comparisons = sum(p.severity_comparisons for p in per_pr_results)
    sev_distances = [d for p in per_pr_results for d in p.severity_distances]

    all_latencies = [lat for p in per_pr_results for lat in p.latencies_ms]

    total_agent_comments = sum(
        len(agent_run.comments_per_pr.get(pr_id, [])) for pr_id in ground_truth_by_pr
    )
    total_gt_defects = sum(len(real_defects(gt.findings)) for gt in ground_truth_by_pr.values())

    return MetricResult(
        agent_id=agent_run.agent_id,
        dataset_id=agent_run.dataset_id,
        n_prs=len(ground_truth_by_pr),
        n_gt_defects=total_gt_defects,
        n_agent_comments=total_agent_comments,
        tp=tp,
        fp=fp,
        fn=fn,
        precision=precision(tp, fp),
        recall=recall(tp, fn),
        fpr=false_positive_rate(tp, fp),
        severity_accuracy_strict=(sev_matches / sev_comparisons) if sev_comparisons > 0 else 0.0,
        severity_mae=(sum(sev_distances) / len(sev_distances)) if sev_distances else 0.0,
        latency_p50_ms=_percentile(all_latencies, 0.5),
        latency_p95_ms=_percentile(all_latencies, 0.95),
        by_category=_breakdown_by_category(per_pr_results),
        by_severity=_breakdown_by_severity(per_pr_results, collapse_critical),
    )
