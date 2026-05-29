"""Metrics: Precision/Recall/FPR, Severity strict + MAE, category breakdown, collapse mode."""

from __future__ import annotations

from harness.metrics import (
    compute_metrics,
    evaluate_pr,
    false_positive_rate,
    precision,
    recall,
    severity_distance,
    severity_match_strict,
)
from harness.schemas import (
    AgentRun,
    Category,
    GroundTruth,
    Severity,
)


# ---- basic arithmetic ----


def test_precision_recall_fpr_edge_cases():
    assert precision(0, 0) == 0.0
    assert recall(0, 0) == 0.0
    assert false_positive_rate(0, 0) == 0.0
    assert precision(5, 5) == 0.5
    assert recall(5, 5) == 0.5
    assert false_positive_rate(5, 5) == 0.5


def test_severity_match_strict_exact():
    assert severity_match_strict(Severity.MAJOR, Severity.MAJOR)
    assert not severity_match_strict(Severity.MAJOR, Severity.MINOR)


def test_severity_match_strict_collapse():
    # GT CRITICAL should collapse to MAJOR when comparing with 3-level agents.
    assert severity_match_strict(Severity.CRITICAL, Severity.MAJOR, collapse_critical=True)
    assert not severity_match_strict(Severity.CRITICAL, Severity.MAJOR, collapse_critical=False)


def test_severity_distance_ordinal():
    assert severity_distance(Severity.CRITICAL, Severity.INFO) == 3
    assert severity_distance(Severity.MAJOR, Severity.MINOR) == 1
    assert severity_distance(Severity.INFO, Severity.INFO) == 0


# ---- per-PR evaluation ----


def test_evaluate_pr_all_tp(finding_factory, comment_factory):
    c1 = comment_factory(cid="c-1", line_start=10, text="sql injection")
    c2 = comment_factory(cid="c-2", line_start=20, text="null deref", file="src/a.java")
    f1 = finding_factory(fid="f-1", line_start=10, reason="sql injection")
    f2 = finding_factory(fid="f-2", line_start=20, reason="null deref", file="src/a.java")
    gt = GroundTruth(pr_id="pr-1", protocol_version="v1", findings=[f1, f2], jury_composition=[])
    result = evaluate_pr([c1, c2], gt)
    assert result.tp == 2
    assert result.fp == 0
    assert result.fn == 0


def test_evaluate_pr_fn(finding_factory, comment_factory):
    # GT has 2 defects, agent only caught one.
    c1 = comment_factory(cid="c-1", line_start=10)
    f1 = finding_factory(fid="f-1", line_start=10)
    f2 = finding_factory(fid="f-2", line_start=50, file="src/b.java")
    gt = GroundTruth(pr_id="pr-1", protocol_version="v1", findings=[f1, f2], jury_composition=[])
    result = evaluate_pr([c1], gt)
    assert result.tp == 1
    assert result.fn == 1


def test_evaluate_pr_fp(finding_factory, comment_factory):
    # Agent said something that's not in GT.
    c1 = comment_factory(cid="c-1", line_start=10)
    c2 = comment_factory(cid="c-2", line_start=999, file="src/other.java")
    f1 = finding_factory(fid="f-1", line_start=10)
    gt = GroundTruth(pr_id="pr-1", protocol_version="v1", findings=[f1], jury_composition=[])
    result = evaluate_pr([c1, c2], gt)
    assert result.tp == 1
    assert result.fp == 1


def test_evaluate_pr_ignores_non_defects_in_gt(finding_factory, comment_factory):
    # A STYLE entry in GT (is_defect=False) shouldn't count as FN even if agent misses it.
    style_f = finding_factory(
        fid="s-1", line_start=50, category=Category.STYLE, is_defect=False
    )
    gt = GroundTruth(pr_id="pr-1", protocol_version="v1", findings=[style_f], jury_composition=[])
    result = evaluate_pr([], gt)
    assert result.fn == 0


def test_evaluate_pr_severity_mae(finding_factory, comment_factory):
    # GT=CRITICAL (4), agent=MAJOR (3) -> distance 1.
    c1 = comment_factory(cid="c-1", line_start=10, severity=Severity.MAJOR)
    f1 = finding_factory(fid="f-1", line_start=10, severity=Severity.CRITICAL)
    gt = GroundTruth(pr_id="pr-1", protocol_version="v1", findings=[f1], jury_composition=[])
    result = evaluate_pr([c1], gt)
    assert result.severity_distances == [1]


def test_evaluate_pr_collapse_critical_gives_match(finding_factory, comment_factory):
    # 3-level agent (says MAJOR) against GT=CRITICAL; with collapse should be a severity match.
    c1 = comment_factory(cid="c-1", line_start=10, severity=Severity.MAJOR)
    f1 = finding_factory(fid="f-1", line_start=10, severity=Severity.CRITICAL)
    gt = GroundTruth(pr_id="pr-1", protocol_version="v1", findings=[f1], jury_composition=[])
    result = evaluate_pr([c1], gt, collapse_critical=True)
    assert result.severity_matches_strict == 1
    assert result.severity_distances == [0]  # collapsed equal


# ---- full compute_metrics ----


def test_compute_metrics_aggregates_across_prs(finding_factory, comment_factory):
    f_pr1 = finding_factory(fid="f-1", line_start=10)
    f_pr2 = finding_factory(fid="f-2", line_start=20)
    gt_by_pr = {
        "pr-1": GroundTruth(pr_id="pr-1", protocol_version="v1", findings=[f_pr1], jury_composition=[]),
        "pr-2": GroundTruth(pr_id="pr-2", protocol_version="v1", findings=[f_pr2], jury_composition=[]),
    }
    run = AgentRun(
        agent_id="test-agent",
        dataset_id="golden-v0",
        comments_per_pr={
            "pr-1": [comment_factory(cid="c-1", line_start=10)],  # TP
            "pr-2": [],  # FN
        },
    )
    result = compute_metrics(run, gt_by_pr)
    assert result.tp == 1
    assert result.fp == 0
    assert result.fn == 1
    assert result.precision == 1.0
    assert result.recall == 0.5
    assert result.n_prs == 2
    assert result.n_gt_defects == 2
