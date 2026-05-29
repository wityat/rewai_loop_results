"""Matching of findings/comments across jurors and agents vs. ground truth.

Two findings match iff (a) same file and overlapping line ranges within tolerance,
AND (b) semantic similarity of `reason`/`text` above threshold.

Semantic similarity is injected as a callable to keep this module lightweight
and testable without requiring sentence-transformers at import time.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Iterable, Optional, Protocol, Sequence, TypeVar

from harness.schemas import AgentComment, Finding

DEFAULT_LINE_TOLERANCE = 3
DEFAULT_SIM_THRESHOLD = 0.75


class HasLocation(Protocol):
    file: str
    line_start: int
    line_end: int


T = TypeVar("T", bound=HasLocation)
U = TypeVar("U", bound=HasLocation)

Embedder = Callable[[str], Sequence[float]]
"""Takes free-form text, returns a fixed-dim vector (any float list)."""


@dataclass(frozen=True)
class Match:
    """A matched pair with similarity score."""

    left_index: int
    right_index: int
    score: float


@dataclass(frozen=True)
class MatchResult:
    matched: list[Match]
    unmatched_left: list[int]
    unmatched_right: list[int]


def line_overlap(a: HasLocation, b: HasLocation, tolerance: int = DEFAULT_LINE_TOLERANCE) -> bool:
    """True if a and b are in the same file and their line ranges overlap within tolerance."""
    if a.file != b.file:
        return False
    a_start = a.line_start - tolerance
    a_end = a.line_end + tolerance
    return not (a_end < b.line_start or b.line_end < a_start)


def cosine(u: Sequence[float], v: Sequence[float]) -> float:
    """Cosine similarity without numpy dependency (keeps module light)."""
    if len(u) != len(v):
        raise ValueError(f"vectors differ in length: {len(u)} vs {len(v)}")
    dot = sum(x * y for x, y in zip(u, v))
    nu = sum(x * x for x in u) ** 0.5
    nv = sum(x * x for x in v) ** 0.5
    if nu == 0.0 or nv == 0.0:
        return 0.0
    return dot / (nu * nv)


def _text_of(item: HasLocation) -> str:
    # Findings have `reason`, AgentComments have `text`. Attribute lookup handles both.
    text = getattr(item, "reason", None) or getattr(item, "text", None)
    if text is None:
        raise AttributeError(f"{type(item).__name__} has neither `reason` nor `text`")
    return text


def match_items(
    left: Sequence[T],
    right: Sequence[U],
    embedder: Optional[Embedder] = None,
    line_tolerance: int = DEFAULT_LINE_TOLERANCE,
    sim_threshold: float = DEFAULT_SIM_THRESHOLD,
) -> MatchResult:
    """Greedy matching by (line overlap) ∧ (semantic similarity ≥ threshold).

    Greedy by descending similarity. Each item can participate in at most one match.
    If `embedder` is None, matching is purely line-based (sim forced to 1.0 on line hit).
    """
    candidates: list[Match] = []
    for i, a in enumerate(left):
        for j, b in enumerate(right):
            if not line_overlap(a, b, line_tolerance):
                continue
            if embedder is None:
                score = 1.0
            else:
                score = cosine(embedder(_text_of(a)), embedder(_text_of(b)))
            if score >= sim_threshold:
                candidates.append(Match(left_index=i, right_index=j, score=score))

    candidates.sort(key=lambda m: m.score, reverse=True)

    used_left: set[int] = set()
    used_right: set[int] = set()
    matched: list[Match] = []
    for cand in candidates:
        if cand.left_index in used_left or cand.right_index in used_right:
            continue
        matched.append(cand)
        used_left.add(cand.left_index)
        used_right.add(cand.right_index)

    unmatched_left = [i for i in range(len(left)) if i not in used_left]
    unmatched_right = [j for j in range(len(right)) if j not in used_right]
    return MatchResult(matched=matched, unmatched_left=unmatched_left, unmatched_right=unmatched_right)


def match_jury_findings(
    juror_findings: dict[str, Sequence[Finding]],
    embedder: Optional[Embedder] = None,
    line_tolerance: int = DEFAULT_LINE_TOLERANCE,
    sim_threshold: float = DEFAULT_SIM_THRESHOLD,
) -> list[dict[str, Finding]]:
    """Cluster findings across N jurors into groups where all members are pairwise matched.

    Uses a union-find over pairwise matches. Returns a list of clusters; each cluster
    is {juror_id: Finding} (juror appears at most once per cluster).

    Findings appearing in only one juror remain as singleton clusters.
    """
    juror_ids = list(juror_findings.keys())
    # Flatten to a global index and remember (juror_id, local_index).
    flat: list[tuple[str, int, Finding]] = []
    for jid in juror_ids:
        for local_i, f in enumerate(juror_findings[jid]):
            flat.append((jid, local_i, f))

    parent = list(range(len(flat)))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb

    # Pairwise match between every pair of distinct jurors.
    for i in range(len(juror_ids)):
        for j in range(i + 1, len(juror_ids)):
            a_jid, b_jid = juror_ids[i], juror_ids[j]
            a_findings = list(juror_findings[a_jid])
            b_findings = list(juror_findings[b_jid])
            result = match_items(a_findings, b_findings, embedder, line_tolerance, sim_threshold)

            # Map local indices back to global flat indices.
            offset_a = next(k for k, (jid, _, _) in enumerate(flat) if jid == a_jid) if a_findings else 0
            offset_b = next(k for k, (jid, _, _) in enumerate(flat) if jid == b_jid) if b_findings else 0
            for m in result.matched:
                union(offset_a + m.left_index, offset_b + m.right_index)

    # Group by root.
    clusters_by_root: dict[int, dict[str, Finding]] = {}
    for idx, (jid, _, f) in enumerate(flat):
        root = find(idx)
        cluster = clusters_by_root.setdefault(root, {})
        # If two findings from the same juror land in the same cluster, keep the higher-confidence one.
        existing = cluster.get(jid)
        if existing is None or f.confidence > existing.confidence:
            cluster[jid] = f

    return list(clusters_by_root.values())


def match_agent_to_ground_truth(
    agent_comments: Sequence[AgentComment],
    ground_truth: Sequence[Finding],
    embedder: Optional[Embedder] = None,
    line_tolerance: int = DEFAULT_LINE_TOLERANCE,
    sim_threshold: float = DEFAULT_SIM_THRESHOLD,
) -> MatchResult:
    """Match an agent's comments to ground-truth findings.

    Convention: left = agent_comments, right = ground_truth.
      matched pairs  -> true positives (TP)
      unmatched_left -> false positives (FP)   — agent said something not in GT
      unmatched_right -> false negatives (FN)  — GT defect agent missed

    Only GT findings with is_defect=True count towards FN. Style/non-defect GT
    entries are filtered by the caller via `real_defects_only` convenience wrapper.
    """
    return match_items(agent_comments, ground_truth, embedder, line_tolerance, sim_threshold)


def real_defects(findings: Iterable[Finding]) -> list[Finding]:
    """Filter findings to actual defects (is_defect=True)."""
    return [f for f in findings if f.is_defect]
