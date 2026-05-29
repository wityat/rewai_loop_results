"""Jury aggregation + inter-rater agreement metrics.

Given N jurors' Finding outputs per PR, produces a single GroundTruth per PR
and reports Fleiss' kappa (binary is_defect), Krippendorff's alpha (ordinal
severity), and mean pairwise severity distance — per labeling_protocol §6.4-6.5.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from statistics import median
from typing import Optional

from harness.matching import Embedder, match_jury_findings
from harness.schemas import (
    Category,
    Finding,
    GroundTruth,
    JurorOutput,
    Severity,
    Source,
    Verdict,
    category_priority,
)


@dataclass
class AgreementReport:
    fleiss_kappa_is_defect: Optional[float]
    krippendorff_alpha_severity: Optional[float]
    mean_pairwise_severity_distance: Optional[float]
    n_clusters: int
    n_jurors: int


@dataclass
class JuryAggregation:
    ground_truth: GroundTruth
    agreement: AgreementReport
    disagreement_clusters: list[dict[str, Finding]]
    """Clusters where jurors split on is_defect or severity range > 1 — for adjudication."""
    single_juror_clusters: list[dict[str, Finding]]
    """Clusters with only one juror — arbiter must accept/reject individually."""


# ---------- aggregation ----------


def aggregate_cluster(cluster: dict[str, Finding], finding_id: str) -> Finding:
    """Reduce one matched cluster (juror_id -> Finding) to a single Finding via majority/median."""
    findings = list(cluster.values())
    n = len(findings)

    # is_defect: majority vote; tie -> True (don't silently drop a possible defect; adjudicate later).
    true_votes = sum(1 for f in findings if f.is_defect)
    is_defect = true_votes * 2 >= n  # true if >= half

    # category: mode; tie-break by priority order (SECURITY > BUG > ...).
    cat_counter = Counter(f.category for f in findings)
    max_count = max(cat_counter.values())
    top_cats = [c for c, cnt in cat_counter.items() if cnt == max_count]
    category: Category = max(top_cats, key=category_priority)

    # severity: median of numeric levels.
    levels = sorted(f.severity.level for f in findings)
    med_level = int(round(median(levels)))
    severity = Severity.from_level(med_level)

    # confidence_final: mean among jurors who agreed with the chosen is_defect vote.
    agreeing = [f.confidence for f in findings if f.is_defect == is_defect]
    confidence_final = sum(agreeing) / len(agreeing) if agreeing else 0.0

    # pick a reference finding for location and reason (highest-confidence agreeing juror).
    ref = max(
        (f for f in findings if f.is_defect == is_defect),
        key=lambda f: f.confidence,
        default=findings[0],
    )

    return Finding(
        finding_id=finding_id,
        file=ref.file,
        line_start=min(f.line_start for f in findings),
        line_end=max(f.line_end for f in findings),
        category=category,
        severity=severity,
        is_defect=is_defect,
        source=ref.source,
        historical_comment_id=ref.historical_comment_id,
        original_severity=ref.original_severity,
        verdict=ref.verdict,
        reason=ref.reason,
        confidence=confidence_final,
    )


def _is_disagreement(cluster: dict[str, Finding]) -> bool:
    findings = list(cluster.values())
    if len({f.is_defect for f in findings}) > 1:
        return True
    sev_levels = [f.severity.level for f in findings]
    return (max(sev_levels) - min(sev_levels)) > 1 if sev_levels else False


def aggregate_jury(
    pr_id: str,
    juror_outputs: list[JurorOutput],
    protocol_version: str,
    embedder: Optional[Embedder] = None,
    line_tolerance: int = 3,
    sim_threshold: float = 0.75,
) -> JuryAggregation:
    """Aggregate all jurors' findings for one PR into a single GroundTruth + agreement report."""
    juror_findings = {jo.juror_id: jo.findings for jo in juror_outputs}
    clusters = match_jury_findings(juror_findings, embedder, line_tolerance, sim_threshold)

    aggregated: list[Finding] = []
    disagreement: list[dict[str, Finding]] = []
    singletons: list[dict[str, Finding]] = []
    for i, cluster in enumerate(clusters):
        if len(cluster) == 1:
            singletons.append(cluster)
            continue
        if _is_disagreement(cluster):
            disagreement.append(cluster)
        aggregated.append(aggregate_cluster(cluster, finding_id=f"agg-{i:03d}"))

    agreement = compute_agreement(clusters, list(juror_findings.keys()))

    return JuryAggregation(
        ground_truth=GroundTruth(
            pr_id=pr_id,
            protocol_version=protocol_version,
            findings=aggregated,
            jury_composition=list(juror_findings.keys()),
        ),
        agreement=agreement,
        disagreement_clusters=disagreement,
        single_juror_clusters=singletons,
    )


# ---------- agreement metrics ----------


def fleiss_kappa_binary(clusters_ratings: list[list[bool]]) -> Optional[float]:
    """Fleiss' kappa for binary ratings (is_defect: True/False).

    clusters_ratings: one list per item, with len = number of raters who rated it.
    Items with fewer than 2 ratings are skipped.
    """
    usable = [r for r in clusters_ratings if len(r) >= 2]
    if not usable:
        return None

    # Fleiss' kappa assumes fixed n raters per item. We normalize by taking
    # the minimum count across usable items (most conservative; honest when jury sizes vary).
    n = min(len(r) for r in usable)
    N = len(usable)
    if n < 2 or N < 2:
        return None

    # For each item, count categories True/False among the first n raters.
    trimmed = [r[:n] for r in usable]
    k = 2  # categories
    Pi = []
    for r in trimmed:
        counts = [sum(1 for x in r if x), sum(1 for x in r if not x)]
        Pi.append((sum(c * c for c in counts) - n) / (n * (n - 1)))
    P_bar = sum(Pi) / N

    # Category marginals.
    total_ratings = N * n
    p = [
        sum(sum(1 for x in r if x) for r in trimmed) / total_ratings,
        sum(sum(1 for x in r if not x) for r in trimmed) / total_ratings,
    ]
    Pe = sum(pj * pj for pj in p)

    if Pe >= 1.0:
        return 1.0 if P_bar >= 1.0 else 0.0
    return (P_bar - Pe) / (1 - Pe)


def krippendorff_alpha_ordinal(clusters_ratings: list[list[int]]) -> Optional[float]:
    """Krippendorff's alpha for ordinal data (severity levels 1..4).

    Uses the ordinal distance function: d²(c, c') = (sum of frequencies between c and c')².
    Simplified implementation sufficient for small datasets (N < 1000).

    Reference: Krippendorff (2011), "Computing Krippendorff's Alpha-Reliability".
    """
    usable = [r for r in clusters_ratings if len(r) >= 2]
    if not usable:
        return None

    # Flatten all ratings to compute marginal frequencies n_c.
    all_values: list[int] = [v for r in usable for v in r]
    if not all_values:
        return None
    value_counts = Counter(all_values)
    ordered_values = sorted(value_counts.keys())

    # Coincidence matrix o_{cc'}: for each item with m raters, contribution is
    # (n_{ic} * n_{ic'}) / (m - 1) for c != c', else n_{ic}*(n_{ic} - 1)/(m-1).
    o: dict[tuple[int, int], float] = {}
    for r in usable:
        m = len(r)
        if m < 2:
            continue
        counts = Counter(r)
        for c in counts:
            for c2 in counts:
                if c == c2:
                    inc = counts[c] * (counts[c] - 1) / (m - 1)
                else:
                    inc = counts[c] * counts[c2] / (m - 1)
                o[(c, c2)] = o.get((c, c2), 0.0) + inc

    total_o = sum(o.values())
    if total_o == 0:
        return None

    # Ordinal distance: d²(c, c') = (n_c/2 + sum_{g between c and c'} n_g + n_{c'}/2)²
    # Computed over marginals n_c = sum over c' of o_{cc'}.
    nc = {v: sum(o.get((v, v2), 0.0) for v2 in ordered_values) for v in ordered_values}

    def ordinal_d2(c: int, c2: int) -> float:
        if c == c2:
            return 0.0
        lo, hi = min(c, c2), max(c, c2)
        s = nc[lo] / 2 + nc[hi] / 2
        for g in ordered_values:
            if lo < g < hi:
                s += nc[g]
        return s * s

    # Observed disagreement D_o = sum o_{cc'} * d²(c, c') / total_o
    D_o = sum(o[(c, c2)] * ordinal_d2(c, c2) for (c, c2) in o) / total_o

    # Expected disagreement D_e computed over marginals.
    total_n = sum(nc.values())
    if total_n <= 1:
        return None
    D_e_num = 0.0
    for c in ordered_values:
        for c2 in ordered_values:
            D_e_num += nc[c] * nc[c2] * ordinal_d2(c, c2)
    D_e = D_e_num / (total_n * (total_n - 1))

    if D_e == 0:
        return 1.0 if D_o == 0 else 0.0
    return 1 - (D_o / D_e)


def mean_pairwise_severity_distance(clusters: list[dict[str, Finding]]) -> Optional[float]:
    """Average |severity_i - severity_j| across all pairs of jurors within each cluster."""
    distances: list[int] = []
    for cluster in clusters:
        levels = [f.severity.level for f in cluster.values()]
        for i in range(len(levels)):
            for j in range(i + 1, len(levels)):
                distances.append(abs(levels[i] - levels[j]))
    if not distances:
        return None
    return sum(distances) / len(distances)


def compute_agreement(
    clusters: list[dict[str, Finding]], juror_ids: list[str]
) -> AgreementReport:
    """Compute all three agreement stats from matched clusters."""
    is_defect_ratings: list[list[bool]] = []
    severity_ratings: list[list[int]] = []
    for cluster in clusters:
        if len(cluster) < 2:
            continue
        is_defect_ratings.append([f.is_defect for f in cluster.values()])
        severity_ratings.append([f.severity.level for f in cluster.values()])

    return AgreementReport(
        fleiss_kappa_is_defect=fleiss_kappa_binary(is_defect_ratings),
        krippendorff_alpha_severity=krippendorff_alpha_ordinal(severity_ratings),
        mean_pairwise_severity_distance=mean_pairwise_severity_distance(clusters),
        n_clusters=len(clusters),
        n_jurors=len(juror_ids),
    )
