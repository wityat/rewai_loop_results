"""CLI entry points for the harness.

Usage:
  python -m harness.cli evaluate --run runs/rewai.jsonl --ground-truth golden_dataset/ground_truth.jsonl \
         --output reports/metrics.json [--collapse-critical]

  python -m harness.cli aggregate-jury --jurors jury/claude.jsonl jury/gpt.jsonl jury/gemini.jsonl \
         --protocol-version v1 --output golden_dataset/ground_truth.jsonl
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path
from typing import Iterable

from harness.aggregation import aggregate_jury
from harness.fetcher import config_from_args_and_env, run as run_fetcher
from harness.jury import build_juror, load_protocol_text, run_jury
from harness.metrics import compute_metrics
from harness.schemas import (
    AgentComment,
    AgentRun,
    Candidate,
    Finding,
    GroundTruth,
    JurorOutput,
)
from harness.selector import SelectionConfig, select


def _read_jsonl(path: Path) -> Iterable[dict]:
    with path.open() as f:
        for line in f:
            line = line.strip()
            if line:
                yield json.loads(line)


def _write_jsonl(path: Path, rows: Iterable[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


def cmd_evaluate(args: argparse.Namespace) -> int:
    run_path = Path(args.run)
    gt_path = Path(args.ground_truth)
    out_path = Path(args.output)

    agent_id = args.agent_id or run_path.stem
    dataset_id = args.dataset_id or gt_path.stem

    comments_per_pr: dict[str, list[AgentComment]] = defaultdict(list)
    for row in _read_jsonl(run_path):
        pr_id = row["pr_id"]
        for c in row.get("comments", []):
            comments_per_pr[pr_id].append(AgentComment.model_validate(c))

    gt_by_pr: dict[str, GroundTruth] = {}
    for row in _read_jsonl(gt_path):
        gt = GroundTruth.model_validate(row)
        gt_by_pr[gt.pr_id] = gt

    run = AgentRun(
        agent_id=agent_id, dataset_id=dataset_id, comments_per_pr=dict(comments_per_pr)
    )

    result = compute_metrics(
        run,
        gt_by_pr,
        embedder=None,  # CLI mode: line-based matching only; use the library API for embeddings.
        line_tolerance=args.line_tolerance,
        sim_threshold=args.sim_threshold,
        collapse_critical=args.collapse_critical,
    )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(result.model_dump_json(indent=2))
    print(
        f"[evaluate] agent={result.agent_id} P={result.precision:.3f} R={result.recall:.3f} "
        f"FPR={result.fpr:.3f} SevAcc={result.severity_accuracy_strict:.3f} "
        f"SevMAE={result.severity_mae:.3f}"
    )
    return 0


def cmd_aggregate_jury(args: argparse.Namespace) -> int:
    protocol_version = args.protocol_version
    out_path = Path(args.output)

    # Group juror outputs by PR.
    by_pr: dict[str, list[JurorOutput]] = defaultdict(list)
    for juror_path in args.jurors:
        for row in _read_jsonl(Path(juror_path)):
            jo = JurorOutput.model_validate(row)
            by_pr[jo.pr_id].append(jo)

    gt_rows = []
    disagreement_log = []
    for pr_id, jurors in by_pr.items():
        agg = aggregate_jury(
            pr_id=pr_id,
            juror_outputs=jurors,
            protocol_version=protocol_version,
            embedder=None,
            line_tolerance=args.line_tolerance,
            sim_threshold=args.sim_threshold,
        )
        gt_rows.append(agg.ground_truth.model_dump())
        disagreement_log.append(
            {
                "pr_id": pr_id,
                "disagreements": len(agg.disagreement_clusters),
                "singletons": len(agg.single_juror_clusters),
                "n_clusters": agg.agreement.n_clusters,
                "fleiss_kappa_is_defect": agg.agreement.fleiss_kappa_is_defect,
                "krippendorff_alpha_severity": agg.agreement.krippendorff_alpha_severity,
                "mean_pairwise_severity_distance": agg.agreement.mean_pairwise_severity_distance,
            }
        )

    _write_jsonl(out_path, gt_rows)

    if args.agreement_report:
        _write_jsonl(Path(args.agreement_report), disagreement_log)

    print(f"[aggregate-jury] {len(gt_rows)} PRs aggregated -> {out_path}")
    if args.agreement_report:
        print(f"[aggregate-jury] agreement report -> {args.agreement_report}")
    return 0


def cmd_fetch_candidates(args: argparse.Namespace) -> int:
    if args.insecure:
        # Silence urllib3 warnings spam when verify=False is intentional (corporate CA).
        try:
            import urllib3

            urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
        except Exception:
            pass
    cfg = config_from_args_and_env(
        bitbucket_url=args.bitbucket_url,
        gitlab_url=args.gitlab_url,
        since_days=args.since_days,
        max_repos_per_provider=args.max_repos_per_provider,
        prs_per_repo=args.prs_per_repo,
        min_comments=args.min_comments,
        max_total_prs=args.max_total_prs,
        env_path=Path(args.env_file),
        verify_tls=not args.insecure,
    )
    if not cfg.bitbucket_url and not cfg.gitlab_url:
        print(
            "[fetch-candidates] Need at least one of --bitbucket-url / --gitlab-url. "
            "Tokens read from .env (BITBUCKET_ACCESS_TOKEN, GITLAB_ACCESS_TOKEN).",
            file=sys.stderr,
        )
        return 2
    n = run_fetcher(cfg, Path(args.output))
    return 0 if n >= 0 else 1


def cmd_select_dataset(args: argparse.Namespace) -> int:
    candidates: list[Candidate] = []
    for row in _read_jsonl(Path(args.candidates)):
        candidates.append(Candidate.model_validate(row))
    if not candidates:
        print(f"[select-dataset] no candidates in {args.candidates}", file=sys.stderr)
        return 1

    cfg = SelectionConfig(
        target_main=args.target_main,
        target_gold_of_gold=args.target_gold,
        min_inline_comments=args.min_inline_comments,
        max_per_language_share=args.max_lang_share,
        min_bugfix_refactor=args.min_bugfix_refactor,
    )
    report = select(candidates, cfg)

    main_path = Path(args.output)
    gold_path = Path(args.gold_output) if args.gold_output else main_path.with_name(
        main_path.stem + "_gold.jsonl"
    )
    report_path = Path(args.report) if args.report else main_path.with_name(
        main_path.stem + "_report.json"
    )

    main_path.parent.mkdir(parents=True, exist_ok=True)
    _write_jsonl(main_path, (c.model_dump(mode="json") for c in report.main))
    _write_jsonl(gold_path, (c.model_dump(mode="json") for c in report.gold_of_gold))
    report_path.write_text(
        json.dumps(
            {
                "eligible_count": report.eligible_count,
                "n_main": len(report.main),
                "n_gold_of_gold": len(report.gold_of_gold),
                "rejected": dict(report.rejected_reasons),
                "distribution_main": report.distribution_main,
                "main_pr_ids": [c.metadata.pr_id for c in report.main],
                "gold_pr_ids": [c.metadata.pr_id for c in report.gold_of_gold],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    print(
        f"[select-dataset] eligible={report.eligible_count} "
        f"-> main={len(report.main)} (→ {main_path}), "
        f"gold-of-gold={len(report.gold_of_gold)} (→ {gold_path}); "
        f"report → {report_path}"
    )
    return 0


def cmd_run_jury(args: argparse.Namespace) -> int:
    candidates: list[Candidate] = []
    for row in _read_jsonl(Path(args.input)):
        candidates.append(Candidate.model_validate(row))
    if not candidates:
        print(f"[run-jury] no candidates in {args.input}", file=sys.stderr)
        return 1

    protocol_text, protocol_version = load_protocol_text(Path(args.protocol))
    print(
        f"[run-jury] {len(candidates)} candidates × {len(args.jurors)} jurors; "
        f"protocol={args.protocol} ({protocol_version})"
    )

    jurors = []
    for spec in args.jurors:
        # Format: provider[:juror_id][:model]
        parts = spec.split(":")
        provider = parts[0]
        juror_id = parts[1] if len(parts) > 1 and parts[1] else None
        model = parts[2] if len(parts) > 2 and parts[2] else None
        jurors.append(build_juror(provider, juror_id=juror_id, model=model))

    counts = run_jury(
        jurors=jurors,
        candidates=candidates,
        protocol_text=protocol_text,
        protocol_version=protocol_version,
        output_dir=Path(args.output_dir),
    )
    total = sum(counts.values())
    print(f"[run-jury] total successful juror-PR labelings: {total}; per-juror: {counts}")
    return 0


def cmd_validate_jury(args: argparse.Namespace) -> int:
    """Validate jury consensus against an independent arbiter labeling (gold-of-gold).

    Per labeling_protocol §6.7: consensus-vs-arbiter Cohen's kappa on is_defect
    must be ≥ 0.7 for the jury to be "trusted" on the main dataset.
    """
    from collections import Counter, defaultdict
    from harness.aggregation import fleiss_kappa_binary
    from harness.matching import match_jury_findings

    # Load jury outputs: {pr_id: {juror_id: JurorOutput}}
    by_pr: dict[str, dict[str, JurorOutput]] = defaultdict(dict)
    for path in args.jurors:
        for row in _read_jsonl(Path(path)):
            jo = JurorOutput.model_validate(row)
            by_pr[jo.pr_id][jo.juror_id] = jo

    arbiter_by_pr: dict[str, JurorOutput] = {}
    for row in _read_jsonl(Path(args.arbiter)):
        jo = JurorOutput.model_validate(row)
        arbiter_by_pr[jo.pr_id] = jo

    overlap = sorted(set(by_pr) & set(arbiter_by_pr))
    if not overlap:
        print(
            "[validate-jury] no overlapping PR ids between jurors and arbiter",
            file=sys.stderr,
        )
        return 1

    per_pr: list[dict] = []
    pairwise_ratings: list[list[bool]] = []  # rows: [arbiter, consensus]; used for Cohen's κ over PRs

    for pr_id in overlap:
        juror_findings = {
            jid: jo.findings for jid, jo in by_pr[pr_id].items()
        }
        juror_findings["_arbiter"] = arbiter_by_pr[pr_id].findings

        clusters = match_jury_findings(juror_findings)

        tp = fp = fn = tn = 0
        sev_matches = 0
        sev_comparisons = 0
        for cluster in clusters:
            has_arbiter = "_arbiter" in cluster
            jurors_only = {k: v for k, v in cluster.items() if k != "_arbiter"}
            if not jurors_only:
                # Arbiter-only finding — jury missed it.
                if has_arbiter and cluster["_arbiter"].is_defect:
                    fn += 1
                continue
            # Majority vote of jury on is_defect.
            j_yes = sum(1 for f in jurors_only.values() if f.is_defect)
            consensus_defect = j_yes * 2 >= len(jurors_only)
            if has_arbiter:
                arb_defect = cluster["_arbiter"].is_defect
                if consensus_defect and arb_defect:
                    tp += 1
                elif consensus_defect and not arb_defect:
                    fp += 1
                elif not consensus_defect and arb_defect:
                    fn += 1
                else:
                    tn += 1
                # Severity match (for defects both agree on).
                if consensus_defect and arb_defect:
                    sev_comparisons += 1
                    # consensus severity: median of juror levels
                    levels = sorted(f.severity.level for f in jurors_only.values())
                    med_level = levels[len(levels) // 2]
                    if med_level == cluster["_arbiter"].severity.level:
                        sev_matches += 1
            else:
                # Jury found something arbiter didn't mention — possible FP,
                # but arbiter may have skipped it. Don't penalize hard here.
                if consensus_defect:
                    fp += 1

        # Cohen's κ treating arbiter and consensus as two raters over matched clusters.
        ratings = []
        for cluster in clusters:
            if "_arbiter" not in cluster:
                continue
            jurors_only = {k: v for k, v in cluster.items() if k != "_arbiter"}
            if not jurors_only:
                continue
            j_yes = sum(1 for f in jurors_only.values() if f.is_defect)
            consensus_defect = j_yes * 2 >= len(jurors_only)
            ratings.append([cluster["_arbiter"].is_defect, consensus_defect])

        # 2-rater Cohen's κ as a special case of Fleiss κ with n=2.
        pair_kappa = fleiss_kappa_binary(ratings) if ratings else None
        pairwise_ratings.extend(ratings)

        precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
        recall = tp / (tp + fn) if (tp + fn) > 0 else 0.0
        per_pr.append(
            {
                "pr_id": pr_id,
                "n_clusters": len(clusters),
                "tp": tp,
                "fp": fp,
                "fn": fn,
                "tn": tn,
                "precision_jury_vs_arbiter": round(precision, 3),
                "recall_jury_vs_arbiter": round(recall, 3),
                "severity_accuracy": round(sev_matches / sev_comparisons, 3)
                if sev_comparisons > 0
                else None,
                "cohen_kappa_consensus_vs_arbiter": None
                if pair_kappa is None
                else round(pair_kappa, 3),
            }
        )

    overall_kappa = fleiss_kappa_binary(pairwise_ratings)
    total_tp = sum(r["tp"] for r in per_pr)
    total_fp = sum(r["fp"] for r in per_pr)
    total_fn = sum(r["fn"] for r in per_pr)
    overall = {
        "n_prs": len(overlap),
        "tp": total_tp,
        "fp": total_fp,
        "fn": total_fn,
        "precision_jury_vs_arbiter": total_tp / (total_tp + total_fp) if (total_tp + total_fp) else 0.0,
        "recall_jury_vs_arbiter": total_tp / (total_tp + total_fn) if (total_tp + total_fn) else 0.0,
        "cohen_kappa_consensus_vs_arbiter_overall": None
        if overall_kappa is None
        else round(overall_kappa, 3),
        "threshold_passes": bool(overall_kappa and overall_kappa >= args.kappa_threshold),
    }

    report = {"overall": overall, "per_pr": per_pr, "threshold": args.kappa_threshold}

    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(
        f"[validate-jury] n_prs={len(overlap)} "
        f"TP={total_tp} FP={total_fp} FN={total_fn} "
        f"P={overall['precision_jury_vs_arbiter']:.3f} R={overall['recall_jury_vs_arbiter']:.3f} "
        f"κ_consensus_vs_arbiter={overall['cohen_kappa_consensus_vs_arbiter_overall']} "
        f"→ {'✅ PASS' if overall['threshold_passes'] else '❌ FAIL'} (threshold {args.kappa_threshold})"
    )
    print(f"[validate-jury] full report → {out}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="harness")
    sub = p.add_subparsers(dest="cmd", required=True)

    e = sub.add_parser("evaluate", help="Evaluate an agent run against ground truth")
    e.add_argument("--run", required=True)
    e.add_argument("--ground-truth", required=True)
    e.add_argument("--output", required=True)
    e.add_argument("--agent-id")
    e.add_argument("--dataset-id")
    e.add_argument("--line-tolerance", type=int, default=3)
    e.add_argument("--sim-threshold", type=float, default=0.75)
    e.add_argument(
        "--collapse-critical",
        action="store_true",
        help="Collapse GT CRITICAL->MAJOR when comparing with 3-level agents like rewAI.",
    )
    e.set_defaults(func=cmd_evaluate)

    a = sub.add_parser("aggregate-jury", help="Aggregate N juror outputs into ground truth")
    a.add_argument("--jurors", nargs="+", required=True)
    a.add_argument("--protocol-version", default="v1")
    a.add_argument("--output", required=True)
    a.add_argument("--agreement-report")
    a.add_argument("--line-tolerance", type=int, default=3)
    a.add_argument("--sim-threshold", type=float, default=0.75)
    a.set_defaults(func=cmd_aggregate_jury)

    f = sub.add_parser(
        "fetch-candidates",
        help="Fetch merged PRs from Bitbucket and/or GitLab into candidates.jsonl",
    )
    f.add_argument("--bitbucket-url", help="Bitbucket Server base URL, e.g. https://bitbucket.example.com")
    f.add_argument("--gitlab-url", help="GitLab base URL, e.g. https://gitlab.example.com")
    f.add_argument("--output", required=True, help="Path to candidates.jsonl")
    f.add_argument("--env-file", default=".env")
    f.add_argument("--since-days", type=int, default=180)
    f.add_argument("--max-repos-per-provider", type=int, default=30)
    f.add_argument("--prs-per-repo", type=int, default=5)
    f.add_argument("--min-comments", type=int, default=1)
    f.add_argument("--max-total-prs", type=int, default=200)
    f.add_argument(
        "--insecure",
        action="store_true",
        help="Disable TLS verification (corporate self-signed CAs). Use with care.",
    )
    f.set_defaults(func=cmd_fetch_candidates)

    s = sub.add_parser(
        "select-dataset",
        help="Stratified sampling: pick main dataset + gold-of-gold from candidates.jsonl",
    )
    s.add_argument("--candidates", required=True, help="Input candidates.jsonl")
    s.add_argument("--output", required=True, help="Output: selected main set")
    s.add_argument("--gold-output", help="Output: gold-of-gold set (default: <output>_gold.jsonl)")
    s.add_argument("--report", help="Output: JSON selection report")
    s.add_argument("--target-main", type=int, default=30)
    s.add_argument("--target-gold", type=int, default=5)
    s.add_argument("--min-inline-comments", type=int, default=3)
    s.add_argument("--max-lang-share", type=float, default=0.6)
    s.add_argument("--min-bugfix-refactor", type=int, default=8)
    s.set_defaults(func=cmd_select_dataset)

    j = sub.add_parser(
        "run-jury",
        help="Run LLM jurors on a candidate/selection set, producing jury/<juror>.jsonl",
    )
    j.add_argument("--input", required=True, help="Input JSONL of Candidates (selection.jsonl)")
    j.add_argument(
        "--jurors",
        nargs="+",
        required=True,
        help=(
            "Juror specs: provider[:juror_id][:model]. Providers: "
            "claude, gemini, groq, glm, deepseek, openai. "
            "Example: claude gemini groq:groq-llama glm"
        ),
    )
    j.add_argument("--protocol", default="golden_dataset/labeling_protocol.md")
    j.add_argument("--output-dir", default="jury")
    j.set_defaults(func=cmd_run_jury)

    v = sub.add_parser(
        "validate-jury",
        help="Validate jury consensus against an arbiter (gold-of-gold) — protocol §6.7",
    )
    v.add_argument("--jurors", nargs="+", required=True, help="Juror JSONL files")
    v.add_argument("--arbiter", required=True, help="Arbiter JSONL file (same PRs)")
    v.add_argument("--output", required=True, help="Output JSON report path")
    v.add_argument("--kappa-threshold", type=float, default=0.7)
    v.set_defaults(func=cmd_validate_jury)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
