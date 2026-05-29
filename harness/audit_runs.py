"""Methodological audit of all Cycle 2 cell runs (13 мая 2026).

Iterates over all runs/*.jsonl + matching reports/llm_judge_*_metrics.json
and reports per-cell:
  - Lines / unique PR / duplicate detection
  - Branch-resolution error rate (for cluster cells)
  - n_comments / n_pr_with_findings
  - Final P/R from metrics
  - Trust assessment (HIGH/MEDIUM/LOW)

Used to verify thesis claims in §4.2.7.

Usage:
    .venv/bin/python -m harness.audit_runs
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Optional


CELL_CONFIG = {
    # Cycle 2 cells (v5 corpus, 52 PR, LLM-judge matcher)
    "cell_1_juror_baseline": (
        "runs/rewai_baseline_juror_v5.jsonl",
        "reports/llm_judge_rewai_baseline_juror_v5_metrics.json",
        False,  # is_cluster
    ),
    "cell_3_juror_v1_reflect": (
        "runs/agent_v1_juror_v5.jsonl",
        "reports/llm_judge_agent_v1_juror_v5_metrics.json",
        False,
    ),
    "cell_4_juror_v1_noreflect": (
        "runs/agent_v1_juror_noreflect_v5.jsonl",
        "reports/llm_judge_agent_v1_juror_noreflect_v5_metrics.json",
        False,
    ),
    "cell_v11_juror_v1_threshold": (
        "runs/agent_v1.1_juror_v5.jsonl",
        "reports/llm_judge_agent_v1.1_juror_v5_metrics.json",
        False,
    ),
    "cell_2_full_baseline_run1": (
        "runs/rewai_baseline_full_v5_run1.jsonl",
        "reports/llm_judge_rewai_baseline_full_v5_run1_metrics.json",
        True,
    ),
    "cell_2_full_baseline_run2": (
        "runs/rewai_baseline_full_v5_run2.jsonl",
        "reports/llm_judge_rewai_baseline_full_v5_run2_metrics.json",
        True,
    ),
    "cell_5_full_v1_optimized": (
        "runs/agent_v1_full_v5_run1.jsonl",
        "reports/llm_judge_agent_v1_full_v5_run1_metrics.json",
        True,
    ),
}


def audit_cell(name: str, run_file: str, metrics_file: str, is_cluster: bool) -> dict:
    """Audit a single cell run and return a structured report."""
    if not os.path.exists(run_file):
        return {"name": name, "status": "MISSING_RUN_FILE", "path": run_file}
    lines = 0
    pr_ids = []
    with_findings = 0
    total_findings = 0
    branch_errors = 0
    latencies = []
    for line in open(run_file):
        lines += 1
        d = json.loads(line)
        pr = d.get("pr_id") or d.get("id")
        pr_ids.append(pr)
        n = d.get("n_findings", len(d.get("comments", [])))
        total_findings += n
        if n > 0:
            with_findings += 1
        latencies.append(d.get("latency_ms", 0))
        if is_cluster:
            content = "".join(d.get("raw_records", []))
            if "Branch not found" in content:
                branch_errors += 1
    uniq = len(set(pr_ids))
    # metrics
    precision = recall = None
    if os.path.exists(metrics_file):
        m = json.load(open(metrics_file))
        precision = m["precision"]
        recall = m["recall"]
    # trust assessment
    issues = []
    if lines != uniq:
        issues.append(f"DUPLICATES ({lines - uniq} dups)")
    if lines < 52:
        issues.append(f"PARTIAL_COVERAGE ({lines}/52)")
    if is_cluster and branch_errors > 26:
        issues.append(f"HIGH_BRANCH_ERR ({branch_errors}/52)")
    elif is_cluster and branch_errors > 0:
        issues.append(f"BRANCH_ERR_CAVEAT ({branch_errors}/52)")

    if not issues:
        trust = "HIGH"
    elif any("HIGH_BRANCH_ERR" in i for i in issues):
        trust = "LOW"
    elif any("PARTIAL_COVERAGE" in i for i in issues) or any("BRANCH_ERR_CAVEAT" in i for i in issues):
        trust = "MEDIUM" if is_cluster else "HIGH"
    else:
        trust = "MEDIUM"
    return {
        "name": name,
        "lines": lines,
        "uniq_pr": uniq,
        "with_findings": with_findings,
        "total_findings": total_findings,
        "branch_errors": branch_errors if is_cluster else None,
        "latency_median_ms": sorted(latencies)[len(latencies) // 2] if latencies else None,
        "precision": precision,
        "recall": recall,
        "trust": trust,
        "issues": issues,
    }


def main() -> int:
    print(f'{"cell":35} {"lines":>5} {"uniq":>5} {"wF":>4} {"sumF":>5} {"brErr":>6} '
          f'{"P":>6} {"R":>6}  trust  issues')
    print("-" * 130)
    for name, (rf, mf, is_cluster) in CELL_CONFIG.items():
        r = audit_cell(name, rf, mf, is_cluster)
        if "status" in r and r["status"] == "MISSING_RUN_FILE":
            print(f"{name:35}  MISSING {r['path']}")
            continue
        p = f"{r['precision']:.3f}" if r["precision"] is not None else "?"
        rec = f"{r['recall']:.3f}" if r["recall"] is not None else "?"
        be = r["branch_errors"] if r["branch_errors"] is not None else "n/a"
        print(
            f"{r['name']:35} {r['lines']:>5} {r['uniq_pr']:>5} {r['with_findings']:>4} "
            f"{r['total_findings']:>5} {str(be):>6} {p:>6} {rec:>6}  {r['trust']:6} "
            f"{'; '.join(r['issues']) if r['issues'] else 'clean'}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
