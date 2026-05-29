"""Tier 3 post-run quality gate.

100% cleanness threshold: a PR is in the «clean subset» if ALL these hold:
  * `_prComplete` event present with `status: ok`
  * raw_records does NOT contain "Branch not found"
  * raw_records does NOT contain "Произошла ошибка при обработке"
  * raw_records does NOT contain "Connection refused" / "ECONNREFUSED"

PRs failing any check are excluded from the dataset (transparent shrinkage),
not silently merged with bad data into thesis numbers.

Outputs:
  * clean_subset.jsonl   — clean PRs in candidate-schema for matcher rerun
  * contamination_report.md  — table of excluded PRs + reason
  * exit non-zero if clean count < --min-clean-prs threshold
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path

# Patterns that mark a PR as contaminated. Order matters only for the «first
# matching reason» field of the diagnostic output.
_CONTAMINATION_PATTERNS: list[tuple[str, str]] = [
    ("branch_not_found", "Branch not found"),
    ("pod_processing_error", "Произошла ошибка при обработке"),
    ("connection_error", "Connection refused"),
    ("connection_error", "ECONNREFUSED"),
    ("ssl_verify_error", "SSLCertVerificationError"),
]

PR_COMPLETE_TOKEN = '"method":"_prComplete"'
COMPLETE_OK_TOKEN = '"status":"ok"'


@dataclass
class CleanCheckResult:
    is_clean: bool
    reason: str  # "clean" or one of contamination categories


_WAIT_NOTIFICATION_TOKEN = "Ревью будет готово через"


def classify_pr_clean(record: dict, require_complete_marker: bool = True) -> CleanCheckResult:
    """Classify one PR record from the run jsonl as clean / contaminated.

    Args:
        record: jsonl record from a tier3 run
        require_complete_marker: if True (default), absent `_prComplete` is
            contamination. If False (baseline 3.6.1 mode), accept PRs that have
            real review content (real addCommentToPrUrl posts) even without
            the marker — but still reject PRs with errors or only wait-notifications.
    """
    raw = record.get("raw_records", "") or ""

    # 1. Pattern-based contamination first (always strict, regardless of mode)
    for reason_id, pattern in _CONTAMINATION_PATTERNS:
        if pattern in raw:
            return CleanCheckResult(False, reason_id)

    # 2. Completion marker handling
    has_marker = PR_COMPLETE_TOKEN in raw
    if has_marker:
        for line in raw.splitlines():
            if PR_COMPLETE_TOKEN in line:
                if COMPLETE_OK_TOKEN not in line:
                    return CleanCheckResult(False, "completion_status_not_ok")
                break
        # Marker present with status:ok → clean
        return CleanCheckResult(True, "clean")

    if require_complete_marker:
        return CleanCheckResult(False, "no_completion_marker")

    # require_complete_marker=False: accept if real review content present
    has_real_review = False
    for line in raw.splitlines():
        if '"method":"addCommentToPrUrl"' not in line:
            continue
        if _WAIT_NOTIFICATION_TOKEN in line:
            continue
        has_real_review = True
        break
    if has_real_review:
        return CleanCheckResult(True, "clean_no_marker")
    return CleanCheckResult(False, "no_real_review_content")


def _read_golden_ids(golden_path: str) -> set[str]:
    """Return set of pr_ids from a golden truth jsonl (top-level pr_id)."""
    ids: set[str] = set()
    with open(golden_path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            rec = json.loads(line)
            pid = rec.get("pr_id")
            if pid:
                ids.add(pid)
    return ids


def _read_run_records(run_path: str) -> dict[str, dict]:
    """Return mapping pr_id → run-jsonl record (last write wins on duplicates)."""
    out: dict[str, dict] = {}
    with open(run_path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            rec = json.loads(line)
            pid = rec.get("pr_id")
            if not pid:
                continue
            # If the same pr_id appears multiple times, concatenate raw_records
            # (driver records latest, but in capability-merge scenario we may
            # have two records for the same PR).
            existing = out.get(pid)
            if existing is None:
                out[pid] = rec
            else:
                existing["raw_records"] = existing.get("raw_records", "") + rec.get("raw_records", "")
                # keep larger n_findings
                if rec.get("n_findings", 0) > existing.get("n_findings", 0):
                    existing["n_findings"] = rec["n_findings"]
    return out


def _read_selection_records(selection_path: str | None) -> dict[str, dict]:
    """Return mapping pr_id → Candidate-schema record from selection jsonl.

    Used to emit clean_subset.jsonl in driver-acceptable format.
    """
    if not selection_path:
        return {}
    out: dict[str, dict] = {}
    p = Path(selection_path)
    if not p.exists():
        return out
    with p.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            rec = json.loads(line)
            md = rec.get("metadata") or {}
            pid = md.get("pr_id") if isinstance(md, dict) else None
            if pid:
                out[pid] = rec
    return out


@dataclass
class QualityReport:
    total_golden: int
    clean_ids: list[str]
    contaminated_ids: list[tuple[str, str]]  # (pr_id, reason)
    not_in_run_ids: list[str]

    @property
    def clean_count(self) -> int:
        return len(self.clean_ids)

    @property
    def contamination_count(self) -> int:
        return len(self.contaminated_ids) + len(self.not_in_run_ids)


def run_quality_gate(run_path: str, golden_path: str,
                     require_complete_marker: bool = True) -> QualityReport:
    golden_ids = _read_golden_ids(golden_path)
    run_records = _read_run_records(run_path)

    clean_ids: list[str] = []
    contaminated: list[tuple[str, str]] = []
    not_in_run: list[str] = []

    for pid in sorted(golden_ids):
        rec = run_records.get(pid)
        if rec is None:
            not_in_run.append(pid)
            continue
        result = classify_pr_clean(rec, require_complete_marker=require_complete_marker)
        if result.is_clean:
            clean_ids.append(pid)
        else:
            contaminated.append((pid, result.reason))

    return QualityReport(
        total_golden=len(golden_ids),
        clean_ids=sorted(clean_ids),
        contaminated_ids=sorted(contaminated),
        not_in_run_ids=sorted(not_in_run),
    )


def render_contamination_report(report: QualityReport, run_path: str) -> str:
    """Markdown-format the report for human review."""
    lines = [
        f"# Quality Gate Contamination Report",
        "",
        f"**Run:** `{run_path}`",
        f"**Total golden PRs:** {report.total_golden}",
        f"**Clean PRs:** {report.clean_count} ({100 * report.clean_count / max(report.total_golden, 1):.1f} %)",
        f"**Contaminated:** {len(report.contaminated_ids)}",
        f"**Not in run:** {len(report.not_in_run_ids)}",
        "",
        "## Contamination breakdown",
        "",
    ]
    reasons: dict[str, int] = {}
    for _, r in report.contaminated_ids:
        reasons[r] = reasons.get(r, 0) + 1
    if report.not_in_run_ids:
        reasons["not_in_run"] = len(report.not_in_run_ids)
    if not reasons:
        lines.append("(no contamination)")
    else:
        lines.append("| Reason | Count |")
        lines.append("|---|---:|")
        for r, c in sorted(reasons.items(), key=lambda x: -x[1]):
            lines.append(f"| `{r}` | {c} |")
    lines += ["", "## Per-PR detail", "", "| pr_id | status |", "|---|---|"]
    for pid in report.clean_ids:
        lines.append(f"| `{pid}` | clean |")
    for pid, reason in report.contaminated_ids:
        lines.append(f"| `{pid}` | **{reason}** |")
    for pid in report.not_in_run_ids:
        lines.append(f"| `{pid}` | **not_in_run** |")
    lines.append("")
    return "\n".join(lines)


def write_clean_subset(
    report: QualityReport,
    selection_path: str | None,
    out_path: str,
) -> int:
    """Emit clean_subset.jsonl in Candidate schema for matcher use.

    If selection_path is provided, we copy the original Candidate records for
    each clean PR. If not, we emit minimal {pr_id} stubs (matcher will need
    a different ingest path).
    Returns count of records written.
    """
    sel = _read_selection_records(selection_path)
    written = 0
    with open(out_path, "w", encoding="utf-8") as fout:
        for pid in report.clean_ids:
            if pid in sel:
                fout.write(json.dumps(sel[pid], ensure_ascii=False) + "\n")
            else:
                fout.write(json.dumps({"pr_id": pid}) + "\n")
            written += 1
    return written


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--run", required=True, help="Run jsonl path")
    ap.add_argument("--golden", required=True, help="Golden truth jsonl (with top-level pr_id)")
    ap.add_argument("--selection", help="Optional Candidate-schema selection jsonl for clean-subset emission")
    ap.add_argument("--out-clean-subset", required=True, help="Write clean PRs (Candidate schema) here")
    ap.add_argument("--out-report", required=True, help="Write contamination report markdown here")
    ap.add_argument("--min-clean-prs", type=int, default=30,
                    help="Exit non-zero if clean count below this (default 30)")
    ap.add_argument("--no-require-complete-marker", action="store_true",
                    help="Accept PRs without _prComplete marker if they have real review content. "
                         "Use ONLY for baseline rewai 3.6.1 (no DryRunRecorder).")
    args = ap.parse_args(argv)

    report = run_quality_gate(
        args.run, args.golden,
        require_complete_marker=not args.no_require_complete_marker,
    )

    md = render_contamination_report(report, args.run)
    Path(args.out_report).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out_report).write_text(md + "\n", encoding="utf-8")

    Path(args.out_clean_subset).parent.mkdir(parents=True, exist_ok=True)
    n_written = write_clean_subset(report, args.selection, args.out_clean_subset)

    pct = 100 * report.clean_count / max(report.total_golden, 1)
    print(
        f"[quality-gate] golden={report.total_golden} clean={report.clean_count} "
        f"({pct:.1f}%)  contaminated={len(report.contaminated_ids)}  "
        f"not_in_run={len(report.not_in_run_ids)}",
        flush=True,
    )
    print(f"[quality-gate] clean subset → {args.out_clean_subset} ({n_written} records)", flush=True)
    print(f"[quality-gate] report → {args.out_report}", flush=True)

    if report.clean_count < args.min_clean_prs:
        print(
            f"[quality-gate] FAIL: clean_count={report.clean_count} < min={args.min_clean_prs}",
            flush=True,
        )
        return 2
    print(f"[quality-gate] PASS", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
