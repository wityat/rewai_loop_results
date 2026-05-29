"""Один-команда генератор `reports/baseline.md` для W17-2.

Запускает `harness.cli evaluate` на обоих baseline-прогонах (juror + full
dry-run), считает дельту, и переписывает таблицу в `reports/baseline.md`.
Юрор-секция и полная диагностика остаются как есть — этот скрипт правит
только цифры.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path
from statistics import mean
from typing import Optional


def _run_evaluate(run_path: Path, gt_path: Path, out_path: Path,
                  agent_id: str, dataset_id: str = "main_v3") -> dict:
    cmd = [
        sys.executable, "-m", "harness.cli", "evaluate",
        "--run", str(run_path), "--ground-truth", str(gt_path),
        "--output", str(out_path),
        "--agent-id", agent_id, "--dataset-id", dataset_id,
        "--collapse-critical",
    ]
    subprocess.run(cmd, check=True, capture_output=True, text=True)
    return json.loads(out_path.read_text())


def _per_pr_summary(run_path: Path) -> dict:
    """Aggregate counts/latency directly from the run JSONL — useful for narrative."""
    n_pr = 0
    n_findings = 0
    sev = Counter()
    latencies: list[int] = []
    nonzero = 0
    for line in run_path.read_text().splitlines():
        if not line.strip():
            continue
        rec = json.loads(line)
        n_pr += 1
        comments = rec.get("comments", []) or []
        if comments:
            nonzero += 1
        n_findings += len(comments)
        for c in comments:
            sev[c.get("severity", "?")] += 1
        lat = rec.get("latency_ms")
        if isinstance(lat, int):
            latencies.append(lat)
    return {
        "n_pr": n_pr,
        "n_findings": n_findings,
        "n_pr_with_findings": nonzero,
        "severity": dict(sev),
        "avg_latency_s": (mean(latencies) / 1000) if latencies else None,
        "p50_latency_s": (sorted(latencies)[len(latencies)//2] / 1000) if latencies else None,
    }


def _delta(a: float, b: float) -> str:
    if a is None or b is None:
        return "—"
    d = b - a
    sign = "+" if d > 0 else ""
    return f"{sign}{d:.2f}"


def _row(label: str, m: dict) -> str:
    return (
        f"| **{label}** | {m['tp']} | {m['fp']} | {m['fn']} | "
        f"{m['precision']:.2f} | {m['recall']:.2f} | {m['fpr']:.2f} | "
        f"{m['severity_accuracy_strict']:.2f} | {m['severity_mae']:.2f} |"
    )


def _delta_row(juror: dict, full: dict) -> str:
    if juror is None or full is None:
        return "| **Δ (full vs juror)** | — | — | — | — | — | — | — | — |"
    return (
        f"| **Δ (full vs juror)** | "
        f"{full['tp']-juror['tp']:+d} | {full['fp']-juror['fp']:+d} | {full['fn']-juror['fn']:+d} | "
        f"{_delta(juror['precision'], full['precision'])} | "
        f"{_delta(juror['recall'], full['recall'])} | "
        f"{_delta(juror['fpr'], full['fpr'])} | "
        f"{_delta(juror['severity_accuracy_strict'], full['severity_accuracy_strict'])} | "
        f"{_delta(juror['severity_mae'], full['severity_mae'])} |"
    )


def main(argv: Optional[list[str]] = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--juror-run", type=Path, default=Path("runs/rewai_baseline_juror.jsonl"))
    p.add_argument("--full-run", type=Path, default=Path("runs/rewai_baseline_full.jsonl"))
    p.add_argument("--ground-truth", type=Path, default=Path("golden_dataset/main_jury_truth_v3.jsonl"))
    p.add_argument("--reports-dir", type=Path, default=Path("reports"))
    p.add_argument("--report-md", type=Path, default=Path("reports/baseline.md"))
    p.add_argument("--allow-missing-full", action="store_true",
                   help="Generate report even if full run is incomplete (juror-only mode)")
    args = p.parse_args(argv)

    args.reports_dir.mkdir(parents=True, exist_ok=True)

    print("[baseline-report] running evaluate on juror run...", flush=True)
    juror_metrics = _run_evaluate(
        args.juror_run, args.ground_truth,
        args.reports_dir / "rewai_baseline_juror_metrics.json",
        "rewai-baseline-juror",
    )
    juror_summary = _per_pr_summary(args.juror_run)

    full_metrics = None
    full_summary = None
    if args.full_run.exists() and args.full_run.stat().st_size > 0:
        try:
            full_summary = _per_pr_summary(args.full_run)
        except Exception as e:
            print(f"[baseline-report] WARN: full-run parse failed: {e}", flush=True)
        if full_summary and full_summary["n_pr"] >= 1:
            print(f"[baseline-report] running evaluate on full run "
                  f"({full_summary['n_pr']}/29 done)...", flush=True)
            full_metrics = _run_evaluate(
                args.full_run, args.ground_truth,
                args.reports_dir / "rewai_baseline_full_metrics.json",
                "rewai-baseline-full",
            )

    # Read existing report and replace the summary table block.
    md = args.report_md.read_text()

    juror_lat = f"{juror_summary['avg_latency_s']:.1f}s" if juror_summary['avg_latency_s'] else "n/a"
    full_lat = (f"{full_summary['avg_latency_s']:.1f}s"
                if full_summary and full_summary['avg_latency_s'] else "n/a")

    table = [
        "| Режим | TP | FP | FN | Precision | Recall | FPR | SevAcc | SevMAE |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
        _row("rewai-juror", juror_metrics),
    ]
    if full_metrics is not None:
        table.append(_row("rewai-full-dryrun", full_metrics))
        table.append(_delta_row(juror_metrics, full_metrics))
    else:
        n = full_summary["n_pr"] if full_summary else 0
        table.append(f"| **rewai-full-dryrun** | _в работе ({n}/29)_ | | | | | | | |")
        table.append("| **Δ (full vs juror)** | _ждём_ | | | | | | | |")

    table_md = "\n".join(table)

    # Replace the table between markdown anchors.
    pattern = re.compile(
        r"(\| Режим \| TP \|.*?(?:\| \*\*Δ \(full vs juror\)\*\* \|[^\n]*))",
        re.DOTALL,
    )
    if pattern.search(md):
        md = pattern.sub(table_md, md, count=1)
    else:
        md = md + "\n\n## Сводная таблица (auto-generated)\n\n" + table_md + "\n"

    # Latency note
    lat_note = f"\nLatency: juror ~{juror_lat} avg/PR; full ~{full_lat} avg/PR.\n"
    if "_Latency note:" not in md:
        md = md.rstrip() + lat_note

    args.report_md.write_text(md)
    print(f"[baseline-report] wrote {args.report_md}", flush=True)

    print()
    print("=== Summary ===")
    print(_row("rewai-juror", juror_metrics))
    if full_metrics:
        print(_row("rewai-full", full_metrics))
        print(_delta_row(juror_metrics, full_metrics))
    return 0


if __name__ == "__main__":
    sys.exit(main())
