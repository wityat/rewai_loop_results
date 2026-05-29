"""Jury aggregation: majority vote, median severity, kappa, disagreement routing."""

from __future__ import annotations

from harness.aggregation import (
    aggregate_cluster,
    aggregate_jury,
    fleiss_kappa_binary,
    krippendorff_alpha_ordinal,
    mean_pairwise_severity_distance,
)
from harness.schemas import Category, Severity


def test_aggregate_cluster_majority_vote(finding_factory):
    f1 = finding_factory(fid="f-1", is_defect=True, severity=Severity.MAJOR, confidence=0.9)
    f2 = finding_factory(fid="f-2", is_defect=True, severity=Severity.MAJOR, confidence=0.8)
    f3 = finding_factory(fid="f-3", is_defect=False, severity=Severity.INFO, confidence=0.7)
    cluster = {"claude": f1, "gpt": f2, "gemini": f3}
    agg = aggregate_cluster(cluster, finding_id="agg-0")
    assert agg.is_defect is True
    assert agg.severity == Severity.MAJOR


def test_aggregate_cluster_severity_median(finding_factory):
    f1 = finding_factory(fid="f-1", severity=Severity.CRITICAL)  # 4
    f2 = finding_factory(fid="f-2", severity=Severity.MAJOR)  # 3
    f3 = finding_factory(fid="f-3", severity=Severity.MINOR)  # 2
    cluster = {"a": f1, "b": f2, "c": f3}
    agg = aggregate_cluster(cluster, finding_id="agg-0")
    assert agg.severity == Severity.MAJOR  # median of [2,3,4] = 3


def test_aggregate_cluster_category_tiebreak_by_priority(finding_factory):
    f_sec = finding_factory(fid="f-1", category=Category.SECURITY)
    f_bug = finding_factory(fid="f-2", category=Category.BUG)
    cluster = {"a": f_sec, "b": f_bug}
    agg = aggregate_cluster(cluster, finding_id="agg-0")
    # Tie -> higher priority wins (SECURITY > BUG).
    assert agg.category == Category.SECURITY


def test_aggregate_cluster_tie_is_defect_defaults_true(finding_factory):
    # 1 True, 1 False -> tie. Protocol §6.4: tie -> True (don't silently drop).
    f_yes = finding_factory(fid="f-1", is_defect=True)
    f_no = finding_factory(fid="f-2", is_defect=False)
    cluster = {"a": f_yes, "b": f_no}
    agg = aggregate_cluster(cluster, finding_id="agg-0")
    assert agg.is_defect is True


def test_fleiss_kappa_perfect_agreement():
    ratings = [[True, True, True], [False, False, False], [True, True, True]]
    kappa = fleiss_kappa_binary(ratings)
    assert kappa == 1.0


def test_fleiss_kappa_chance_agreement_near_zero():
    # Balanced ratings: kappa should be near zero (possibly slightly negative on small N).
    ratings = [
        [True, False, True],
        [False, True, False],
        [True, True, False],
        [False, False, True],
    ]
    kappa = fleiss_kappa_binary(ratings)
    assert kappa is not None
    assert -0.5 < kappa < 0.3


def test_fleiss_kappa_too_few_raters():
    assert fleiss_kappa_binary([[True]]) is None


def test_krippendorff_alpha_perfect():
    ratings = [[3, 3, 3], [2, 2, 2], [4, 4, 4]]
    alpha = krippendorff_alpha_ordinal(ratings)
    assert alpha == 1.0


def test_krippendorff_alpha_some_disagreement():
    # Two items, some ordinal disagreement. Should be < 1 but > 0.
    ratings = [[4, 3, 4], [2, 2, 1]]
    alpha = krippendorff_alpha_ordinal(ratings)
    assert alpha is not None
    assert 0.0 < alpha < 1.0


def test_mean_pairwise_distance(finding_factory):
    c1 = {
        "a": finding_factory(fid="f-1", severity=Severity.CRITICAL),
        "b": finding_factory(fid="f-2", severity=Severity.MAJOR),
        "c": finding_factory(fid="f-3", severity=Severity.MINOR),
    }
    # pairs: CRIT(4)-MAJ(3)=1, CRIT(4)-MIN(2)=2, MAJ(3)-MIN(2)=1 -> mean = 4/3
    dist = mean_pairwise_severity_distance([c1])
    assert dist is not None
    assert abs(dist - 4 / 3) < 1e-9


def test_aggregate_jury_end_to_end(finding_factory, juror_factory):
    # Cluster 1: all 3 jurors flag line 10, is_defect=True. Severity spread: MAJOR/MAJOR/MINOR -> MAJOR.
    c1_claude = finding_factory(fid="c-1a", line_start=10, is_defect=True, severity=Severity.MAJOR)
    c1_gpt = finding_factory(fid="c-1g", line_start=10, is_defect=True, severity=Severity.MAJOR)
    c1_gem = finding_factory(fid="c-1m", line_start=10, is_defect=True, severity=Severity.MINOR)
    # Cluster 2: all 3 flag line 50, all agree on MAJOR.
    c2_claude = finding_factory(fid="c-2a", line_start=50, is_defect=True, severity=Severity.MAJOR)
    c2_gpt = finding_factory(fid="c-2g", line_start=50, is_defect=True, severity=Severity.MAJOR)
    c2_gem = finding_factory(fid="c-2m", line_start=50, is_defect=True, severity=Severity.MAJOR)
    claude = juror_factory("claude", [c1_claude, c2_claude])
    gpt = juror_factory("gpt", [c1_gpt, c2_gpt])
    gemini = juror_factory("gemini", [c1_gem, c2_gem])

    result = aggregate_jury("pr-1", [claude, gpt, gemini], protocol_version="v1")
    assert len(result.ground_truth.findings) == 2
    agg_severities = sorted(f.severity for f in result.ground_truth.findings)
    assert agg_severities == [Severity.MAJOR, Severity.MAJOR]
    for f in result.ground_truth.findings:
        assert f.is_defect is True
    # No severity range >1 in either cluster -> no disagreement.
    assert result.disagreement_clusters == []
    assert result.single_juror_clusters == []
    # All jurors agreed on is_defect=True in both clusters -> perfect kappa.
    assert result.agreement.fleiss_kappa_is_defect == 1.0


def test_aggregate_jury_routes_disagreement(finding_factory, juror_factory):
    # CRITICAL vs INFO on same line -> severity range 3 -> disagreement.
    a = finding_factory(fid="a", line_start=10, is_defect=True, severity=Severity.CRITICAL)
    b = finding_factory(fid="b", line_start=10, is_defect=True, severity=Severity.INFO)
    c = finding_factory(fid="c", line_start=10, is_defect=True, severity=Severity.MAJOR)
    result = aggregate_jury(
        "pr-1",
        [juror_factory("x", [a]), juror_factory("y", [b]), juror_factory("z", [c])],
        protocol_version="v1",
    )
    assert len(result.disagreement_clusters) == 1
