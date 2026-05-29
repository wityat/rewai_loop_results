"""LLM-as-judge matcher для baseline оценки.

Замена для line-only matcher'а в `harness/matching.py`. Использует тот же
`ClaudeJuror`-style subprocess pattern что и `harness/jury.py` (запускается
через `claude -p` с использованием Max-подписки → стоимость = $0).

Алгоритм:
1. Pre-filter: пара (agent_comment, gt_finding) проходит line-overlap (±5)
2. Для каждого PR: одним вызовом claude отдаём весь candidate-set,
   получаем JSON-array с verdict'ами {"agent_id":..., "gt_id":..., "same":bool}
3. Greedy matching по verdict'у claude (TP — где same=true)

Cache по hash (file, agent_text, gt_text) — повторные пары не отправляем.

Usage:
    .venv/bin/python -m harness.llm_judge_matcher \\
        --run runs/rewai_baseline_juror.jsonl \\
        --gt golden_dataset/main_jury_truth_v3.jsonl \\
        --out reports/llm_judge_juror_metrics.json \\
        --cache /tmp/claude_judge_cache.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
from collections import defaultdict
from pathlib import Path
from typing import Optional

from harness.matching import line_overlap, real_defects
from harness.schemas import (
    AgentComment,
    Finding,
    GroundTruth,
    Severity,
    SeverityMetric,
    Category,
    CategoryMetric,
    MetricResult,
)


CLAUDE_BIN = os.environ.get("CLAUDE_BIN") or "/root/.nvm/versions/node/v25.9.0/bin/claude"
DEFAULT_MODEL = "claude-opus-4-7"
DEFAULT_LINE_TOLERANCE = 5  # чуть шире чем default — semantic компенсирует


_JUDGE_SYSTEM = """Ты — судья при оценке качества AI code-review агентов.

Тебе дают набор пар (Agent finding, Ground-Truth defect) на одном файле и
близких строках. Для каждой пары решай: описывают ли они ОДИН И ТОТ ЖЕ
дефект (или один из вариантов одного и того же дефекта).

Правила:
- "same"=true ТОЛЬКО когда речь про один и тот же конкретный риск
  (например, race condition в getOrder vs threadsafety в getOrder — same).
- "same"=false когда:
  - Разные риски на тех же строках (NPE vs missing-validation — different).
  - Agent finding "слишком general" — комментирует функцию вообще,
    а GT указывает на конкретный bug внутри.
  - Описывают разные категории (security vs style).
- Близкая по смыслу формулировка → same=true даже если слова разные.
- Игнорируй severity-метки, они независимы.
- Если сомневаешься — выбирай same=false (стрикт-подход для precision-priority).

Выход: JSON-объект с массивом `verdicts`. Каждый verdict — объект с полями
`pair_id` (целое из входа), `same` (bool), `reason` (короткая фраза).
Никакого текста вне JSON.
"""


def _hash_pair(file: str, a_text: str, b_text: str) -> str:
    h = hashlib.sha256()
    h.update(file.encode())
    h.update(b"\x00")
    h.update(a_text.encode())
    h.update(b"\x00")
    h.update(b_text.encode())
    return h.hexdigest()[:16]


def _load_cache(path: Optional[Path]) -> dict[str, dict]:
    if path and path.exists():
        return json.loads(path.read_text())
    return {}


def _save_cache(path: Optional[Path], cache: dict[str, dict]) -> None:
    if path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(cache, ensure_ascii=False, indent=2))


def _claude_call(system: str, user: str, model: str, timeout_s: int = 300) -> str:
    """One-shot call to claude CLI in -p mode. Returns raw stdout."""
    with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False) as tf:
        tf.write(system)
        sp_path = tf.name
    try:
        args = [
            CLAUDE_BIN, "-p",
            "--model", model,
            "--append-system-prompt-file", sp_path,
            "--output-format", "text",
        ]
        r = subprocess.run(args, input=user, capture_output=True, text=True,
                           timeout=timeout_s, check=False)
        if r.returncode != 0:
            raise RuntimeError(f"claude exit={r.returncode}: {r.stderr[:300]}")
        return r.stdout
    finally:
        try: os.unlink(sp_path)
        except OSError: pass


def _extract_verdicts(raw: str) -> list[dict]:
    text = raw.strip()
    if text.startswith("```"):
        nl = text.find("\n")
        last = text.rfind("```")
        if nl >= 0 and last > nl:
            text = text[nl + 1:last].strip()
    start = text.find("{")
    if start < 0:
        return []
    # find matching closing brace
    depth = 0; in_str = False; esc = False; end = -1
    for i in range(start, len(text)):
        ch = text[i]
        if in_str:
            if esc: esc = False
            elif ch == "\\": esc = True
            elif ch == '"': in_str = False
            continue
        if ch == '"': in_str = True
        elif ch == "{": depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                end = i + 1
                break
    if end < 0:
        return []
    obj = json.loads(text[start:end])
    return obj.get("verdicts") or obj.get("matches") or []


def _format_pair_for_prompt(pid: int, agent: AgentComment, gt: Finding) -> str:
    return (
        f"### pair_id={pid}\n"
        f"file: {agent.file}\n"
        f"agent_lines: {agent.line_start}-{agent.line_end}\n"
        f"agent_text: {agent.text[:1200]}\n"
        f"gt_lines: {gt.line_start}-{gt.line_end}\n"
        f"gt_category: {gt.category.value}\n"
        f"gt_text: {gt.reason[:1200]}\n"
    )


def judge_pr_pairs(
    agent_comments: list[AgentComment],
    gt_defects: list[Finding],
    cache: dict[str, dict],
    line_tolerance: int,
    model: str,
) -> list[tuple[int, int, bool]]:
    """For one PR: return list of (agent_idx, gt_idx, is_same) verdicts.

    Pre-filter by line_overlap, then ask claude in batched call.
    """
    # collect candidate pairs
    candidates: list[tuple[int, int, AgentComment, Finding]] = []
    for i, a in enumerate(agent_comments):
        for j, g in enumerate(gt_defects):
            if line_overlap(a, g, line_tolerance):
                candidates.append((i, j, a, g))
    if not candidates:
        return []

    # cache hits
    results: list[tuple[int, int, bool]] = []
    pending: list[tuple[int, int, AgentComment, Finding]] = []
    for i, j, a, g in candidates:
        key = _hash_pair(a.file, a.text[:600], g.reason[:600])
        if key in cache:
            results.append((i, j, bool(cache[key]["same"])))
        else:
            pending.append((i, j, a, g))
    if not pending:
        return results

    # batch ask claude — single call with all pending pairs
    user_lines: list[str] = []
    for pid, (i, j, a, g) in enumerate(pending):
        user_lines.append(_format_pair_for_prompt(pid, a, g))
    user_lines.append(
        "\nRespond with JSON: "
        "{\"verdicts\": [{\"pair_id\": 0, \"same\": true|false, \"reason\": \"...\"}, ...]}"
    )
    user = "\n".join(user_lines)

    raw = _claude_call(_JUDGE_SYSTEM, user, model)
    verdicts = _extract_verdicts(raw)
    by_pid = {v["pair_id"]: v for v in verdicts if "pair_id" in v}

    for pid, (i, j, a, g) in enumerate(pending):
        v = by_pid.get(pid)
        if v is None:
            # fallback: assume not-same (precision-priority)
            same = False
            reason = "(no verdict from judge — defaulted to false)"
        else:
            same = bool(v.get("same"))
            reason = v.get("reason", "")
        key = _hash_pair(a.file, a.text[:600], g.reason[:600])
        cache[key] = {"same": same, "reason": reason}
        results.append((i, j, same))

    return results


def _compute_metrics(
    run: dict[str, list[AgentComment]],
    gt: dict[str, GroundTruth],
    cache: dict[str, dict],
    line_tolerance: int,
    model: str,
    agent_id: str,
    dataset_id: str,
    progress: bool = True,
) -> tuple[MetricResult, dict[str, dict[str, int]]]:
    tp = fp = fn = 0
    sev_strict = 0
    sev_pairs = 0
    sev_distances: list[int] = []
    by_cat: dict[str, dict[str, int]] = defaultdict(lambda: {"tp":0, "fp":0, "fn":0})
    by_sev: dict[str, dict[str, int]] = defaultdict(lambda: {"tp":0, "fp":0, "fn":0})
    # Per-PR breakdown (Task V.6.1 — needed for paired-bootstrap CI v3 in V.6.4).
    # Aggregate invariant: sum(by_pr[*].tp) == tp, same for fp/fn/n_agent_findings/n_gt_defects.
    by_pr: dict[str, dict[str, int]] = {}

    pr_ids = sorted(gt.keys())
    for idx, pr_id in enumerate(pr_ids, 1):
        comments = run.get(pr_id, [])
        defects = real_defects(gt[pr_id].findings)
        verdicts = judge_pr_pairs(comments, defects, cache, line_tolerance, model)
        # Greedy assign by verdict (each agent comment matches at most one GT, vice versa)
        used_a: set[int] = set()
        used_g: set[int] = set()
        local_tp = 0
        local_fp = 0
        local_fn = 0
        for i, j, same in sorted(verdicts, key=lambda x: (not x[2],)):  # same=true first
            if not same: continue
            if i in used_a or j in used_g: continue
            used_a.add(i); used_g.add(j)
            local_tp += 1
            ag = comments[i]; gd = defects[j]
            # severity comparison (with collapse_critical=True for 3-level rewAI)
            gd_sev = gd.severity.collapse_to_3level() if gd.severity == Severity.CRITICAL else gd.severity
            if gd_sev == ag.severity:
                sev_strict += 1
            sev_distances.append(abs(gd_sev.level - ag.severity.level))
            sev_pairs += 1
            cat = gd.category.value
            by_cat[cat]["tp"] += 1
            by_sev[gd_sev.value]["tp"] += 1
        # FP: comments not matched
        for k, c in enumerate(comments):
            if k not in used_a:
                fp += 1
                local_fp += 1
                by_cat["UNCATEGORIZED" if c.category is None else c.category.value]["fp"] += 1
                by_sev[c.severity.value]["fp"] += 1
        # FN: defects not matched
        for k, d in enumerate(defects):
            if k not in used_g:
                fn += 1
                local_fn += 1
                by_cat[d.category.value]["fn"] += 1
                d_sev = d.severity.collapse_to_3level() if d.severity == Severity.CRITICAL else d.severity
                by_sev[d_sev.value]["fn"] += 1
        tp += local_tp
        by_pr[pr_id] = {
            "tp": local_tp,
            "fp": local_fp,
            "fn": local_fn,
            "n_agent_findings": len(comments),
            "n_gt_defects": len(defects),
        }
        if progress and (idx % 5 == 0 or idx == len(pr_ids)):
            print(f"  [{idx}/{len(pr_ids)}] tp={tp} fp={fp} fn={fn}", flush=True)

    n_def = sum(len(real_defects(g.findings)) for g in gt.values())
    n_ac = sum(len(c) for c in run.values())
    p = tp / (tp + fp) if (tp + fp) else 0.0
    r = tp / (tp + fn) if (tp + fn) else 0.0
    fpr = fp / (tp + fp) if (tp + fp) else 0.0
    sa = sev_strict / sev_pairs if sev_pairs else 0.0
    smae = sum(sev_distances) / len(sev_distances) if sev_distances else 0.0

    cat_metrics: dict[str, CategoryMetric] = {}
    for k, v in by_cat.items():
        cp = v["tp"] / (v["tp"] + v["fp"]) if (v["tp"] + v["fp"]) else 0
        cr = v["tp"] / (v["tp"] + v["fn"]) if (v["tp"] + v["fn"]) else 0
        cat_metrics[k] = CategoryMetric(precision=cp, recall=cr, **v)
    sev_metrics: dict[str, SeverityMetric] = {}
    for k, v in by_sev.items():
        sp_ = v["tp"] / (v["tp"] + v["fp"]) if (v["tp"] + v["fp"]) else 0
        sr_ = v["tp"] / (v["tp"] + v["fn"]) if (v["tp"] + v["fn"]) else 0
        sev_metrics[k] = SeverityMetric(precision=sp_, recall=sr_, **v)

    result = MetricResult(
        agent_id=agent_id, dataset_id=dataset_id,
        n_prs=len(gt), n_gt_defects=n_def, n_agent_comments=n_ac,
        tp=tp, fp=fp, fn=fn,
        precision=p, recall=r, fpr=fpr,
        severity_accuracy_strict=sa, severity_mae=smae,
        by_category=cat_metrics, by_severity=sev_metrics,
    )
    return result, by_pr


def _load_run(p: Path) -> dict[str, list[AgentComment]]:
    out = defaultdict(list)
    for line in p.read_text().splitlines():
        if not line.strip(): continue
        r = json.loads(line)
        for c in r.get("comments", []):
            out[r["pr_id"]].append(AgentComment.model_validate(c))
    return dict(out)


def _load_gt(p: Path) -> dict[str, GroundTruth]:
    out = {}
    for line in p.read_text().splitlines():
        if not line.strip(): continue
        g = GroundTruth.model_validate(json.loads(line))
        out[g.pr_id] = g
    return out


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--gt", type=Path,
                        default=Path("golden_dataset/main_jury_truth_v3.jsonl"))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--agent-id", required=True)
    parser.add_argument("--dataset-id", default="main_v3")
    parser.add_argument("--line-tolerance", type=int, default=DEFAULT_LINE_TOLERANCE)
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--cache", type=Path,
                        default=Path("/tmp/claude_judge_cache.json"))
    args = parser.parse_args(argv)

    run = _load_run(args.run)
    gt = _load_gt(args.gt)
    cache = _load_cache(args.cache)
    print(f"[llm-judge] {args.agent_id}: {len(run)} PRs in run, "
          f"{len(gt)} in GT, cache size={len(cache)}", flush=True)

    res, by_pr = _compute_metrics(run, gt, cache, args.line_tolerance, args.model,
                                  args.agent_id, args.dataset_id, progress=True)
    _save_cache(args.cache, cache)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    # Merge per-PR breakdown into the serialized metrics. We bypass schemas.py to
    # respect the "no schema changes" constraint of Task V.6.1 — `by_pr` is an
    # additive JSON-only field consumed by harness/bootstrap_ci.py (V.6.4).
    out_dict = res.model_dump()
    out_dict["by_pr"] = by_pr
    args.out.write_text(json.dumps(out_dict, ensure_ascii=False, indent=2))
    print(f"\n[llm-judge] {args.agent_id}: P={res.precision:.3f} "
          f"R={res.recall:.3f} FPR={res.fpr:.3f} "
          f"TP={res.tp} FP={res.fp} FN={res.fn} -> {args.out}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
