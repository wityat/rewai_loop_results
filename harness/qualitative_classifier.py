"""Heuristic qualitative classifier for review findings.

Each finding gets classified along 7 dimensions:
  1. category — security / bug / performance / architecture / style / config / docs
  2. specificity — file_line_ref / file_ref / general
  3. cites_code — bool (contains backtick-quoted symbol references)
  4. has_cwe — bool (mentions CWE-\d+)
  5. severity_tag — major / minor / info / none
  6. has_concrete_fix — bool («Исправление:» / «Замени» / «Используй» с code)
  7. char_length — int (overall length)

Output is a dict per finding suitable for aggregation across configs.
"""
from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

# Category keywords (Russian + English) — priority order matters
_CATEGORY_PATTERNS: list[tuple[str, list[str]]] = [
    ("security", [
        r"\bCWE-\d+", r"🔐", r"SQL injection", r"XSS", r"signature bypass", r"hardcoded.*(?:secret|token|password|api[\s_-]?key)",
        r"подпис[ьи]", r"токен", r"секрет", r"deserialization", r"pickle", r"auth.*bypass",
    ]),
    ("bug", [
        r"\bbug\b", r"AttributeError", r"TypeError", r"IndexError", r"KeyError", r"none.*вызов",
        r"❌\s*Инвариант", r"нарушение контракта", r"contract", r"некорректн", r"вылет",
    ]),
    ("performance", [
        r"⚡", r"performance", r"latency", r"throughput", r"эффективн", r"оптимиз", r"медлен",
        r"deadlock", r"утечк", r"resources?", r"💾",
    ]),
    ("architecture", [
        r"architecture", r"архитектур", r"design pattern", r"DRY\b", r"SOLID",
        r"separation of concern", r"разделени[ея] ответственност",
    ]),
    ("style", [
        r"стилистик", r"naming", r"имен[оа]ван", r"опечатк", r"typo", r"comment.*outdated",
        r"устаревш.*комментар",
    ]),
    ("config", [
        r"⚙️", r"\.toml\b", r"\.yaml\b", r"\.yml\b", r"requirements", r"конфигурац", r"переменн.*окружен",
        r"env var", r"environment", r"semver", r"dependency",
    ]),
    ("observability", [
        r"📝", r"наблюдаемост", r"logging", r"логир", r"metric", r"trace", r"monitoring",
    ]),
    ("testing", [
        r"test", r"тест", r"coverage", r"покрыт", r"assert",
    ]),
    ("docs", [
        r"docstring", r"документац", r"changelog", r"comment.*should", r"missing comment",
    ]),
]

_CWE_PATTERN = re.compile(r"\bCWE-\d+\b")
_LINE_PATTERN = re.compile(r"(?:строк[аи]|line)\s*[#№]?\s*\d+", re.IGNORECASE)
_CODE_REF_PATTERN = re.compile(r"`[A-Za-z_][A-Za-z0-9_\.()]+`")
_SEVERITY_PATTERN = re.compile(r"(MAJOR|MINOR|INFO|серьёзность|severity).*?(MAJOR|MINOR|INFO)", re.IGNORECASE | re.DOTALL)
_CONCRETE_FIX_PATTERN = re.compile(
    r"(?:Исправлени[ея]:|Замен[иите]|Использу[йите]|Добав[ьт]ит?е|Удали[те]|Перенеси[те]).{0,500}?`[^`]+`",
    re.DOTALL,
)


def classify_finding(text: str) -> dict:
    text = text or ""
    out = {
        "category": "other",
        "specificity": "general",
        "cites_code": False,
        "has_cwe": False,
        "severity_tag": "none",
        "has_concrete_fix": False,
        "char_length": len(text),
    }

    # Category — first matching wins
    for cat, patterns in _CATEGORY_PATTERNS:
        if any(re.search(p, text, re.IGNORECASE) for p in patterns):
            out["category"] = cat
            break

    # Specificity
    if _LINE_PATTERN.search(text):
        out["specificity"] = "file_line_ref"
    elif _CODE_REF_PATTERN.search(text):
        out["specificity"] = "file_ref"

    out["cites_code"] = bool(_CODE_REF_PATTERN.search(text))
    out["has_cwe"] = bool(_CWE_PATTERN.search(text))

    m = re.search(r"\b(MAJOR|MINOR|INFO)\b", text, re.IGNORECASE)
    if m:
        out["severity_tag"] = m.group(1).lower()

    out["has_concrete_fix"] = bool(_CONCRETE_FIX_PATTERN.search(text))

    return out


def classify_run_jsonl(run_path: str, pr_filter: set[str] | None = None,
                      drop_wait_notifications: bool = True) -> list[dict]:
    """Extract real findings from a run jsonl + classify each one.

    Returns list of finding-dict with all classifier fields + pr_id + file.
    """
    out: list[dict] = []
    with open(run_path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            rec = json.loads(line)
            pid = rec["pr_id"]
            if pr_filter is not None and pid not in pr_filter:
                continue
            for c in rec.get("comments", []) or []:
                file_ = c.get("file") or ""
                if drop_wait_notifications and file_ == "(general)":
                    continue
                if not file_:
                    continue
                text = c.get("text") or c.get("body") or ""
                # Skip pure wait notifications even if attached to file
                if "Ревью будет готово через" in text and len(text) < 100:
                    continue
                # Skip error notifications
                if "Произошла ошибка при обработке" in text:
                    continue
                classification = classify_finding(text)
                classification["pr_id"] = pid
                classification["file"] = file_
                classification["text_preview"] = text[:120]
                out.append(classification)
    return out


def aggregate_qualitative(findings: list[dict]) -> dict:
    n = len(findings)
    if n == 0:
        return {"n": 0}
    cat_counts = Counter(f["category"] for f in findings)
    spec_counts = Counter(f["specificity"] for f in findings)
    sev_counts = Counter(f["severity_tag"] for f in findings)
    return {
        "n": n,
        "category_pct": {k: 100 * v / n for k, v in cat_counts.items()},
        "specificity_pct": {k: 100 * v / n for k, v in spec_counts.items()},
        "severity_pct": {k: 100 * v / n for k, v in sev_counts.items()},
        "pct_cites_code": 100 * sum(1 for f in findings if f["cites_code"]) / n,
        "pct_has_cwe": 100 * sum(1 for f in findings if f["has_cwe"]) / n,
        "pct_has_concrete_fix": 100 * sum(1 for f in findings if f["has_concrete_fix"]) / n,
        "mean_char_length": sum(f["char_length"] for f in findings) / n,
    }


def main(argv: list[str] | None = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--run", required=True, help="Path to run jsonl")
    ap.add_argument("--pr-filter", help="Optional Candidate-schema jsonl to restrict PR set")
    ap.add_argument("--out-findings", help="Write per-finding classifications jsonl")
    ap.add_argument("--out-summary", help="Write summary json")
    args = ap.parse_args(argv)

    pr_set: set[str] | None = None
    if args.pr_filter:
        pr_set = set()
        for line in open(args.pr_filter, encoding="utf-8"):
            line = line.strip()
            if not line:
                continue
            rec = json.loads(line)
            pid = (rec.get("metadata") or {}).get("pr_id") or rec.get("pr_id")
            if pid:
                pr_set.add(pid)
        print(f"[qual] pr_filter: {len(pr_set)} PRs")

    findings = classify_run_jsonl(args.run, pr_filter=pr_set)
    print(f"[qual] classified {len(findings)} findings from {args.run}")

    if args.out_findings:
        Path(args.out_findings).parent.mkdir(parents=True, exist_ok=True)
        with open(args.out_findings, "w", encoding="utf-8") as fout:
            for f in findings:
                fout.write(json.dumps(f, ensure_ascii=False) + "\n")
        print(f"[qual] findings → {args.out_findings}")

    summary = aggregate_qualitative(findings)
    print(f"[qual] summary:")
    print(json.dumps(summary, ensure_ascii=False, indent=2))

    if args.out_summary:
        Path(args.out_summary).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out_summary).write_text(json.dumps(summary, ensure_ascii=False, indent=2),
                                          encoding="utf-8")
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main())
