"""Stratified selection: eligibility, language cap, bugfix floor, gold-of-gold diversity."""

from __future__ import annotations

from harness.schemas import (
    Candidate,
    CandidateTags,
    ChangedFile,
    ChangeType,
    CommentsBucket,
    DepthHint,
    PRMetadata,
    SizeBucket,
)
from harness.selector import SelectionConfig, score_candidate, select


def _cand(
    *,
    pr_id: str,
    language: str = "python",
    size: SizeBucket = SizeBucket.M,
    change_type: ChangeType = ChangeType.FEATURE,
    depth: DepthHint = DepthHint.MIXED,
    inline: int = 5,
    num_human: int = 6,
) -> Candidate:
    return Candidate(
        metadata=PRMetadata(
            pr_id=pr_id,
            provider="gitlab",
            project="proj",
            repository="repo",
            number=int(pr_id.split("!")[-1] or "1"),
            title=f"PR {pr_id}",
            description="",
            author="a",
            state="merged",
            created_at="2026-01-01T00:00:00Z",
            merged_at="2026-01-02T00:00:00Z",
            url="",
        ),
        files=[ChangedFile(path="src/a.py", added_lines=100)],
        review_comments=[],
        tags=CandidateTags(
            language=language,
            size=size,
            num_comments=CommentsBucket.LOW if num_human <= 3 else CommentsBucket.MID,
            num_human_comments=num_human,
            num_bot_comments=0,
            num_inline_comments=inline,
            has_tests=False,
            change_type=change_type,
            depth_hint=depth,
        ),
        total_changed_lines=100,
        fetched_at="2026-04-20T00:00:00Z",
    )


def test_eligibility_rejects_non_code_and_few_comments():
    cands = [
        _cand(pr_id="p!1", language="markdown"),
        _cand(pr_id="p!2", inline=1),  # too few
        _cand(pr_id="p!3"),
    ]
    report = select(cands, SelectionConfig(target_main=5, target_gold_of_gold=0))
    assert report.eligible_count == 1
    assert "non_code_language:markdown" in report.rejected_reasons
    assert any("too_few_inline_comments" in k for k in report.rejected_reasons)


def test_language_cap_applied():
    # 20 python + 3 go candidates, cap at 60% of target_main=10 -> 6 python max.
    cands = []
    for i in range(20):
        cands.append(_cand(pr_id=f"py!{i}", language="python", inline=5, depth=DepthHint.MIXED))
    for i in range(3):
        cands.append(_cand(pr_id=f"go!{i}", language="go", inline=5, depth=DepthHint.MIXED))
    cfg = SelectionConfig(
        target_main=10, target_gold_of_gold=0, min_inline_comments=3,
        max_per_language_share=0.6, min_bugfix_refactor=0,
    )
    report = select(cands, cfg)
    langs = [c.tags.language for c in report.main]
    assert langs.count("python") <= 6  # 60% cap
    assert langs.count("go") >= 3  # all three go's should be there
    assert len(report.main) == 9  # 6 python + 3 go


def test_bugfix_floor_enforced_via_swap():
    # 20 features + 3 bugfixes. Floor = 3. Without swap, greedy would fill with 10 features
    # (since features outrank bugfixes by default score if we tune). We explicitly check
    # that at least 3 bugfixes land in main even when features dominate scoring.
    cands = [_cand(pr_id=f"f!{i}", change_type=ChangeType.FEATURE, inline=10, depth=DepthHint.LOGIC_HEAVY) for i in range(20)]
    cands += [_cand(pr_id=f"b!{i}", change_type=ChangeType.BUGFIX, inline=3, depth=DepthHint.UNKNOWN) for i in range(3)]
    cfg = SelectionConfig(
        target_main=10, target_gold_of_gold=0, min_inline_comments=3,
        max_per_language_share=1.0, min_bugfix_refactor=3,
    )
    report = select(cands, cfg)
    bugfixes = [c for c in report.main if c.tags.change_type == ChangeType.BUGFIX]
    assert len(bugfixes) >= 3


def test_gold_of_gold_prefers_language_diversity():
    # 3 python, 2 go. Gold-of-gold=5 -> should contain both langs.
    cands = [_cand(pr_id=f"py!{i}", language="python", inline=5 + i) for i in range(3)]
    cands += [_cand(pr_id=f"go!{i}", language="go", inline=3 + i) for i in range(2)]
    cfg = SelectionConfig(target_main=0, target_gold_of_gold=5, min_inline_comments=3, min_bugfix_refactor=0)
    report = select(cands, cfg)
    gold_langs = {c.tags.language for c in report.gold_of_gold}
    assert "python" in gold_langs
    assert "go" in gold_langs


def test_score_rewards_logic_heavy_and_inline_comments():
    low = _cand(pr_id="a!1", inline=3, depth=DepthHint.STYLE_ONLY, change_type=ChangeType.DOCS, size=SizeBucket.XS)
    high = _cand(pr_id="a!2", inline=10, depth=DepthHint.LOGIC_HEAVY, change_type=ChangeType.BUGFIX, size=SizeBucket.M)
    assert score_candidate(high) > score_candidate(low)


def test_main_and_gold_are_disjoint():
    cands = [_cand(pr_id=f"c!{i}", inline=3 + i) for i in range(10)]
    # All python -> relax the language cap so we can hit target_main=5.
    cfg = SelectionConfig(
        target_main=5, target_gold_of_gold=3, min_inline_comments=3,
        max_per_language_share=1.0, min_bugfix_refactor=0,
    )
    report = select(cands, cfg)
    main_ids = {c.metadata.pr_id for c in report.main}
    gold_ids = {c.metadata.pr_id for c in report.gold_of_gold}
    assert main_ids.isdisjoint(gold_ids)
    assert len(report.gold_of_gold) == 3
    assert len(report.main) == 5
