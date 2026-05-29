"""Unit tests for tier3_preflight gates."""
import json
import os
import tempfile
from unittest.mock import patch, MagicMock

import pytest

from harness import tier3_preflight as P


def test_check_pod_running_returns_true_when_one_running_pod():
    fake_pods = {
        "items": [
            {
                "metadata": {"name": "rewai-dryrun-abc"},
                "status": {"phase": "Running"},
                "spec": {"containers": [{"image": "registry.example/rewai:tag-X"}]},
            }
        ]
    }
    with patch("harness.tier3_preflight._kubectl_get_pods_json", return_value=fake_pods):
        ok, diag = P.check_pod_running()
    assert ok is True
    assert "rewai-dryrun-abc" in diag


def test_check_pod_running_fails_when_no_running_pod():
    fake_pods = {
        "items": [
            {"metadata": {"name": "rewai-dryrun-old"}, "status": {"phase": "Terminating"}}
        ]
    }
    with patch("harness.tier3_preflight._kubectl_get_pods_json", return_value=fake_pods):
        ok, diag = P.check_pod_running()
    assert ok is False
    assert "no running rewai-dryrun pod" in diag.lower()


def test_check_image_matches_passes_on_exact_match():
    fake_pods = {
        "items": [{
            "metadata": {"name": "rewai-dryrun-x"},
            "status": {"phase": "Running"},
            "spec": {"containers": [{"image": "registry/rewai:3.7.12-foo"}]},
        }]
    }
    with patch("harness.tier3_preflight._kubectl_get_pods_json", return_value=fake_pods):
        ok, diag = P.check_image_matches("registry/rewai:3.7.12-foo")
    assert ok is True


def test_check_image_matches_fails_on_mismatch():
    fake_pods = {
        "items": [{
            "metadata": {"name": "rewai-dryrun-x"},
            "status": {"phase": "Running"},
            "spec": {"containers": [{"image": "registry/rewai:3.7.10-old"}]},
        }]
    }
    with patch("harness.tier3_preflight._kubectl_get_pods_json", return_value=fake_pods):
        ok, diag = P.check_image_matches("registry/rewai:3.7.12-foo")
    assert ok is False
    assert "3.7.10-old" in diag
    assert "3.7.12-foo" in diag


def test_check_env_vars_passes_when_all_present():
    fake_pods = {
        "items": [{
            "metadata": {"name": "rewai-dryrun-x"},
            "status": {"phase": "Running"},
            "spec": {"containers": [{
                "env": [
                    {"name": "CHAT_CLIENT", "value": "GigaCodeVLLM"},
                    {"name": "INFERENCE_BASE_URL", "value": "https://internal-inference.example.com"},
                    {"name": "INFERENCE_MODEL", "value": "qwen-internal-model"},
                    {"name": "INFERENCE_API_KEY", "valueFrom": {"secretKeyRef": {"name": "x", "key": "y"}}},
                ]
            }]},
        }]
    }
    with patch("harness.tier3_preflight._kubectl_get_pods_json", return_value=fake_pods):
        ok, diag = P.check_env_vars(["CHAT_CLIENT", "INFERENCE_BASE_URL", "INFERENCE_MODEL", "INFERENCE_API_KEY"])
    assert ok is True


def test_check_env_vars_fails_when_missing():
    fake_pods = {
        "items": [{
            "metadata": {"name": "rewai-dryrun-x"},
            "status": {"phase": "Running"},
            "spec": {"containers": [{"env": [{"name": "CHAT_CLIENT", "value": "GigaChat"}]}]},
        }]
    }
    with patch("harness.tier3_preflight._kubectl_get_pods_json", return_value=fake_pods):
        ok, diag = P.check_env_vars(["CHAT_CLIENT", "INFERENCE_BASE_URL"])
    assert ok is False
    assert "INFERENCE_BASE_URL" in diag


def test_check_pod_has_git_passes_when_present():
    fake_proc = MagicMock()
    fake_proc.returncode = 0
    fake_proc.stdout = "/usr/bin/git\n"
    fake_proc.stderr = ""
    with patch("harness.tier3_preflight._kubectl_exec", return_value=fake_proc), \
         patch("harness.tier3_preflight.check_pod_running", return_value=(True, "rewai-dryrun-x")):
        ok, diag = P.check_pod_has_git()
    assert ok is True
    assert "/usr/bin/git" in diag


def test_check_pod_has_git_fails_when_missing():
    fake_proc = MagicMock()
    fake_proc.returncode = 1
    fake_proc.stdout = ""
    fake_proc.stderr = "command not found"
    with patch("harness.tier3_preflight._kubectl_exec", return_value=fake_proc), \
         patch("harness.tier3_preflight.check_pod_running", return_value=(True, "rewai-dryrun-x")):
        ok, diag = P.check_pod_has_git()
    assert ok is False
    assert "command not found" in diag or "no git" in diag.lower()


def test_check_jar_classes_passes_when_all_present():
    fake_proc = MagicMock()
    fake_proc.returncode = 0
    fake_proc.stdout = (
        "BOOT-INF/classes/ru/.../BotInlineDeduplicator.class\n"
        "BOOT-INF/lib/ai-pr-reviewer-vcs-3.6.1.jar\n"
    )
    with patch("harness.tier3_preflight._kubectl_exec", return_value=fake_proc), \
         patch("harness.tier3_preflight.check_pod_running", return_value=(True, "pod-x")):
        ok, diag = P.check_jar_classes(["BotInlineDeduplicator"])
    assert ok is True


def test_check_jar_classes_fails_when_missing():
    fake_proc = MagicMock()
    fake_proc.returncode = 0
    fake_proc.stdout = "BOOT-INF/classes/ru/.../OtherClass.class\n"
    with patch("harness.tier3_preflight._kubectl_exec", return_value=fake_proc), \
         patch("harness.tier3_preflight.check_pod_running", return_value=(True, "pod-x")):
        ok, diag = P.check_jar_classes(["BotInlineDeduplicator"])
    assert ok is False
    assert "BotInlineDeduplicator" in diag


def test_smoke_one_pr_passes_when_driver_succeeds():
    with tempfile.NamedTemporaryFile(suffix=".jsonl", mode="w", delete=False) as f:
        f.write('{"pr_id":"pr-020","comments":[{"file":"a","line_start":1,"text":"x"}],"raw_records":"x"}\n')
        tmp_path = f.name

    fake_run = MagicMock()
    fake_run.returncode = 0
    fake_run.stdout = "[rewai-full] 1/1 OK\n"
    fake_run.stderr = ""

    with patch("harness.tier3_preflight._run_dryrun_driver", return_value=(fake_run, tmp_path)):
        ok, diag = P.smoke_one_pr(
            dataset="dataset.jsonl",
            pr_id="pr-020",
            timeout_s=120,
        )
    try:
        os.unlink(tmp_path)
    except FileNotFoundError:
        pass  # production cleanup may have already removed it
    assert ok is True


def test_smoke_one_pr_fails_when_driver_nonzero():
    with tempfile.NamedTemporaryFile(suffix=".jsonl", mode="w", delete=False) as f:
        tmp_path = f.name
    fake_run = MagicMock()
    fake_run.returncode = 1
    fake_run.stdout = ""
    fake_run.stderr = "port-forward failed"

    with patch("harness.tier3_preflight._run_dryrun_driver", return_value=(fake_run, tmp_path)):
        ok, diag = P.smoke_one_pr(
            dataset="dataset.jsonl",
            pr_id="pr-020",
            timeout_s=120,
        )
    try:
        os.unlink(tmp_path)
    except FileNotFoundError:
        pass  # production cleanup may have already removed it
    assert ok is False
    assert "port-forward" in diag


def test_smoke_one_pr_fails_when_jsonl_empty():
    with tempfile.NamedTemporaryFile(suffix=".jsonl", mode="w", delete=False) as f:
        tmp_path = f.name  # empty
    fake_run = MagicMock()
    fake_run.returncode = 0
    fake_run.stdout = "done"
    fake_run.stderr = ""

    with patch("harness.tier3_preflight._run_dryrun_driver", return_value=(fake_run, tmp_path)):
        ok, diag = P.smoke_one_pr(
            dataset="dataset.jsonl",
            pr_id="pr-020",
            timeout_s=120,
        )
    try:
        os.unlink(tmp_path)
    except FileNotFoundError:
        pass  # production cleanup may have already removed it
    assert ok is False
    assert "empty" in diag.lower() or "no jsonl line" in diag.lower()


def test_validate_finding_quality_passes_on_well_formed():
    finding = {
        "file": "src/foo.py",
        "line_start": 42,
        "line_end": 44,
        "severity": "MAJOR",
        "text": "This is a finding description that is more than fifty characters long for sure.",
    }
    ok, diag = P.validate_finding_quality(finding)
    assert ok is True


def test_validate_finding_quality_fails_on_empty_text():
    finding = {"file": "src/foo.py", "line_start": 1, "severity": "MAJOR", "text": ""}
    ok, diag = P.validate_finding_quality(finding)
    assert ok is False
    assert "description" in diag.lower() or "text" in diag.lower()


def test_validate_finding_quality_fails_on_general_file():
    finding = {"file": "(general)", "line_start": 0, "severity": "MINOR",
              "text": "Latency placeholder content here that is plenty long enough."}
    ok, diag = P.validate_finding_quality(finding)
    assert ok is False
    assert "general" in diag.lower() or "file" in diag.lower()


def test_validate_finding_quality_fails_on_bad_severity():
    finding = {"file": "x.py", "line_start": 1, "severity": "BLOCKER",
              "text": "Some content of sufficient length describing the problem in detail here."}
    ok, diag = P.validate_finding_quality(finding)
    assert ok is False
    assert "severity" in diag.lower()


def test_validate_finding_quality_fails_on_zero_line():
    finding = {"file": "x.py", "line_start": 0, "severity": "MAJOR",
              "text": "Some content of sufficient length describing the problem in detail here."}
    ok, diag = P.validate_finding_quality(finding)
    assert ok is False
    assert "line" in diag.lower()


def _write_smoke_jsonl(path: str, pr_id: str, inline_findings: "list[dict]",
                      latency_placeholders: int = 1):
    comments = []
    for f in inline_findings:
        comments.append(f)
    for _ in range(latency_placeholders):
        comments.append({"file": "(general)", "line_start": 0, "severity": "MINOR",
                        "text": "🕒 Ревью будет готово через ~0.5 минут."})
    record = {"pr_id": pr_id, "comments": comments, "raw_records": "x"}
    with open(path, "w") as fh:
        fh.write(json.dumps(record) + "\n")


def test_smoke_three_prs_passes_when_defect_rich_has_findings(tmp_path):
    smoke_set = [
        {"pr_id": "gitlab:555/x!1", "kind": "small-refactor", "smoke_min_inline_findings": 0},
        {"pr_id": "gitlab:935/y!10", "kind": "defect-rich", "smoke_min_inline_findings": 1},
        {"pr_id": "gitlab:160/z!335", "kind": "medium-bugfix", "smoke_min_inline_findings": 0},
    ]

    def fake_run_driver(dataset, pr_id, output_path, timeout_s, **kw):
        if "y!10" in pr_id:
            _write_smoke_jsonl(output_path, pr_id, inline_findings=[
                {"file": "src/handler.py", "line_start": 42, "line_end": 44, "severity": "MAJOR",
                 "text": "This finding has enough characters to pass length validation easily here."}
            ])
        else:
            _write_smoke_jsonl(output_path, pr_id, inline_findings=[])
        proc = MagicMock(returncode=0, stdout="OK", stderr="")
        return proc, output_path

    with patch("harness.tier3_preflight._run_dryrun_driver", side_effect=fake_run_driver):
        ok, diag = P.smoke_three_prs(dataset="x.jsonl", smoke_set=smoke_set, timeout_s=120)
    assert ok is True


def test_smoke_three_prs_fails_when_defect_rich_yields_zero_inline(tmp_path):
    smoke_set = [
        {"pr_id": "gitlab:935/y!10", "kind": "defect-rich", "smoke_min_inline_findings": 1},
    ]

    def fake_run_driver(dataset, pr_id, output_path, timeout_s, **kw):
        _write_smoke_jsonl(output_path, pr_id, inline_findings=[])  # only latency
        proc = MagicMock(returncode=0, stdout="OK", stderr="")
        return proc, output_path

    with patch("harness.tier3_preflight._run_dryrun_driver", side_effect=fake_run_driver):
        ok, diag = P.smoke_three_prs(dataset="x.jsonl", smoke_set=smoke_set, timeout_s=120)
    assert ok is False
    assert "defect-rich" in diag or "y!10" in diag


def test_smoke_three_prs_fails_when_finding_quality_bad(tmp_path):
    smoke_set = [
        {"pr_id": "gitlab:935/y!10", "kind": "defect-rich", "smoke_min_inline_findings": 1},
    ]

    def fake_run_driver(dataset, pr_id, output_path, timeout_s, **kw):
        _write_smoke_jsonl(output_path, pr_id, inline_findings=[
            {"file": "src/x.py", "line_start": 0, "severity": "MAJOR", "text": "short"}  # bad quality
        ])
        proc = MagicMock(returncode=0, stdout="OK", stderr="")
        return proc, output_path

    with patch("harness.tier3_preflight._run_dryrun_driver", side_effect=fake_run_driver):
        ok, diag = P.smoke_three_prs(dataset="x.jsonl", smoke_set=smoke_set, timeout_s=120)
    assert ok is False
    assert "quality" in diag.lower()
