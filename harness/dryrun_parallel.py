"""Parallel wrapper around dryrun_driver for fast Tier 3 re-measurement.

Splits a golden PR list into N disjoint buckets, spawns N subprocess instances
of the existing dryrun_driver, each writing to its own jsonl, then merges.

Use only on dryrun pod (not prod). Per [[feedback-helm-upgrade-not-set-image]]
the pod itself is unchanged — we just call its public dryrun API concurrently.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path


def split_prs_into_buckets(prs: list[str], n: int) -> list[list[str]]:
    """Round-robin split into n buckets. Deterministic. n must be >= 1."""
    if n < 1:
        raise ValueError("n must be >= 1")
    buckets: list[list[str]] = [[] for _ in range(n)]
    for idx, pr in enumerate(prs):
        buckets[idx % n].append(pr)
    return buckets


def merge_jsonl_files(input_paths: list[str], output_path: str) -> int:
    """Concatenate jsonl files into one, skipping blanks and missing inputs.

    Returns count of non-blank records written. Order is: all records of
    input_paths[0], then input_paths[1], etc. (preserves per-file order).
    """
    written = 0
    with open(output_path, "w", encoding="utf-8") as out:
        for p in input_paths:
            pp = Path(p)
            if not pp.exists():
                continue
            for line in pp.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    out.write(line + "\n")
                    written += 1
    return written


def spawn_workers(
    selection_files: list[str],
    out_files: list[str],
    stable_window_s: int = 300,
    per_pr_timeout_s: int = 1200,
    base_local_port: int = 18080,
    driver_module: str = "harness.run_rewai_full_dryrun",
    extra_args: list[str] | None = None,
) -> list[int]:
    """Spawn one subprocess per (selection_file, out_file) pair; wait for all.

    Each subprocess invokes:
      python -m <driver_module> --selection <sel> --out <out>
                                --stable-window-s <N> --per-pr-timeout-s <M>
                                --local-port <base_local_port + i>
                                [extra_args...]

    Each worker gets its own --local-port so concurrent kubectl port-forwards
    don't collide on the same TCP port.

    The driver is harness/run_rewai_full_dryrun.py. extra_args is appended to
    every subprocess invocation — use for shared flags like --agent-id, --namespace.
    """
    if len(selection_files) != len(out_files):
        raise ValueError("selection_files and out_files must have same length")

    procs = []
    for i, (sf, of) in enumerate(zip(selection_files, out_files)):
        args = [
            sys.executable, "-m", driver_module,
            "--selection", sf,
            "--out", of,
            "--stable-window-s", str(stable_window_s),
            "--per-pr-timeout-s", str(per_pr_timeout_s),
            "--local-port", str(base_local_port + i),
        ]
        if extra_args:
            args.extend(extra_args)
        p = subprocess.Popen(args)
        procs.append(p)

    return [p.wait() for p in procs]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--golden", required=True,
                    help="golden_v5-style jsonl with pr_id field (one PR per line)")
    ap.add_argument("--out", required=True, help="merged output jsonl path")
    ap.add_argument("--n", type=int, default=4, help="parallel worker count (default 4)")
    ap.add_argument("--work-dir", required=True,
                    help="temp dir for per-worker selection and output files")
    ap.add_argument("--stable-window-s", type=int, default=300)
    ap.add_argument("--per-pr-timeout-s", type=int, default=1200,
                    help="hard upper bound per PR; with _prComplete early-exit "
                         "this rarely fires (default: 20 min)")
    ap.add_argument("--agent-id", default=None,
                    help="pass-through to driver --agent-id (optional)")
    args = ap.parse_args(argv)

    work_dir = Path(args.work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)

    golden_records: list[dict] = []
    with open(args.golden, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                golden_records.append(json.loads(line))

    def _extract_pr_id(rec: dict) -> str:
        # Candidate schema: metadata.pr_id; main_jury_truth schema: top-level pr_id
        md = rec.get("metadata")
        if isinstance(md, dict) and "pr_id" in md:
            return md["pr_id"]
        return rec["pr_id"]

    pr_ids = [_extract_pr_id(r) for r in golden_records]
    by_pr_id = {_extract_pr_id(r): r for r in golden_records}
    buckets = split_prs_into_buckets(pr_ids, n=args.n)

    selection_files: list[str] = []
    out_files: list[str] = []
    for i, b in enumerate(buckets):
        sf = work_dir / f"selection_{i}.jsonl"
        with open(sf, "w", encoding="utf-8") as fh:
            for pr in b:
                # Write the full original record (preserves any extra fields driver needs)
                fh.write(json.dumps(by_pr_id[pr], ensure_ascii=False) + "\n")
        selection_files.append(str(sf))
        out_files.append(str(work_dir / f"out_{i}.jsonl"))

    print(
        f"[parallel] Spawning {args.n} workers across {len(pr_ids)} PRs "
        f"(stable_window={args.stable_window_s}s, per_pr_timeout={args.per_pr_timeout_s}s)",
        flush=True,
    )

    extra: list[str] = []
    if args.agent_id:
        extra.extend(["--agent-id", args.agent_id])

    rcs = spawn_workers(
        selection_files=selection_files,
        out_files=out_files,
        stable_window_s=args.stable_window_s,
        per_pr_timeout_s=args.per_pr_timeout_s,
        extra_args=extra or None,
    )
    failed = [i for i, rc in enumerate(rcs) if rc != 0]
    if failed:
        print(f"[parallel] WARNING: workers {failed} returned non-zero", flush=True)

    n_written = merge_jsonl_files(out_files, args.out)
    print(f"[parallel] Merged {n_written} records → {args.out}", flush=True)
    return 0 if not failed else 2


if __name__ == "__main__":
    raise SystemExit(main())
