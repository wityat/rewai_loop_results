"""Tier 3 monitor — spawn Claude subagent and parse its outputs."""

from __future__ import annotations

import os
import re
import subprocess
from collections import Counter
from pathlib import Path


def render_brief(template_path, *, log_path: str, jsonl_path: str,
                progress_dir: str, expected_pr_count: int, backbone: str,
                image_tag: str, driver_pgid: int) -> str:
    """Substitute placeholders in the monitor brief template."""
    template = Path(template_path).read_text()
    return template.format(
        log_path=log_path,
        jsonl_path=jsonl_path,
        progress_dir=progress_dir,
        expected_pr_count=expected_pr_count,
        backbone=backbone,
        image_tag=image_tag,
        driver_pgid=driver_pgid,
    )


def spawn_monitor_subagent(
    *,
    template_path,
    log_path: str,
    jsonl_path: str,
    progress_dir: str,
    expected_pr_count: int,
    backbone: str,
    image_tag: str,
    driver_pgid: int,
    claude_bin: str = "claude",
    claude_args=("-p", "--output-format", "stream-json"),
):
    """Spawn the Claude monitor subagent as a background process.

    Returns the Popen handle; caller is responsible for waiting/killing.
    """
    Path(progress_dir).mkdir(parents=True, exist_ok=True)
    brief = render_brief(
        template_path=template_path,
        log_path=log_path,
        jsonl_path=jsonl_path,
        progress_dir=progress_dir,
        expected_pr_count=expected_pr_count,
        backbone=backbone,
        image_tag=image_tag,
        driver_pgid=driver_pgid,
    )
    out_log = Path(progress_dir) / "monitor_stdout.log"
    err_log = Path(progress_dir) / "monitor_stderr.log"
    cmd = [claude_bin, *claude_args]
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=open(out_log, "w"),
        stderr=open(err_log, "w"),
        env={**os.environ},
        text=True,
    )
    if proc.stdin is not None:
        proc.stdin.write(brief)
        proc.stdin.close()
    return proc


CLASSIFIERS = [
    ("webhook_received", re.compile(r"Получен webhook c ключом")),
    ("missing_object", re.compile(r"Missing unknown|MissingObjectException")),
    ("http_429", re.compile(r"HTTP 429|TooManyRequests")),
    ("http_400", re.compile(r"HTTP 400|BadRequest")),
    ("schema_parse_err", re.compile(r"Unexpected character|Attempts left")),
    ("silent_swallow", re.compile(r"DEBUG.*Ошибка")),
    ("webhook_error", re.compile(r"Ошибка обработки webhook")),
    ("inline_dispatch", re.compile(r"Inline dispatch: posted=")),
    ("completion_marker", re.compile(r"_prComplete")),
]


def classify_log_lines(lines) -> Counter:
    """Count occurrences of each known pattern across log lines."""
    counts = Counter({key: 0 for key, _ in CLASSIFIERS})
    for line in lines:
        for key, pattern in CLASSIFIERS:
            if pattern.search(line):
                counts[key] += 1
    return counts


def detect_critical_patterns(*, pr_records, classifier_counts: Counter):
    """Return list of human-readable alert strings; empty list when nothing critical."""
    alerts = []

    streak = 0
    for r in pr_records:
        inline = [c for c in r.get("comments", []) if c.get("file") != "(general)"]
        if not inline:
            streak += 1
            if streak >= 3:
                alerts.append(
                    f"3+ consecutive PRs with 0 inline findings (latest streak ending {r.get('pr_id')})"
                )
                break
        else:
            streak = 0

    if classifier_counts.get("schema_parse_err", 0) > 5:
        alerts.append(
            f"schema-parse error rate elevated: {classifier_counts['schema_parse_err']} events in window"
        )

    if classifier_counts.get("http_429", 0) > 10:
        alerts.append(
            f"rate-limit storm: {classifier_counts['http_429']} HTTP 429 events"
        )

    return alerts
