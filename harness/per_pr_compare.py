"""W18-3b: Per-PR comparison of three runs (juror / full / v1).

Looks for patterns: does full pipeline beat juror on large PRs but lose on
small? Does v1 reflection win uniformly or only on noisy (high-FP) PRs?
Output is a table with one row per PR and a markdown summary with
correlations against PR size, change_type, and num_human_comments.
"""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path
from typing import Optional

from harness.metrics import evaluate_pr
from harness.schemas import AgentComment, Candidate, GroundTruth


def _load_run(path: Path) -> dict[str, list[AgentComment]]:
    out: dict[str, list[AgentComment]] = defaultdict(list)
    for line in path.read_text().splitlines():
        if not line.strip():
            continue
        rec = json.loads(line)
        for c in rec.get("comments", []):
            out[rec["pr_id"]].append(AgentComment.model_validate(c))
    return dict(out)


def _per_pr(run: dict[str, list[AgentComment]],
            gt: dict[str, GroundTruth]) -> dict[str, tuple[int, int, int]]:
    out: dict[str, tuple[int, int, int]] = {}
    for pr_id, gt_pr in gt.items():
        comments = run.get(pr_id, [])
        res = evaluate_pr(comments, gt_pr, line_tolerance=3,
                          sim_threshold=0.75, collapse_critical=True)
        out[pr_id] = (res.tp, res.fp, res.fn)
    return out


_SIZE_RANK = {"XS": 1, "S": 2, "M": 3, "L": 4, "XL": 5}


def main(argv: Optional[list[str]] = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--juror", type=Path, default=Path("runs/rewai_baseline_juror.jsonl"))
    p.add_argument("--full", type=Path, default=Path("runs/rewai_baseline_full.jsonl"))
    p.add_argument("--v1", type=Path, default=Path("runs/agent_v1_juror.jsonl"))
    p.add_argument("--gt", type=Path, default=Path("golden_dataset/main_jury_truth_v3.jsonl"))
    p.add_argument("--selection", type=Path, default=Path("golden_dataset/selection.jsonl"))
    p.add_argument("--out", type=Path, default=Path("reports/per_pr_compare.md"))
    args = p.parse_args(argv)

    cands: dict[str, Candidate] = {}
    for line in args.selection.read_text().splitlines():
        if not line.strip():
            continue
        c = Candidate.model_validate_json(line)
        cands[c.metadata.pr_id] = c

    gt: dict[str, GroundTruth] = {}
    for line in args.gt.read_text().splitlines():
        if not line.strip():
            continue
        g = GroundTruth.model_validate(json.loads(line))
        gt[g.pr_id] = g

    runs = {
        "juror": _load_run(args.juror),
        "full": _load_run(args.full),
        "v1": _load_run(args.v1),
    }
    counts = {name: _per_pr(r, gt) for name, r in runs.items()}

    # Build per-PR rows
    rows = []
    for pr_id in sorted(gt.keys()):
        c = cands.get(pr_id)
        size = c.tags.size.value if c else "?"
        ct = c.tags.change_type.value if c else "?"
        n_loc = c.total_changed_lines if c else 0
        n_def = sum(1 for f in gt[pr_id].findings if f.is_defect)
        rows.append({
            "pr_id": pr_id,
            "size": size,
            "size_rank": _SIZE_RANK.get(size, 0),
            "ct": ct,
            "loc": n_loc,
            "n_def": n_def,
            "juror": counts["juror"][pr_id],
            "full": counts["full"][pr_id],
            "v1": counts["v1"][pr_id],
        })

    # Aggregations by size bucket
    by_size: dict[str, dict[str, list[int]]] = defaultdict(lambda: defaultdict(list))
    for r in rows:
        for name in ("juror", "full", "v1"):
            tp, fp, fn = r[name]
            by_size[r["size"]][f"{name}_tp"].append(tp)
            by_size[r["size"]][f"{name}_fp"].append(fp)
            by_size[r["size"]][f"{name}_fn"].append(fn)

    by_ct: dict[str, dict[str, list[int]]] = defaultdict(lambda: defaultdict(list))
    for r in rows:
        for name in ("juror", "full", "v1"):
            tp, fp, fn = r[name]
            by_ct[r["ct"]][f"{name}_tp"].append(tp)
            by_ct[r["ct"]][f"{name}_fp"].append(fp)
            by_ct[r["ct"]][f"{name}_fn"].append(fn)

    # Build markdown
    lines: list[str] = []
    lines.append("# Per-PR comparison (W18-3b)\n")
    lines.append("Цель: понять, где **полный rewAI > juror** (тогда full pipeline даёт пользу хотя бы локально), а где **< juror** (там tools/RAG/sub-processors мешают).\n")
    lines.append("Колонки `juror|full|v1` показывают `TP/FP/FN` для каждой PR.\n")

    lines.append("## Все 29 PR (сортировка по размеру → числу GT-дефектов)\n")
    lines.append("| PR | size | LOC | type | GT def | juror TP/FP/FN | full TP/FP/FN | v1 TP/FP/FN | full−juror TP | v1−juror TP |")
    lines.append("|---|---|---:|---|---:|---|---|---|---:|---:|")
    rows_sorted = sorted(rows, key=lambda r: (-r["size_rank"], -r["n_def"]))
    for r in rows_sorted:
        jt, jf, jn = r["juror"]
        ft, ff, fn_ = r["full"]
        vt, vf, vn = r["v1"]
        d_full_tp = ft - jt
        d_v1_tp = vt - jt
        lines.append(
            f"| {r['pr_id'][-50:]} | {r['size']} | {r['loc']} | {r['ct']} | "
            f"{r['n_def']} | {jt}/{jf}/{jn} | {ft}/{ff}/{fn_} | {vt}/{vf}/{vn} | "
            f"{d_full_tp:+d} | {d_v1_tp:+d} |"
        )
    lines.append("")

    # By size
    lines.append("## Агрегат по размеру PR\n")
    lines.append("| Size | n PR | Σ GT | juror TP/FP | full TP/FP | v1 TP/FP | full−juror TP | v1−juror TP |")
    lines.append("|---|---:|---:|---|---|---|---:|---:|")
    for sz in ["XS", "S", "M", "L", "XL"]:
        if sz not in by_size:
            continue
        d = by_size[sz]
        n_pr = len(d["juror_tp"])
        gt_def = sum(d["juror_tp"]) + sum(d["juror_fn"])
        jtp, jfp = sum(d["juror_tp"]), sum(d["juror_fp"])
        ftp, ffp = sum(d["full_tp"]), sum(d["full_fp"])
        vtp, vfp = sum(d["v1_tp"]), sum(d["v1_fp"])
        lines.append(
            f"| {sz} | {n_pr} | {gt_def} | {jtp}/{jfp} | {ftp}/{ffp} | {vtp}/{vfp} | "
            f"{ftp-jtp:+d} | {vtp-jtp:+d} |"
        )
    lines.append("")

    # By change_type
    lines.append("## Агрегат по типу изменений\n")
    lines.append("| Change type | n PR | Σ GT | juror TP/FP | full TP/FP | v1 TP/FP | full−juror TP |")
    lines.append("|---|---:|---:|---|---|---|---:|")
    for ct in sorted(by_ct.keys()):
        d = by_ct[ct]
        n_pr = len(d["juror_tp"])
        gt_def = sum(d["juror_tp"]) + sum(d["juror_fn"])
        jtp, jfp = sum(d["juror_tp"]), sum(d["juror_fp"])
        ftp, ffp = sum(d["full_tp"]), sum(d["full_fp"])
        vtp, vfp = sum(d["v1_tp"]), sum(d["v1_fp"])
        lines.append(
            f"| {ct} | {n_pr} | {gt_def} | {jtp}/{jfp} | {ftp}/{ffp} | {vtp}/{vfp} | "
            f"{ftp-jtp:+d} |"
        )
    lines.append("")

    # Win counts
    full_better = sum(1 for r in rows if (r["full"][0] - r["juror"][0]) > 0)
    full_worse = sum(1 for r in rows if (r["full"][0] - r["juror"][0]) < 0)
    full_same = sum(1 for r in rows if (r["full"][0] - r["juror"][0]) == 0)
    v1_better = sum(1 for r in rows if (r["v1"][0] - r["juror"][0]) > 0)
    v1_worse = sum(1 for r in rows if (r["v1"][0] - r["juror"][0]) < 0)
    v1_same = sum(1 for r in rows if (r["v1"][0] - r["juror"][0]) == 0)
    lines.append("## Per-PR win/loss/tie счёт по TP\n")
    lines.append(f"- **full vs juror**: better={full_better}, worse={full_worse}, tie={full_same} (из {len(rows)})")
    lines.append(f"- **v1 vs juror**: better={v1_better}, worse={v1_worse}, tie={v1_same} (из {len(rows)})\n")

    # Гипотеза «full лучше на больших»
    lines.append("## Проверка гипотезы: full сильнее на больших PR?\n")
    big = [r for r in rows if r["size"] in ("L", "XL")]
    small = [r for r in rows if r["size"] in ("XS", "S")]
    if big:
        big_full_tp = sum(r["full"][0] for r in big)
        big_juror_tp = sum(r["juror"][0] for r in big)
        big_gt = sum(r["n_def"] for r in big)
        lines.append(f"- L+XL PRs (n={len(big)}, Σ GT def = {big_gt}): juror TP={big_juror_tp}, full TP={big_full_tp} → ΔTP={big_full_tp-big_juror_tp:+d}")
    if small:
        small_full_tp = sum(r["full"][0] for r in small)
        small_juror_tp = sum(r["juror"][0] for r in small)
        small_gt = sum(r["n_def"] for r in small)
        lines.append(f"- XS+S PRs (n={len(small)}, Σ GT def = {small_gt}): juror TP={small_juror_tp}, full TP={small_full_tp} → ΔTP={small_full_tp-small_juror_tp:+d}")
    lines.append("")

    # Outliers
    lines.append("## Выбросы (largest disagreements)\n")
    lines.append("PR где |Δ TP between juror and full| ≥ 3:\n")
    outliers = sorted(rows, key=lambda r: -abs(r["full"][0] - r["juror"][0]))
    for r in outliers[:8]:
        jt, jf, jn = r["juror"]
        ft, ff, fn_ = r["full"]
        d = ft - jt
        if abs(d) < 3:
            break
        marker = "📈 full сильнее" if d > 0 else "📉 full слабее"
        lines.append(f"- {marker}: `{r['pr_id']}` ({r['size']}, GT def={r['n_def']}) — juror TP={jt}, full TP={ft}, Δ={d:+d}")
    lines.append("")

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text("\n".join(lines))
    print(f"[per-pr] wrote {args.out}", flush=True)
    print()
    # Print key summary
    print(f"=== Win/loss summary ===")
    print(f"full vs juror: better={full_better}, worse={full_worse}, tie={full_same}")
    print(f"v1   vs juror: better={v1_better}, worse={v1_worse}, tie={v1_same}")
    if big:
        print(f"L+XL (n={len(big)}): juror TP={big_juror_tp}, full TP={big_full_tp}, Δ={big_full_tp-big_juror_tp:+d}")
    if small:
        print(f"XS+S (n={len(small)}): juror TP={small_juror_tp}, full TP={small_full_tp}, Δ={small_full_tp-small_juror_tp:+d}")
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main())
