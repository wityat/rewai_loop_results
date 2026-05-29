"""Matching: line overlap, semantic threshold, jury clustering."""

from __future__ import annotations

from harness.matching import (
    cosine,
    line_overlap,
    match_items,
    match_jury_findings,
)
from harness.schemas import Severity


def test_cosine_identical():
    assert cosine([1.0, 0.0], [1.0, 0.0]) == 1.0


def test_cosine_orthogonal():
    assert cosine([1.0, 0.0], [0.0, 1.0]) == 0.0


def test_line_overlap_same_line(finding_factory):
    a = finding_factory(line_start=10, line_end=10)
    b = finding_factory(line_start=10, line_end=10)
    assert line_overlap(a, b)


def test_line_overlap_within_tolerance(finding_factory):
    a = finding_factory(line_start=10, line_end=10)
    b = finding_factory(line_start=13, line_end=13)
    assert line_overlap(a, b, tolerance=3)
    assert not line_overlap(a, b, tolerance=2)


def test_line_overlap_different_files(finding_factory):
    a = finding_factory(file="src/a.java", line_start=10, line_end=10)
    b = finding_factory(file="src/b.java", line_start=10, line_end=10)
    assert not line_overlap(a, b)


def test_match_items_exact_match_no_embedder(finding_factory, comment_factory):
    c = comment_factory(cid="c-1", line_start=10, text="something")
    f = finding_factory(fid="f-1", line_start=10, reason="something else")
    result = match_items([c], [f])
    assert len(result.matched) == 1
    assert result.unmatched_left == []
    assert result.unmatched_right == []


def test_match_items_semantic_threshold_rejects_dissimilar(
    finding_factory, comment_factory, stub_embedder
):
    c = comment_factory(line_start=10, text="aaaaaaaaaa")
    f = finding_factory(line_start=10, reason="zzzzzzzzzz")
    result = match_items([c], [f], embedder=stub_embedder, sim_threshold=0.9)
    assert result.matched == []
    assert result.unmatched_left == [0]
    assert result.unmatched_right == [0]


def test_match_items_semantic_threshold_accepts_similar(
    finding_factory, comment_factory, stub_embedder
):
    c = comment_factory(line_start=10, text="null pointer dereference here")
    f = finding_factory(line_start=10, reason="null pointer dereference here")
    result = match_items([c], [f], embedder=stub_embedder, sim_threshold=0.9)
    assert len(result.matched) == 1


def test_match_items_greedy_by_score(finding_factory, comment_factory, stub_embedder):
    # Two comments that both overlap with one finding.
    # Higher-similarity comment should win the greedy match.
    f = finding_factory(line_start=10, reason="sql injection here")
    c_good = comment_factory(cid="c-good", line_start=10, text="sql injection here")
    c_bad = comment_factory(cid="c-bad", line_start=10, text="sql injection ooo")

    result = match_items([c_good, c_bad], [f], embedder=stub_embedder, sim_threshold=0.5)
    assert len(result.matched) == 1
    assert result.matched[0].left_index == 0  # c_good wins


def test_match_jury_three_jurors_agree(finding_factory, juror_factory):
    # All three jurors flag the same line; should collapse to one cluster.
    f1 = finding_factory(fid="f-1", line_start=10)
    f2 = finding_factory(fid="f-2", line_start=10)
    f3 = finding_factory(fid="f-3", line_start=10)
    juror_findings = {"claude": [f1], "gpt": [f2], "gemini": [f3]}
    clusters = match_jury_findings(juror_findings)
    assert len(clusters) == 1
    assert set(clusters[0].keys()) == {"claude", "gpt", "gemini"}


def test_match_jury_one_singleton(finding_factory):
    # Only Claude flags line 10; the other two flag unrelated files.
    shared = finding_factory(fid="sh", line_start=10)
    unrelated_gpt = finding_factory(fid="u-gpt", file="src/other.java", line_start=50)
    unrelated_gem = finding_factory(fid="u-gem", file="src/another.java", line_start=70)
    juror_findings = {
        "claude": [shared],
        "gpt": [unrelated_gpt],
        "gemini": [unrelated_gem],
    }
    clusters = match_jury_findings(juror_findings)
    # 3 singletons (different files or no overlap)
    assert len(clusters) == 3
    for cluster in clusters:
        assert len(cluster) == 1
