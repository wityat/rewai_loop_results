"""Unit tests for tier3_monitor."""
from collections import Counter
from pathlib import Path
import textwrap
from unittest.mock import patch, MagicMock

import pytest

from harness import tier3_monitor as M


def test_render_brief_substitutes_placeholders(tmp_path):
    template_path = tmp_path / "brief.txt"
    template_path.write_text(textwrap.dedent("""\
        log_path={log_path}
        jsonl_path={jsonl_path}
        progress_dir={progress_dir}
        expected_pr_count={expected_pr_count}
        backbone={backbone}
        image_tag={image_tag}
        driver_pgid={driver_pgid}
    """))
    rendered = M.render_brief(
        template_path=template_path,
        log_path="/tmp/logs.log",
        jsonl_path="/tmp/run.jsonl",
        progress_dir="/tmp/progress",
        expected_pr_count=52,
        backbone="qwen",
        image_tag="rewai:tag-X",
        driver_pgid=12345,
    )
    assert "log_path=/tmp/logs.log" in rendered
    assert "expected_pr_count=52" in rendered
    assert "driver_pgid=12345" in rendered


def test_spawn_monitor_subagent_starts_claude_cli(tmp_path):
    template_path = tmp_path / "brief.txt"
    template_path.write_text("hello {log_path}")
    progress_dir = tmp_path / "progress"
    fake_popen = MagicMock()
    fake_popen.pid = 99999
    fake_popen.stdin = MagicMock()
    with patch("subprocess.Popen", return_value=fake_popen) as mock_popen:
        proc = M.spawn_monitor_subagent(
            template_path=template_path,
            log_path="/tmp/logs.log",
            jsonl_path="/tmp/run.jsonl",
            progress_dir=str(progress_dir),
            expected_pr_count=52,
            backbone="qwen",
            image_tag="rewai:tag",
            driver_pgid=123,
        )
    assert progress_dir.exists()
    mock_popen.assert_called_once()
    call_args = mock_popen.call_args
    cmd = call_args.args[0] if call_args.args else call_args.kwargs.get("args")
    assert cmd[0] == "claude"
    assert proc is fake_popen


def test_classify_log_lines_counts_categories():
    fixture = Path(__file__).parent / "fixtures" / "tier3_pod_logs_sample.txt"
    lines = fixture.read_text().splitlines()
    counts = M.classify_log_lines(lines)
    assert counts["webhook_received"] == 2
    assert counts["missing_object"] == 1
    assert counts["http_429"] == 2
    assert counts["http_400"] == 1
    assert counts["schema_parse_err"] >= 1
    assert counts["inline_dispatch"] == 1
    assert counts["completion_marker"] == 1
    assert counts["webhook_error"] == 1


def test_classify_log_lines_handles_empty():
    counts = M.classify_log_lines([])
    assert counts["webhook_received"] == 0


def test_detect_critical_patterns_flags_consecutive_zero_finding_prs():
    pr_records = [
        {"pr_id": "x!1", "comments": [{"file": "(general)", "text": "🕒"}]},
        {"pr_id": "x!2", "comments": [{"file": "(general)", "text": "🕒"}]},
        {"pr_id": "x!3", "comments": [{"file": "(general)", "text": "🕒"}]},
    ]
    alerts = M.detect_critical_patterns(pr_records=pr_records, classifier_counts=Counter())
    assert any("consecutive" in a.lower() and "0 inline" in a.lower() for a in alerts)


def test_detect_critical_patterns_flags_schema_burst():
    counts = Counter({"schema_parse_err": 10})
    alerts = M.detect_critical_patterns(pr_records=[], classifier_counts=counts)
    assert any("schema" in a.lower() for a in alerts)


def test_detect_critical_patterns_returns_empty_when_clean():
    counts = Counter()
    pr_records = [{"pr_id": "x!1", "comments": [{"file": "src/x.py", "text": "ok"}]}]
    alerts = M.detect_critical_patterns(pr_records=pr_records, classifier_counts=counts)
    assert alerts == []
