"""Tier 3 final report helpers."""

from __future__ import annotations

import json
from pathlib import Path


def filter_real_findings(record: dict) -> dict:
    """Return a copy of record with only non-latency-placeholder comments."""
    out = dict(record)
    comments = record.get("comments", []) or []
    real = [c for c in comments if c.get("file") and c.get("file") != "(general)"]
    out["comments"] = real
    out["n_findings"] = len(real)
    return out


def filter_jsonl_to_real_only(input_path: str | Path, output_path: str | Path) -> tuple[int, int]:
    """Write filtered version of jsonl. Returns (kept_total, dropped_total)."""
    input_path = Path(input_path)
    output_path = Path(output_path)
    kept_total = 0
    dropped_total = 0
    with input_path.open() as fi, output_path.open("w") as fo:
        for line in fi:
            line = line.strip()
            if not line:
                continue
            record = json.loads(line)
            orig = len(record.get("comments", []))
            filtered = filter_real_findings(record)
            kept = len(filtered["comments"])
            kept_total += kept
            dropped_total += orig - kept
            fo.write(json.dumps(filtered, ensure_ascii=False) + "\n")
    return kept_total, dropped_total
