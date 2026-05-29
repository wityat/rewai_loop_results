"""Unit tests for tier3_report helpers."""
import json
import tempfile

import pytest

from harness import tier3_report as R


def test_filter_real_findings_strips_general_file_entries():
    record = {
        "pr_id": "x!1",
        "comments": [
            {"file": "src/a.py", "line_start": 5, "severity": "MAJOR", "text": "long enough text describing a problem here in detail OK?"},
            {"file": "(general)", "line_start": 0, "severity": "MINOR", "text": "🕒 Ревью будет готово"},
            {"file": "src/b.py", "line_start": 10, "severity": "INFO", "text": "another finding text long enough to pass any sane test threshold."},
        ],
    }
    filtered = R.filter_real_findings(record)
    assert len(filtered["comments"]) == 2
    assert all(c["file"] != "(general)" for c in filtered["comments"])
    assert filtered["n_findings"] == 2


def test_filter_real_findings_handles_empty_list():
    record = {"pr_id": "x!2", "comments": []}
    filtered = R.filter_real_findings(record)
    assert filtered["comments"] == []
    assert filtered["n_findings"] == 0


def test_filter_jsonl_to_real_only_e2e(tmp_path):
    src = tmp_path / "src.jsonl"
    dst = tmp_path / "dst.jsonl"
    records = [
        {"pr_id": "x!1", "comments": [
            {"file": "a.py", "line_start": 1, "severity": "MAJOR",
             "text": "long enough text describing a problem here in detail OK?"},
            {"file": "(general)", "line_start": 0, "severity": "MINOR", "text": "🕒"},
        ]},
        {"pr_id": "x!2", "comments": [
            {"file": "(general)", "line_start": 0, "severity": "MINOR", "text": "🕒"},
        ]},
    ]
    with src.open("w") as f:
        for r in records:
            f.write(json.dumps(r) + "\n")
    kept, dropped = R.filter_jsonl_to_real_only(src, dst)
    assert kept == 1
    assert dropped == 2
    out_lines = dst.read_text().strip().split("\n")
    assert len(out_lines) == 2
