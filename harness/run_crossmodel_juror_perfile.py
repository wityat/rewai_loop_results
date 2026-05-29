"""Tier-2 component mode: per-file Detailed-prompt cross-model runner.

**Why this exists.** The default ``run_crossmodel_juror.py`` packages the
*entire* PR diff into a single LLM call. That is correct semantics for the
``FirstView`` sub-processor (which is a single-shot review over the whole PR),
but **not** for the ``Detailed`` sub-processor, which in production iterates
file-by-file and issues one LLM call per file (see
``DetailedReviewSubProcessor.createGenerationTasks`` /
``DetailedReviewSubProcessor.generate``).

Measuring the Detailed prompt with whole-PR input invalidates the comparison:
the prompt was tuned for ~5-20 KB single-file diffs, not ~80 KB whole-PR
blobs. This runner replicates production semantics:

1. For each candidate PR, iterate over ``candidate.files``.
2. Skip ``is_binary`` and files with empty/missing ``.diff``.
3. For each remaining file, build a per-file user prompt containing only that
   file's path and diff text. Send one LLM call (system_prompt = Detailed).
4. Parse findings, **override the ``file`` field** to the file the call was
   issued for (some models emit "filepath": "<placeholder>" or omit it).
5. Aggregate findings across files into a single ``AgentComment`` list.
6. Write one JSONL line per PR — same schema as the existing crossmodel runner.

**No dedup at this layer.** Production runs a downstream ``ProblemDeduplicator``
and ``SimilarityChecker``; we leave dedup to the matcher (LLM-judge).

**No reflection by default.** Reflection is a per-finding pass; turning it on
multiplies LLM calls by ~1.5-3×. Smoke tests should use ``--no-reflection``.
With reflection on, the reflection budget is whatever the backend supports;
the reflection model is always the SAME backend (per
``feedback_reflection_same_model.md``).

CLI mirrors ``run_crossmodel_juror.py`` — same ``--backend``,
``--prompts-version``, ``--output``, ``--dataset``, ``--gt-ids-from``,
``--limit``, ``--no-resume``, ``--no-reflection``. New args:

    --max-files-per-pr N    Cap per-PR file calls (debug; default unlimited)
    --per-file-diff-limit N Truncate each file's diff to N chars (default 40000)

Resume-on-rerun: PRs already in the output JSONL are skipped. Errors at the
PR-level (no reviewable files counts as success-with-zero-findings, NOT an
error). Per-file LLM failures within a PR are recorded in the errors JSONL
and the remaining files for the same PR continue.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Iterator, Optional

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harness.fetcher import load_env_tokens
from harness.run_crossmodel_juror import (
    PROMPT_PATHS,
    REFLECTION_PATH,
    _PER_BACKEND_MAX_TOKENS,
    Backend,
    BackendError,
    _reflect_one,
    make_backend,
)
from harness.run_rewai_juror import (
    existing_pr_ids,
    load_candidates,
    load_system_prompt,
    parse_findings,
)
from harness.schemas import AgentComment, Candidate, ChangedFile, Severity


# ---------- per-file prompt building ----------

# The production Detailed sub-processor passes `pathToDiff.getDiff()` as the
# user message. That string is a fully-formatted unified diff (with `--- a/...`
# and `+++ b/...` headers and rewAI's custom line-number annotations); the
# path is embedded in the diff text itself.
#
# Our golden candidates store hunks ONLY (no a/b path headers). So we have to
# tell the model the path explicitly. We use a minimal wrapper that mirrors
# production's `appendPrUrlToDiff` shape: `prUrl: <url>\nfile: <path>\n<diff>`.
# This is the smallest deviation from production fidelity we can manage given
# the candidate format.
_PER_FILE_TEMPLATE = """prUrl: {pr_url}
file: {path}

```diff
{diff}
```
"""


def iter_reviewable_files(candidate: Candidate) -> Iterator[ChangedFile]:
    """Yield files that production's DetailedReviewSubProcessor would process.

    Production filters happen upstream (GitDiffService: skip binary, skip
    DELETE-only changes, extension/regex filters). We approximate by skipping
    binary and empty-diff files; extension/regex filters from rewAI config
    are not replicated (would require per-project config — out of scope).
    """
    for f in candidate.files:
        if f.is_binary:
            continue
        if not f.diff or not f.diff.strip():
            continue
        yield f


def build_perfile_user_prompt(
    candidate: Candidate,
    f: ChangedFile,
    diff_limit: int = 40000,
) -> str:
    """Build user prompt for ONE file. Mirrors production's per-file generate()."""
    diff = f.diff or ""
    if len(diff) > diff_limit:
        diff = diff[:diff_limit] + "\n…(truncated)"
    return _PER_FILE_TEMPLATE.format(
        pr_url=candidate.metadata.url,
        path=f.path,
        diff=diff,
    )


# ---------- per-file orchestration ----------


def run_perfile_pr(
    backend: Backend,
    system_prompt: str,
    candidate: Candidate,
    max_tokens: int,
    per_file_diff_limit: int = 40000,
    max_files: Optional[int] = None,
    on_file_error=None,  # callback(path, exc) — for error logging
) -> tuple[list[AgentComment], int]:
    """Run per-file Detailed review on one PR.

    Returns (aggregated_comments, n_llm_calls_attempted).

    A file-level failure is reported via ``on_file_error`` and does NOT abort
    the PR — remaining files continue. The caller decides whether the PR is
    "ok" (some files succeeded), "errored" (all files failed), or "empty"
    (no reviewable files).
    """
    aggregated: list[AgentComment] = []
    n_calls = 0
    files = list(iter_reviewable_files(candidate))
    if max_files is not None:
        files = files[:max_files]
    pr_id = candidate.metadata.pr_id
    for fi, f in enumerate(files):
        user_prompt = build_perfile_user_prompt(
            candidate, f, diff_limit=per_file_diff_limit,
        )
        n_calls += 1
        try:
            raw = backend.chat(
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                max_tokens=max_tokens,
            )
            comments = parse_findings(raw, f"{pr_id}-f{fi:02d}")
            # Force `file` to the path of THIS call. Some models echo the
            # `file:` field from the wrapper, but others hallucinate a path
            # or omit it. Production trusts the per-file association via call
            # context, not via the model's output.
            for c in comments:
                c.file = f.path
            aggregated.extend(comments)
        except Exception as exc:  # noqa: BLE001 — surface every backend exc
            if on_file_error is not None:
                on_file_error(f.path, exc)
            # else: silently drop and continue (unit-test path)
    return aggregated, n_calls


# ---------- orchestrator / CLI ----------


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--backend", required=True,
        choices=sorted([
            "gigachat-2-max", "gigachat-2",
            "claude-opus", "claude-haiku",
            "codex-gpt-5",
            "glm-4-6",
            "qwen-3-5", "deepseek-v4",
        ]),
    )
    parser.add_argument(
        "--prompts-version", required=True,
        choices=sorted(PROMPT_PATHS.keys()),
        help="Prompt variant. Typically detailed_original / detailed_v1 / detailed_v2.",
    )
    parser.add_argument(
        "--dataset", type=Path,
        default=ROOT / "golden_dataset" / "candidates_v5.jsonl",
    )
    parser.add_argument(
        "--gt-ids-from", type=Path, default=None,
        help="Filter candidates to the pr_id set in this JSONL (e.g. main_jury_truth_v5.jsonl).",
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--errors", type=Path, default=None)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--per-pr-delay-s", type=float, default=0.0)
    parser.add_argument("--per-file-diff-limit", type=int, default=40000,
                        help="Per-file diff truncation. Default 40000 chars.")
    parser.add_argument("--max-files-per-pr", type=int, default=0,
                        help="Cap files per PR (0 = unlimited).")
    parser.add_argument("--no-reflection", action="store_true")
    parser.add_argument("--no-resume", action="store_true")
    parser.add_argument("--max-tokens", type=int, default=None)
    args = parser.parse_args(argv)

    env = load_env_tokens(ROOT / ".env")
    deploy_env_path = ROOT / "deploy" / "rewai" / "deploy" / ".env"
    deploy_env = load_env_tokens(deploy_env_path) if deploy_env_path.exists() else {}

    backend = make_backend(args.backend, env, deploy_env)
    prompt_path = PROMPT_PATHS[args.prompts_version]
    system_prompt = load_system_prompt(prompt_path)
    reflection_prompt = (
        REFLECTION_PATH.read_text() if REFLECTION_PATH.exists() else ""
    )

    candidates = load_candidates(args.dataset)
    if args.gt_ids_from and args.gt_ids_from.exists():
        gt_ids: set[str] = set()
        for line in args.gt_ids_from.read_text().splitlines():
            if line.strip():
                gt_ids.add(json.loads(line)["pr_id"])
        candidates = [c for c in candidates if c.metadata.pr_id in gt_ids]
    if args.limit > 0:
        candidates = candidates[: args.limit]

    args.output.parent.mkdir(parents=True, exist_ok=True)
    errors_path = (
        args.errors or args.output.with_suffix(args.output.suffix + ".errors")
    )

    done = set() if args.no_resume else existing_pr_ids(args.output)
    todo = [c for c in candidates if c.metadata.pr_id not in done]

    agent_id = f"crossmodel-{args.backend}-{args.prompts_version}-perfile"
    print(
        f"[perfile] backend={args.backend} prompts={args.prompts_version} "
        f"loaded {len(candidates)} candidates; {len(done)} done; {len(todo)} todo.",
        flush=True,
    )

    max_tokens = (
        args.max_tokens or _PER_BACKEND_MAX_TOKENS.get(args.backend, 16000)
    )
    max_files = args.max_files_per_pr if args.max_files_per_pr > 0 else None

    out_mode = "w" if args.no_resume else "a"
    err_mode = "w" if args.no_resume else "a"
    ok = empty = errs = 0
    n_reflect_kept = n_reflect_drop = n_reflect_down = 0
    consec_pr_failures = 0
    with args.output.open(out_mode) as fout, errors_path.open(err_mode) as ferr:
        for i, cand in enumerate(todo):
            pr_id = cand.metadata.pr_id
            t0 = time.time()
            file_errors: list[tuple[str, str]] = []

            def _err_cb(path: str, exc: Exception) -> None:
                file_errors.append((path, f"{type(exc).__name__}: {exc!s}"[:500]))

            comments, n_calls = run_perfile_pr(
                backend=backend,
                system_prompt=system_prompt,
                candidate=cand,
                max_tokens=max_tokens,
                per_file_diff_limit=args.per_file_diff_limit,
                max_files=max_files,
                on_file_error=_err_cb,
            )

            # Reflection pass — same-backbone, per-finding. Applied AFTER
            # per-file aggregation so reflection sees a unified set.
            if not args.no_reflection and comments and reflection_prompt:
                kept: list[AgentComment] = []
                for c in comments:
                    result = _reflect_one(backend, reflection_prompt, cand, c)
                    if result is None:
                        n_reflect_drop += 1
                    else:
                        if result.text.startswith("[reflected→"):
                            n_reflect_down += 1
                        else:
                            n_reflect_kept += 1
                        kept.append(result)
                comments = kept

            elapsed_ms = int((time.time() - t0) * 1000)
            for c in comments:
                # Per-comment latency: amortised across the PR (we don't track
                # per-file latency separately to keep the schema unchanged).
                c.latency_ms = elapsed_ms

            # Decide status
            if n_calls == 0:
                # No reviewable files — record as ok-with-zero-findings (the
                # PR was processed; production would do the same).
                empty += 1
                status = "empty"
            elif file_errors and not comments:
                # Every file failed — record as PR-level error.
                errs += 1
                consec_pr_failures += 1
                ferr.write(json.dumps({
                    "pr_id": pr_id,
                    "agent_id": agent_id,
                    "n_files_attempted": n_calls,
                    "file_errors": file_errors,
                    "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                }, ensure_ascii=False) + "\n")
                ferr.flush()
                print(
                    f"[perfile] {i+1}/{len(todo)} {pr_id} ALL FILES FAILED "
                    f"({n_calls} attempts)", flush=True,
                )
                # On-prem endpoint flake-protection: skip remaining PRs on
                # 5 consecutive PR-level failures.
                if (args.backend in ("qwen-3-5", "deepseek-v4")
                        and consec_pr_failures >= 5):
                    print(
                        f"[perfile] {args.backend}: 5 consecutive PR failures, "
                        f"skipping remaining {len(todo) - i - 1} PRs.",
                        flush=True,
                    )
                    break
                if args.per_pr_delay_s > 0:
                    time.sleep(args.per_pr_delay_s)
                continue
            else:
                ok += 1
                consec_pr_failures = 0
                status = "ok"
                # Per-file errors (some files failed, some succeeded) still
                # get logged to errors JSONL for audit — but the PR is "ok".
                if file_errors:
                    ferr.write(json.dumps({
                        "pr_id": pr_id,
                        "agent_id": agent_id,
                        "n_files_attempted": n_calls,
                        "n_file_errors": len(file_errors),
                        "file_errors": file_errors,
                        "partial": True,
                        "timestamp": time.strftime(
                            "%Y-%m-%dT%H:%M:%SZ", time.gmtime(),
                        ),
                    }, ensure_ascii=False) + "\n")
                    ferr.flush()

            rec = {
                "pr_id": pr_id,
                "agent_id": agent_id,
                "model": backend.model_label,
                "backend": args.backend,
                "prompts_version": args.prompts_version,
                "mode": "perfile",
                "n_llm_calls": n_calls,
                "n_file_errors": len(file_errors),
                "latency_ms": elapsed_ms,
                "n_findings": len(comments),
                "comments": [c.model_dump(mode="json") for c in comments],
                "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            }
            fout.write(json.dumps(rec, ensure_ascii=False) + "\n")
            fout.flush()
            print(
                f"[perfile] {i+1}/{len(todo)} {pr_id} {status}: "
                f"{n_calls} files, {len(comments)} findings, "
                f"{len(file_errors)} file-errors ({elapsed_ms} ms)",
                flush=True,
            )
            if args.per_pr_delay_s > 0:
                time.sleep(args.per_pr_delay_s)

    print(
        f"[perfile] done: ok={ok} empty={empty} errors={errs} -> {args.output}",
        flush=True,
    )
    if not args.no_reflection:
        print(
            f"[perfile] reflection: kept={n_reflect_kept} "
            f"downgraded={n_reflect_down} dropped={n_reflect_drop}",
            flush=True,
        )
    return 0 if errs == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
