"""Diagnose PRs missing `_prComplete` marker in a Tier 3 dryrun jsonl.

Reads the unfiltered tier3 jsonl + the golden_v5 PR list, identifies PRs
without `_prComplete`, and classifies each by event-pattern heuristics.
"""
from __future__ import annotations

import json
from pathlib import Path

PR_COMPLETE_TOKEN = '"method":"_prComplete"'


def pr_has_complete_event(raw_records: str) -> bool:
    """True iff the raw_records string contains at least one _prComplete event."""
    return PR_COMPLETE_TOKEN in raw_records


def find_prs_without_complete(run_jsonl_path: str, golden_jsonl_path: str) -> list[str]:
    """Return sorted list of golden pr_ids that lack `_prComplete` in the run.

    A PR appears 'without complete' if either:
      (a) it's in golden but not in the run at all, or
      (b) it's in the run but none of its records contain _prComplete.

    Multiple records per pr_id are merged: any one record with _prComplete = complete.
    """
    golden_ids: set[str] = set()
    with open(golden_jsonl_path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                golden_ids.add(json.loads(line)["pr_id"])

    complete_ids: set[str] = set()
    with open(run_jsonl_path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            rec = json.loads(line)
            pr_id = rec["pr_id"]
            if pr_has_complete_event(rec.get("raw_records", "")):
                complete_ids.add(pr_id)

    missing = golden_ids - complete_ids
    return sorted(missing)


_WAIT_NOTIFICATION_TOKEN = "Ревью будет готово через"


def classify_pr_outcome(raw_records: str) -> str:
    """Classify a PR's outcome from its raw_records string.

    Returns one of: 'complete', 'no_findings_clean', 'timeout_with_review',
    'timeout_wait_only', 'error'.

    Heuristic order:
      1. _prComplete present → 'complete'.
      2. addCommentToPrUrl with "Нет проблем" body → 'no_findings_clean'
         (agent ran, decided no issues; marker dropped — does not affect recall).
      3. addCommentToPrUrl with body OTHER than wait-notification → 'timeout_with_review'
         (real review posted before pipeline got cut — its inline comments are valid).
      4. addCommentToPrUrl present BUT only with wait-notification body →
         'timeout_wait_only' (review never produced real content before cut;
         contributes 0 TPs — same effect as error, but distinguishable as a
         latency-blocker signal rather than infrastructure failure).
      5. otherwise → 'error' (no review work observed at all).
    """
    if PR_COMPLETE_TOKEN in raw_records:
        return "complete"
    has_real_comment = False
    has_wait_notification = False
    has_empty_report = False
    for line in raw_records.splitlines():
        if '"method":"addCommentToPrUrl"' not in line:
            continue
        if "Нет проблем для отображения" in line:
            has_empty_report = True
        elif _WAIT_NOTIFICATION_TOKEN in line:
            has_wait_notification = True
        else:
            has_real_comment = True
    if has_real_comment:
        return "timeout_with_review"
    if has_empty_report:
        return "no_findings_clean"
    if has_wait_notification:
        return "timeout_wait_only"
    return "error"


def _load_run_records(run_jsonl_path: str) -> dict[str, str]:
    """Return mapping pr_id → concatenated raw_records (merging retries)."""
    merged: dict[str, str] = {}
    with open(run_jsonl_path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            rec = json.loads(line)
            pr_id = rec["pr_id"]
            merged[pr_id] = merged.get(pr_id, "") + rec.get("raw_records", "")
    return merged


def main(argv: list[str] | None = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--run", required=True, help="Path to tier3 dryrun jsonl")
    ap.add_argument("--golden", required=True, help="Path to golden_v5 jsonl")
    ap.add_argument("--out", help="Optional path to write markdown table")
    args = ap.parse_args(argv)

    missing = find_prs_without_complete(args.run, args.golden)
    records = _load_run_records(args.run)

    lines = ["| pr_id | classification | evidence |", "|---|---|---|"]
    counts: dict[str, int] = {}
    for pr_id in missing:
        raw = records.get(pr_id, "")
        if not raw:
            cls = "not_in_run"
            evidence = "no record present in run jsonl"
        else:
            cls = classify_pr_outcome(raw)
            n_events = len([l for l in raw.splitlines() if l.strip()])
            evidence = f"{n_events} events, no _prComplete"
        counts[cls] = counts.get(cls, 0) + 1
        lines.append(f"| `{pr_id}` | {cls} | {evidence} |")

    lines.append("")
    lines.append(f"Summary: {counts}")
    out_text = "\n".join(lines)
    print(out_text)
    if args.out:
        Path(args.out).write_text(out_text + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
