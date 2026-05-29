"""Tier 3 smoke E2E: run 2 PRs (1 GitLab + 1 Bitbucket) through driver, validate output.

Fail-fast contract: if smoke detects «Branch not found», «Произошла ошибка»,
or no `_prComplete`, the caller aborts the full run.

Public surface:
  * pick_smoke_prs(selection_path) → (gl_pr_id, bb_pr_id) — deterministic picks
  * validate_smoke_output(jsonl_path) → (passed, issues: list[str])
  * run_smoke(...) → (passed, issues, smoke_output_path)
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path


def pick_smoke_prs(selection_path: str) -> tuple[str | None, str | None]:
    """Pick first GitLab pr_id + first Bitbucket pr_id from a Candidate-schema selection.

    Returns (gl_pr_id, bb_pr_id). If no GL or BB PRs exist, that slot is None.
    """
    gl = bb = None
    with open(selection_path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            rec = json.loads(line)
            pid = (rec.get("metadata") or {}).get("pr_id")
            if not pid:
                continue
            if gl is None and pid.startswith("gitlab:"):
                gl = pid
            elif bb is None and pid.startswith("bitbucket:"):
                bb = pid
            if gl is not None and bb is not None:
                break
    return gl, bb


def validate_smoke_output(jsonl_path: str) -> tuple[bool, list[str]]:
    """Return (passed, issues). Strict: any contamination fails the smoke."""
    from harness.tier3_quality_gate import classify_pr_clean

    issues: list[str] = []
    p = Path(jsonl_path)
    if not p.exists():
        return False, [f"smoke output missing: {jsonl_path}"]

    n_records = 0
    with p.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            n_records += 1
            rec = json.loads(line)
            result = classify_pr_clean(rec, require_complete_marker=True)
            if not result.is_clean:
                issues.append(f"{rec.get('pr_id', '?')}: {result.reason}")

    if n_records == 0:
        issues.append("no records produced — driver hung or aborted")

    return (len(issues) == 0), issues


def run_smoke(
    selection_path: str,
    out_dir: str,
    stable_window_s: int = 300,
    per_pr_timeout_s: int = 600,
    agent_id: str = "tier3-smoke",
    driver_module: str = "harness.run_rewai_full_dryrun",
) -> tuple[bool, list[str], str]:
    """Run a 2-PR (or 1-PR if only one provider available) smoke E2E.

    Returns (passed, issues, smoke_output_path).
    """
    out_dir_p = Path(out_dir)
    out_dir_p.mkdir(parents=True, exist_ok=True)

    gl_pid, bb_pid = pick_smoke_prs(selection_path)
    picks = [pid for pid in (gl_pid, bb_pid) if pid]
    if not picks:
        return False, ["no PRs to smoke (selection empty?)"], ""

    # Build a smoke-selection containing only the chosen 2 records (Candidate schema)
    smoke_sel = out_dir_p / "smoke_selection.jsonl"
    with open(selection_path, encoding="utf-8") as f_in, open(smoke_sel, "w", encoding="utf-8") as f_out:
        for line in f_in:
            line = line.strip()
            if not line:
                continue
            rec = json.loads(line)
            pid = (rec.get("metadata") or {}).get("pr_id")
            if pid in picks:
                f_out.write(json.dumps(rec, ensure_ascii=False) + "\n")

    smoke_out = out_dir_p / "smoke_run.jsonl"

    print(f"[smoke] running {len(picks)} PRs through driver: {picks}", flush=True)
    args = [
        sys.executable, "-m", driver_module,
        "--selection", str(smoke_sel),
        "--out", str(smoke_out),
        "--stable-window-s", str(stable_window_s),
        "--per-pr-timeout-s", str(per_pr_timeout_s),
        "--agent-id", agent_id,
    ]
    rc = subprocess.call(args)
    if rc != 0:
        return False, [f"driver returned rc={rc}"], str(smoke_out)

    passed, issues = validate_smoke_output(str(smoke_out))
    return passed, issues, str(smoke_out)


def main(argv: list[str] | None = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--selection", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--stable-window-s", type=int, default=300)
    ap.add_argument("--per-pr-timeout-s", type=int, default=600)
    ap.add_argument("--agent-id", default="tier3-smoke")
    args = ap.parse_args(argv)

    passed, issues, smoke_out = run_smoke(
        selection_path=args.selection,
        out_dir=args.out_dir,
        stable_window_s=args.stable_window_s,
        per_pr_timeout_s=args.per_pr_timeout_s,
        agent_id=args.agent_id,
    )

    if passed:
        print(f"[smoke] PASS — output: {smoke_out}", flush=True)
        return 0
    print(f"[smoke] FAIL — issues:", flush=True)
    for i in issues:
        print(f"  - {i}", flush=True)
    return 2


if __name__ == "__main__":
    sys.exit(main())
