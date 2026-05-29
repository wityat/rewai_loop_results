"""Stratified sampler: picks a balanced golden dataset + gold-of-gold from candidates.

Target shape:
  - 30 PRs for the main jury pass (golden dataset)
  - 5 PRs for the student's manual gold-of-gold (used to validate the jury)

Selection respects language diversity, change_type spread, and prefers PRs with
richer review discussion (`num_inline_comments` + depth_hint).
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import Iterable

from harness.schemas import Candidate, ChangeType, DepthHint, SizeBucket

# Languages considered "code" for the selection (docs/config filtered out).
_CODE_LANGUAGES: frozenset[str] = frozenset(
    {
        "java", "kotlin", "scala", "groovy",
        "python", "js", "ts",
        "go", "rust", "c", "cpp",
        "csharp", "vbnet", "fsharp",
        "ruby", "php", "swift", "objc", "dart",
        "elixir", "erlang", "haskell", "lua", "perl", "r", "julia", "clojure",
        "shell", "powershell", "sql",
        "vue", "svelte",
    }
)

_DEPTH_BONUS: dict[str, float] = {
    DepthHint.LOGIC_HEAVY.value: 10.0,
    DepthHint.MIXED.value: 5.0,
    DepthHint.STYLE_ONLY.value: 1.0,
    DepthHint.UNKNOWN.value: 0.0,
}

_CHANGE_BONUS: dict[str, float] = {
    ChangeType.BUGFIX.value: 3.0,
    ChangeType.REFACTOR.value: 3.0,
    ChangeType.HOTFIX.value: 3.0,
    ChangeType.FEATURE.value: 1.5,
    ChangeType.TEST.value: 0.5,
    ChangeType.CHORE.value: 0.5,
    ChangeType.DOCS.value: 0.0,
    ChangeType.UNKNOWN.value: 0.0,
}

_SIZE_BONUS: dict[str, float] = {
    SizeBucket.XS.value: 0.0,
    SizeBucket.S.value: 2.0,
    SizeBucket.M.value: 3.0,
    SizeBucket.L.value: 2.0,
    SizeBucket.XL.value: 0.5,  # big PRs are hard to review but not worthless
}


def score_candidate(c: Candidate) -> float:
    """Higher score = better candidate for a defect-oriented golden dataset."""
    inline = c.tags.num_inline_comments
    return (
        inline * 2.0
        + _DEPTH_BONUS.get(c.tags.depth_hint.value, 0.0)
        + _CHANGE_BONUS.get(c.tags.change_type.value, 0.0)
        + _SIZE_BONUS.get(c.tags.size.value, 0.0)
    )


@dataclass
class SelectionConfig:
    target_main: int = 30
    target_gold_of_gold: int = 5
    min_inline_comments: int = 3
    max_per_language_share: float = 0.6  # cap single lang at 60% of main selection
    min_bugfix_refactor: int = 8  # minimum combined bugfix+refactor+hotfix in main
    deterministic_tiebreak: bool = True  # sort by pr_id after score for reproducibility


@dataclass
class SelectionReport:
    main: list[Candidate]
    gold_of_gold: list[Candidate]
    eligible_count: int
    rejected_reasons: Counter
    distribution_main: dict[str, dict]


def _rejection_reason(c: Candidate, cfg: SelectionConfig) -> str | None:
    if c.tags.language not in _CODE_LANGUAGES:
        return f"non_code_language:{c.tags.language}"
    if c.tags.num_inline_comments < cfg.min_inline_comments:
        return f"too_few_inline_comments:{c.tags.num_inline_comments}"
    return None


def _key(c: Candidate, cfg: SelectionConfig) -> tuple:
    score = score_candidate(c)
    if cfg.deterministic_tiebreak:
        return (-score, c.metadata.pr_id)
    return (-score,)


def select(candidates: Iterable[Candidate], cfg: SelectionConfig) -> SelectionReport:
    rejected: Counter = Counter()
    eligible: list[Candidate] = []
    for c in candidates:
        reason = _rejection_reason(c, cfg)
        if reason:
            rejected[reason] += 1
        else:
            eligible.append(c)

    scored = sorted(eligible, key=lambda c: _key(c, cfg))

    # ---- gold-of-gold: top scored with language diversity ----
    gold: list[Candidate] = []
    used_langs: set[str] = set()
    for c in scored:
        if len(gold) >= cfg.target_gold_of_gold:
            break
        if c.tags.language not in used_langs:
            gold.append(c)
            used_langs.add(c.tags.language)
    # Fill remaining slots if not enough distinct languages.
    for c in scored:
        if len(gold) >= cfg.target_gold_of_gold:
            break
        if c not in gold:
            gold.append(c)

    gold_ids = {c.metadata.pr_id for c in gold}
    pool = [c for c in scored if c.metadata.pr_id not in gold_ids]

    # ---- main selection: greedy with language cap + bugfix/refactor floor ----
    max_per_lang = max(int(cfg.target_main * cfg.max_per_language_share), 1)
    lang_counts: Counter = Counter()
    change_counts: Counter = Counter()
    main: list[Candidate] = []
    deferred: list[Candidate] = []

    def change_is_bugfix_like(c: Candidate) -> bool:
        return c.tags.change_type.value in {
            ChangeType.BUGFIX.value,
            ChangeType.REFACTOR.value,
            ChangeType.HOTFIX.value,
        }

    # Phase 1: greedy by score respecting the per-language cap.
    for c in pool:
        if len(main) >= cfg.target_main:
            break
        if lang_counts[c.tags.language] >= max_per_lang:
            deferred.append(c)
            continue
        main.append(c)
        lang_counts[c.tags.language] += 1
        change_counts[c.tags.change_type.value] += 1

    # Phase 2: ensure bugfix/refactor/hotfix floor by swapping in bugfix-like candidates.
    bugfix_total = sum(change_counts[t] for t in ("bugfix", "refactor", "hotfix"))
    if bugfix_total < cfg.min_bugfix_refactor:
        main_ids = {c.metadata.pr_id for c in main}
        # All bugfix-like candidates not already in main (deferred + leftover pool).
        bugfix_available = sorted(
            [c for c in pool if c.metadata.pr_id not in main_ids and change_is_bugfix_like(c)],
            key=lambda c: _key(c, cfg),
        )
        non_bugfix_in_main = sorted(
            [c for c in main if not change_is_bugfix_like(c)],
            key=lambda c: score_candidate(c),  # ascending — swap out lowest-scoring first
        )
        needed = cfg.min_bugfix_refactor - bugfix_total
        swaps = min(needed, len(bugfix_available), len(non_bugfix_in_main))
        for i in range(swaps):
            out = non_bugfix_in_main[i]
            inn = bugfix_available[i]
            main.remove(out)
            lang_counts[out.tags.language] -= 1
            change_counts[out.tags.change_type.value] -= 1
            main.append(inn)
            lang_counts[inn.tags.language] += 1
            change_counts[inn.tags.change_type.value] += 1

    main.sort(key=lambda c: _key(c, cfg))  # final order by score

    distribution_main = _distribution_of(main)

    return SelectionReport(
        main=main,
        gold_of_gold=gold,
        eligible_count=len(eligible),
        rejected_reasons=rejected,
        distribution_main=distribution_main,
    )


def _distribution_of(candidates: list[Candidate]) -> dict[str, dict]:
    return {
        "provider": dict(Counter(c.metadata.provider for c in candidates)),
        "language": dict(Counter(c.tags.language for c in candidates)),
        "size": dict(Counter(c.tags.size.value for c in candidates)),
        "change_type": dict(Counter(c.tags.change_type.value for c in candidates)),
        "depth_hint": dict(Counter(c.tags.depth_hint.value for c in candidates)),
        "num_comments": dict(Counter(c.tags.num_comments.value for c in candidates)),
        "has_tests": dict(Counter(c.tags.has_tests for c in candidates)),
    }
