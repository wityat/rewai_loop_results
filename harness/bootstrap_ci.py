"""Bootstrap-CI for baseline runs (W18-3a).

Re-samples 29 PRs with replacement N times, recomputes aggregate
P/R/FPR for each agent (juror / full / v1), and computes 95% CI for
the metric as well as for the pairwise deltas (v1-juror, v1-full,
full-juror).

Per-PR TP/FP/FN is computed ONCE up-front (using the same matching
logic as `harness.cli evaluate`) and bootstrap iterations only resample
the per-PR counters — that's ~1000× faster than re-matching each round.

Usage:
    .venv/bin/python -m harness.bootstrap_ci \\
        --juror runs/rewai_baseline_juror.jsonl \\
        --full runs/rewai_baseline_full.jsonl \\
        --v1 runs/agent_v1_juror.jsonl \\
        --gt golden_dataset/main_jury_truth_v3.jsonl \\
        --n 2000 --seed 42 \\
        --out reports/bootstrap_ci.md
"""

from __future__ import annotations

import argparse
import json
import random
from collections import defaultdict
from pathlib import Path
from typing import Optional

from harness.matching import line_overlap, real_defects
from harness.metrics import evaluate_pr
from harness.schemas import AgentComment, GroundTruth


def _load_run(path: Path) -> dict[str, list[AgentComment]]:
    out: dict[str, list[AgentComment]] = defaultdict(list)
    for line in path.read_text().splitlines():
        if not line.strip():
            continue
        rec = json.loads(line)
        for c in rec.get("comments", []):
            out[rec["pr_id"]].append(AgentComment.model_validate(c))
    return dict(out)


def _load_gt(path: Path) -> dict[str, GroundTruth]:
    out: dict[str, GroundTruth] = {}
    for line in path.read_text().splitlines():
        if not line.strip():
            continue
        gt = GroundTruth.model_validate(json.loads(line))
        out[gt.pr_id] = gt
    return out


def _per_pr_counts(
    run: dict[str, list[AgentComment]],
    gt: dict[str, GroundTruth],
    line_tolerance: int,
    sim_threshold: float,
) -> dict[str, tuple[int, int, int]]:
    """Return {pr_id: (tp, fp, fn)} for every PR in GT (classical line+sim matcher)."""
    out: dict[str, tuple[int, int, int]] = {}
    for pr_id, gt_pr in gt.items():
        comments = run.get(pr_id, [])
        res = evaluate_pr(
            comments, gt_pr,
            line_tolerance=line_tolerance,
            sim_threshold=sim_threshold,
            collapse_critical=True,
        )
        out[pr_id] = (res.tp, res.fp, res.fn)
    return out


def _per_pr_counts_llm_judge_cached(
    run: dict[str, list[AgentComment]],
    gt: dict[str, GroundTruth],
    cache_path: Path,
    line_tolerance: int = 5,
    judge: str = "claude",
) -> dict[str, tuple[int, int, int]]:
    """Return {pr_id: (tp, fp, fn)} using cached LLM-judge verdicts.

    Mirrors the greedy-matching logic of `harness.llm_judge_matcher.judge_pr_pairs`
    + `_compute_metrics`, but reads verdict (same=True/False) from the on-disk
    cache instead of calling Claude. Cache MUST already contain all candidate
    pairs that pass line_overlap pre-filter — missing entries default to
    same=False (precision-priority, identical to llm_judge_matcher fallback).
    """
    from harness.judge_cache import JudgeCache

    cache = JudgeCache(cache_path)
    cache.load()

    out: dict[str, tuple[int, int, int]] = {}
    for pr_id, gt_pr in gt.items():
        comments = run.get(pr_id, [])
        defects = real_defects(gt_pr.findings)

        # Collect candidate pairs (line-overlap pre-filter, same as judge_pr_pairs)
        candidates: list[tuple[int, int, bool]] = []
        for i, a in enumerate(comments):
            for j, g in enumerate(defects):
                if not line_overlap(a, g, line_tolerance):
                    continue
                entry = cache.get(a.file, a.text[:600], g.reason[:600], judge=judge)
                same = bool(entry.same) if entry is not None else False
                candidates.append((i, j, same))

        # Greedy assign by verdict (same=True first), each side at most once
        used_a: set[int] = set()
        used_g: set[int] = set()
        tp = 0
        for i, j, same in sorted(candidates, key=lambda x: (not x[2],)):
            if not same:
                continue
            if i in used_a or j in used_g:
                continue
            used_a.add(i)
            used_g.add(j)
            tp += 1
        fp = sum(1 for k in range(len(comments)) if k not in used_a)
        fn = sum(1 for k in range(len(defects)) if k not in used_g)
        out[pr_id] = (tp, fp, fn)
    return out


def compute_per_pr_counts(
    run_path: Path,
    gt_path: Path,
    matcher: str = "classical",
    cache_path: Optional[Path] = None,
    line_tolerance: int = 3,
    sim_threshold: float = 0.75,
    judge: str = "claude",
) -> dict[str, tuple[int, int, int]]:
    """Compute (TP, FP, FN) per PR for a (run, gt) pair.

    matcher='classical': line-overlap + similarity via harness.metrics.evaluate_pr
    (the standard line+sim matcher used in baseline bootstrap CI).

    matcher='llm_judge_cached': greedy match driven by cached Claude-judge
    verdicts (from harness.judge_cache). Requires cache_path. Missing pairs in
    the cache default to same=False — identical to llm_judge_matcher fallback.
    line_tolerance for the pre-filter is 5 (matches llm_judge_matcher default),
    not the classical 3, since the cache itself was built against that tolerance.

    Returns dict mapping pr_id (every PR in GT) to (tp, fp, fn).
    """
    run = _load_run(run_path)
    gt = _load_gt(gt_path)

    if matcher == "classical":
        return _per_pr_counts(run, gt, line_tolerance, sim_threshold)

    if matcher == "llm_judge_cached":
        if cache_path is None:
            raise ValueError(
                "matcher='llm_judge_cached' requires cache_path to a JudgeCache .jsonl"
            )
        cache_path = Path(cache_path)
        if not cache_path.exists():
            raise FileNotFoundError(f"Judge cache not found: {cache_path}")
        # Use the wider tolerance the cache was built with (llm_judge_matcher default=5).
        return _per_pr_counts_llm_judge_cached(
            run, gt, cache_path, line_tolerance=5, judge=judge,
        )

    raise ValueError(
        f"Unknown matcher: {matcher!r}. Expected 'classical' or 'llm_judge_cached'."
    )


def _aggregate(counts: dict[str, tuple[int, int, int]],
               pr_ids: list[str]) -> tuple[float, float, float]:
    """Aggregate P/R/FPR over a (possibly resampled) list of pr_ids."""
    tp = fp = fn = 0
    for pr_id in pr_ids:
        a, b, c = counts[pr_id]
        tp += a; fp += b; fn += c
    p = tp / (tp + fp) if (tp + fp) else 0.0
    r = tp / (tp + fn) if (tp + fn) else 0.0
    fpr = fp / (tp + fp) if (tp + fp) else 0.0
    return p, r, fpr


def _ci(samples: list[float], lo: float = 2.5, hi: float = 97.5) -> tuple[float, float]:
    s = sorted(samples)
    n = len(s)
    return s[int(n * lo / 100)], s[int(n * hi / 100)]


def _load_llm_judge_per_pr(path: Path) -> dict[str, tuple[int, int, int]]:
    """Load per-PR (tp, fp, fn) from a metrics JSON that contains a 'per_pr' dict.

    The metrics JSON must have been produced by a version of llm_judge_matcher.py
    that saves per-PR breakdowns (future work — see reports/bootstrap_ci_v2.md).
    Format expected::

        {
          "per_pr": {
            "pr-023": {"tp": 1, "fp": 3, "fn": 5},
            ...
          },
          "precision": 0.111, ...
        }

    Raises:
        KeyError: if the file does not contain a 'per_pr' key (current metrics files).
    """
    m = json.load(path.open())
    per_pr = m.get("per_pr") or m.get("by_pr")
    if not per_pr:
        raise KeyError(
            f"'per_pr'/'by_pr' key missing in {path}. "
            "LLM-judge metrics were produced without per-PR breakdown. "
            "See reports/bootstrap_ci_v2.md §Future work."
        )
    return {pr_id: (v["tp"], v["fp"], v["fn"]) for pr_id, v in per_pr.items()}


def main(argv: Optional[list[str]] = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--juror", type=Path, default=Path("runs/rewai_baseline_juror.jsonl"))
    p.add_argument("--full", type=Path, default=Path("runs/rewai_baseline_full.jsonl"))
    p.add_argument("--v1", type=Path, default=Path("runs/agent_v1_juror.jsonl"))
    p.add_argument("--v11", type=Path, default=None,
                   help="optional: agent v1.1 jsonl (e.g. runs/agent_v1.1_juror.jsonl)")
    p.add_argument("--gt", type=Path, default=Path("golden_dataset/main_jury_truth_v3.jsonl"))
    p.add_argument("--n", type=int, default=2000, help="bootstrap iterations")
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--line-tolerance", type=int, default=3)
    p.add_argument("--sim-threshold", type=float, default=0.75)
    p.add_argument("--out", type=Path, default=Path("reports/bootstrap_ci.md"))
    # LLM-judge mode: read per-PR TP/FP/FN from metrics JSON instead of recomputing
    # line+sim. Requires llm_judge_matcher.py to have saved 'per_pr' breakdowns
    # (currently deferred — see reports/bootstrap_ci_v2.md).
    p.add_argument("--llm-judge-metrics", action="store_true",
                   help="Read per-PR TP/FP/FN from llm_judge_*_metrics.json files "
                        "instead of recomputing line+sim. Requires 'per_pr' key in "
                        "each metrics file (future work — see reports/bootstrap_ci_v2.md).")
    p.add_argument("--juror-metrics", type=Path,
                   default=Path("reports/llm_judge_juror_metrics.json"),
                   help="LLM-judge metrics JSON for juror cell (--llm-judge-metrics mode).")
    p.add_argument("--full-metrics", type=Path,
                   default=Path("reports/llm_judge_full_metrics.json"),
                   help="LLM-judge metrics JSON for full cell (--llm-judge-metrics mode).")
    p.add_argument("--v1-metrics", type=Path,
                   default=Path("reports/llm_judge_v1_juror_metrics.json"),
                   help="LLM-judge metrics JSON for v1 cell (--llm-judge-metrics mode).")
    p.add_argument("--v1-noreflect-metrics", type=Path, default=None,
                   help="LLM-judge metrics JSON for v1-noreflect cell (optional).")
    p.add_argument("--v1-full-metrics", type=Path, default=None,
                   help="LLM-judge metrics JSON for v1-full cell (optional, NB stale).")
    # LLM-judge cached mode: drive per-PR matching from a JudgeCache .jsonl
    # (harness.judge_cache) instead of recomputing classical line+sim. The cache
    # is built once via build_judge_cache.py; bootstrap reads verdicts directly.
    p.add_argument("--matcher", choices=("classical", "llm_judge_cached"),
                   default="classical",
                   help="Matcher used to compute per-PR TP/FP/FN. classical=line+sim "
                        "(default), llm_judge_cached=cached Claude-judge verdicts.")
    p.add_argument("--judge", default="claude",
                   help="Judge id for cache lookup (matcher=llm_judge_cached).")
    p.add_argument("--juror-cache", type=Path, default=None,
                   help="JudgeCache .jsonl for the juror run (matcher=llm_judge_cached).")
    p.add_argument("--full-cache", type=Path, default=None,
                   help="JudgeCache .jsonl for the full run (matcher=llm_judge_cached).")
    p.add_argument("--v1-cache", type=Path, default=None,
                   help="JudgeCache .jsonl for the v1 run (matcher=llm_judge_cached).")
    p.add_argument("--v11-cache", type=Path, default=None,
                   help="JudgeCache .jsonl for the v1.1 run (optional).")
    args = p.parse_args(argv)

    rng = random.Random(args.seed)

    if args.matcher == "llm_judge_cached":
        # LLM-judge cached mode: per-PR counts driven by cached Claude verdicts.
        # Each (run, cache) pair feeds compute_per_pr_counts; the bootstrap loop
        # below is then identical to the classical case.
        print("[bootstrap] --matcher=llm_judge_cached: loading runs + judge caches...",
              flush=True)
        gt = _load_gt(args.gt)
        pr_ids_all = sorted(gt.keys())
        run_to_cache: list[tuple[str, Path, Optional[Path]]] = [
            ("juror", args.juror, args.juror_cache),
            ("full", args.full, args.full_cache),
            ("v1", args.v1, args.v1_cache),
        ]
        has_v11 = args.v11 is not None and args.v11.exists()
        if has_v11:
            run_to_cache.append(("v1.1", args.v11, args.v11_cache))
        counts = {}
        for name, run_path, cache_path in run_to_cache:
            if cache_path is None:
                raise SystemExit(
                    f"--matcher=llm_judge_cached requires --{name.replace('.', '')}-cache "
                    f"(missing for run '{name}')"
                )
            counts[name] = compute_per_pr_counts(
                run_path=run_path,
                gt_path=args.gt,
                matcher="llm_judge_cached",
                cache_path=cache_path,
                judge=args.judge,
            )
    elif args.llm_judge_metrics:
        # LLM-judge metrics-JSON mode: load per-PR counts from metrics JSON files.
        # Requires llm_judge_matcher.py to save per-PR data (V.6.1 was added).
        print("[bootstrap] --llm-judge-metrics mode: loading per-PR counts from JSON...",
              flush=True)
        counts = {
            "juror": _load_llm_judge_per_pr(args.juror_metrics),
            "full": _load_llm_judge_per_pr(args.full_metrics),
            "v1": _load_llm_judge_per_pr(args.v1_metrics),
        }
        if args.v1_noreflect_metrics is not None and args.v1_noreflect_metrics.exists():
            counts["v1-noreflect"] = _load_llm_judge_per_pr(args.v1_noreflect_metrics)
        if args.v1_full_metrics is not None and args.v1_full_metrics.exists():
            counts["v1-full"] = _load_llm_judge_per_pr(args.v1_full_metrics)
        pr_ids_all = sorted(set().union(*[c.keys() for c in counts.values()]))
        has_v11 = "v1.1" in counts  # not applicable in llm-judge mode; always False
    else:
        print("[bootstrap] loading runs and ground truth...", flush=True)
        gt = _load_gt(args.gt)
        pr_ids_all = sorted(gt.keys())

        runs = {
            "juror": _load_run(args.juror),
            "full": _load_run(args.full),
            "v1": _load_run(args.v1),
        }
        has_v11 = args.v11 is not None and args.v11.exists()
        if has_v11:
            runs["v1.1"] = _load_run(args.v11)

        print(f"[bootstrap] computing per-PR TP/FP/FN for {len(pr_ids_all)} PR × 3 agents...",
              flush=True)
        counts = {
            name: _per_pr_counts(run, gt, args.line_tolerance, args.sim_threshold)
            for name, run in runs.items()
        }

    # Point estimates
    point = {name: _aggregate(c, pr_ids_all) for name, c in counts.items()}

    # Paired bootstrap: same resampled PR-set used for both agents in the pair.
    # Per-PR TP/FP/FN already computed once; we just resample PR ids and aggregate
    # both agents on the same resample. Pairing reduces variance vs independent
    # resampling because the two agents share dataset noise.
    print(f"[bootstrap] resampling N={args.n} times (paired)...", flush=True)
    samples_p = {n: [] for n in counts}
    samples_r = {n: [] for n in counts}
    samples_fpr = {n: [] for n in counts}
    deltas_p_v1_juror: list[float] = []
    deltas_r_v1_juror: list[float] = []
    deltas_p_full_juror: list[float] = []
    deltas_r_full_juror: list[float] = []
    deltas_p_v1_full: list[float] = []
    deltas_r_v1_full: list[float] = []
    deltas_p_v11_juror: list[float] = []
    deltas_r_v11_juror: list[float] = []
    deltas_p_v11_v1: list[float] = []
    deltas_r_v11_v1: list[float] = []

    for _ in range(args.n):
        resampled = [rng.choice(pr_ids_all) for _ in pr_ids_all]
        agg = {name: _aggregate(c, resampled) for name, c in counts.items()}
        for name in counts:
            samples_p[name].append(agg[name][0])
            samples_r[name].append(agg[name][1])
            samples_fpr[name].append(agg[name][2])
        # paired Δs: both agents see the same resampled PR list, dataset-noise cancels
        deltas_p_v1_juror.append(agg["v1"][0] - agg["juror"][0])
        deltas_r_v1_juror.append(agg["v1"][1] - agg["juror"][1])
        deltas_p_full_juror.append(agg["full"][0] - agg["juror"][0])
        deltas_r_full_juror.append(agg["full"][1] - agg["juror"][1])
        deltas_p_v1_full.append(agg["v1"][0] - agg["full"][0])
        deltas_r_v1_full.append(agg["v1"][1] - agg["full"][1])
        if has_v11:
            deltas_p_v11_juror.append(agg["v1.1"][0] - agg["juror"][0])
            deltas_r_v11_juror.append(agg["v1.1"][1] - agg["juror"][1])
            deltas_p_v11_v1.append(agg["v1.1"][0] - agg["v1"][0])
            deltas_r_v11_v1.append(agg["v1.1"][1] - agg["v1"][1])

    # Build report
    lines: list[str] = []
    lines.append("# Bootstrap 95% CI (W18-3a)\n")
    lines.append(f"- Bootstrap iterations: **{args.n}**, seed={args.seed}")
    lines.append(f"- Resampled 29 PR with replacement; per-PR TP/FP/FN computed once with line_tolerance=±{args.line_tolerance}, sim_threshold={args.sim_threshold}.")
    lines.append(f"- 95% CI = [2.5%, 97.5%] percentiles.\n")

    agent_order = ["juror", "full", "v1"] + (["v1.1"] if has_v11 else [])

    lines.append("## Точечные оценки (на оригинальной выборке)\n")
    lines.append("| Agent | Precision | Recall | FPR |")
    lines.append("|---|---:|---:|---:|")
    for name in agent_order:
        pp, rr, ff = point[name]
        lines.append(f"| {name} | {pp:.3f} | {rr:.3f} | {ff:.3f} |")
    lines.append("")

    lines.append("## 95% CI каждого агента\n")
    lines.append("| Agent | Precision (CI) | Recall (CI) | FPR (CI) |")
    lines.append("|---|---|---|---|")
    for name in agent_order:
        plo, phi = _ci(samples_p[name])
        rlo, rhi = _ci(samples_r[name])
        flo, fhi = _ci(samples_fpr[name])
        lines.append(
            f"| {name} | "
            f"{point[name][0]:.3f} [{plo:.3f}, {phi:.3f}] | "
            f"{point[name][1]:.3f} [{rlo:.3f}, {rhi:.3f}] | "
            f"{point[name][2]:.3f} [{flo:.3f}, {fhi:.3f}] |"
        )
    lines.append("")

    def _pval_one_sided(samples: list[float]) -> float:
        """Bootstrap p-value for H1: Δ > 0 (i.e. P(Δ ≤ 0) under resampling)."""
        return sum(1 for x in samples if x <= 0) / len(samples)

    def _delta_row(label: str, dp: list[float], dr: list[float]) -> str:
        plo95, phi95 = _ci(dp)
        plo90, phi90 = _ci(dp, 5.0, 95.0)
        rlo95, rhi95 = _ci(dr)
        rlo90, rhi90 = _ci(dr, 5.0, 95.0)
        p_mean = sum(dp) / len(dp)
        r_mean = sum(dr) / len(dr)
        pp = _pval_one_sided(dp) if p_mean > 0 else _pval_one_sided([-x for x in dp])
        rp = _pval_one_sided(dr) if r_mean > 0 else _pval_one_sided([-x for x in dr])
        sig95 = lambda lo, hi: "✅" if (lo > 0 or hi < 0) else "❌"
        return (
            f"| {label} | "
            f"{p_mean:+.3f} [{plo95:+.3f}, {phi95:+.3f}] {sig95(plo95, phi95)} | "
            f"[{plo90:+.3f}, {phi90:+.3f}] | "
            f"p={pp:.3f} | "
            f"{r_mean:+.3f} [{rlo95:+.3f}, {rhi95:+.3f}] {sig95(rlo95, rhi95)} | "
            f"p={rp:.3f} |"
        )

    lines.append("## 95% и 90% CI попарных дельт + p-values\n")
    lines.append("- ✅/❌ — пересекает ли 95% CI ноль (классический significance test).")
    lines.append("- 90% CI — менее строгий критерий, часто используется в социально-научных и ВКР-контекстах при малой выборке.")
    lines.append("- p — bootstrap one-sided p-value: P(точечная дельта противоположного знака под ресэмплингом). p<0.05 = значимо на 95%, p<0.10 = на 90%.\n")
    lines.append("| Сравнение | ΔP (95% CI) | ΔP (90% CI) | p(ΔP) | ΔR (95% CI) | p(ΔR) |")
    lines.append("|---|---|---|---:|---|---:|")
    lines.append(_delta_row("v1 − juror", deltas_p_v1_juror, deltas_r_v1_juror))
    lines.append(_delta_row("full − juror", deltas_p_full_juror, deltas_r_full_juror))
    lines.append(_delta_row("v1 − full", deltas_p_v1_full, deltas_r_v1_full))
    if has_v11:
        lines.append(_delta_row("v1.1 − juror", deltas_p_v11_juror, deltas_r_v11_juror))
        lines.append(_delta_row("v1.1 − v1", deltas_p_v11_v1, deltas_r_v11_v1))
    lines.append("")

    lines.append("## Интерпретация\n")
    plo_v1j, phi_v1j = _ci(deltas_p_v1_juror)
    plo_fj, phi_fj = _ci(deltas_p_full_juror)
    rlo_fj, rhi_fj = _ci(deltas_r_full_juror)
    if plo_v1j > 0:
        lines.append("- **v1 vs juror**: разница в precision значима (95% CI выше нуля). v1 reflection wrapper подтверждённо улучшает precision.")
    else:
        lines.append("- **v1 vs juror**: precision-improvement НЕ значим — может быть случайным.")
    if not (plo_fj > 0 or phi_fj < 0):
        lines.append("- **full vs juror (precision)**: CI пересекает 0 — НЕ показано преимущество ни в одну сторону. Тезис «full pipeline хуже» НЕ подтверждается; точечная оценка отрицательная, но в пределах шума.")
    else:
        marker = "хуже" if phi_fj < 0 else "лучше"
        lines.append(f"- **full vs juror (precision)**: статистически значимо — full {marker} (CI не пересекает 0).")
    if not (rlo_fj > 0 or rhi_fj < 0):
        lines.append("- **full vs juror (recall)**: CI пересекает 0 — recall сравним.")
    else:
        marker = "ниже" if rhi_fj < 0 else "выше"
        lines.append(f"- **full vs juror (recall)**: статистически значимо — recall {marker}.")
    lines.append("")

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text("\n".join(lines))
    print(f"[bootstrap] wrote {args.out}", flush=True)
    print()
    for ln in lines[5:]:
        print(ln)
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main())
