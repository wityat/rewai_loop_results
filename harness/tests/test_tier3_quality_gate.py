import json

import pytest

from harness.tier3_quality_gate import (
    classify_pr_clean,
    render_contamination_report,
    run_quality_gate,
    write_clean_subset,
)


def _make_record(pr_id: str, raw_records: str, n_findings: int = 0) -> dict:
    return {"pr_id": pr_id, "raw_records": raw_records, "n_findings": n_findings, "latency_ms": 1000}


def test_clean_when_complete_ok_and_no_errors():
    rec = _make_record("gitlab:x/y!1",
                       '{"method":"addedAsReviewer"}\n'
                       '{"method":"_prComplete","args":{"status":"ok","latencyMs":5000}}\n')
    r = classify_pr_clean(rec)
    assert r.is_clean is True
    assert r.reason == "clean"


def test_contaminated_when_branch_not_found_in_record():
    rec = _make_record("gitlab:x/y!2",
                       '{"method":"_prComplete","args":{"status":"error"}}\n'
                       '{"method":"addCommentToPrUrl","args":{"text":"Произошла ошибка при обработке PR: Branch not found: feature/baseline"}}\n')
    r = classify_pr_clean(rec)
    assert r.is_clean is False
    assert r.reason == "branch_not_found"


def test_contaminated_when_pod_processing_error_in_record():
    rec = _make_record("bb:x/y!3",
                       '{"method":"_prComplete","args":{"status":"error"}}\n'
                       '{"method":"addCommentToPrUrl","args":{"text":"Произошла ошибка при обработке PR: something"}}\n')
    r = classify_pr_clean(rec)
    assert r.is_clean is False
    assert r.reason == "pod_processing_error"


def test_contaminated_when_no_complete_marker():
    rec = _make_record("gitlab:x/y!4",
                       '{"method":"addCommentToPrUrl","args":{"text":"🕒 Ревью будет готово через ~5 минут."}}\n')
    r = classify_pr_clean(rec)
    assert r.is_clean is False
    assert r.reason == "no_completion_marker"


def test_contaminated_when_complete_status_not_ok():
    rec = _make_record("gitlab:x/y!5",
                       '{"method":"_prComplete","args":{"status":"error","latencyMs":100}}\n')
    r = classify_pr_clean(rec)
    assert r.is_clean is False
    assert r.reason == "completion_status_not_ok"


def test_clean_when_complete_appears_twice_first_ok():
    rec = _make_record("gitlab:x/y!6",
                       '{"method":"_prComplete","args":{"status":"ok"}}\n'
                       '{"method":"_prComplete","args":{"status":"ok"}}\n')
    r = classify_pr_clean(rec)
    assert r.is_clean is True


def test_run_quality_gate_separates_clean_and_contaminated(tmp_path):
    # 3 golden PRs; 1 clean, 1 branch_not_found, 1 missing-from-run
    golden = tmp_path / "golden.jsonl"
    with open(golden, "w") as f:
        for pid in ["gitlab:x/y!1", "gitlab:x/y!2", "gitlab:x/y!3"]:
            f.write(json.dumps({"pr_id": pid}) + "\n")

    run = tmp_path / "run.jsonl"
    with open(run, "w") as f:
        f.write(json.dumps(_make_record(
            "gitlab:x/y!1",
            '{"method":"_prComplete","args":{"status":"ok"}}\n'
        )) + "\n")
        f.write(json.dumps(_make_record(
            "gitlab:x/y!2",
            '{"method":"_prComplete","args":{"status":"error"}}\n'
            '{"method":"addCommentToPrUrl","args":{"text":"Branch not found: feature/baseline"}}\n'
        )) + "\n")
        # gitlab:x/y!3 missing entirely

    report = run_quality_gate(str(run), str(golden))
    assert report.total_golden == 3
    assert report.clean_ids == ["gitlab:x/y!1"]
    assert report.contaminated_ids == [("gitlab:x/y!2", "branch_not_found")]
    assert report.not_in_run_ids == ["gitlab:x/y!3"]


def test_render_contamination_report_includes_breakdown(tmp_path):
    golden = tmp_path / "golden.jsonl"
    with open(golden, "w") as f:
        f.write(json.dumps({"pr_id": "gitlab:x!1"}) + "\n")
        f.write(json.dumps({"pr_id": "gitlab:x!2"}) + "\n")

    run = tmp_path / "run.jsonl"
    with open(run, "w") as f:
        f.write(json.dumps(_make_record("gitlab:x!1",
                                        '{"method":"_prComplete","args":{"status":"ok"}}\n')) + "\n")
        f.write(json.dumps(_make_record("gitlab:x!2",
                                        '{"method":"_prComplete","args":{"status":"error"}}\n')) + "\n")

    report = run_quality_gate(str(run), str(golden))
    md = render_contamination_report(report, str(run))
    assert "**Clean PRs:** 1" in md
    assert "completion_status_not_ok" in md
    assert "gitlab:x!1" in md
    assert "gitlab:x!2" in md


def test_write_clean_subset_uses_selection_schema_when_available(tmp_path):
    golden = tmp_path / "golden.jsonl"
    selection = tmp_path / "selection.jsonl"
    run = tmp_path / "run.jsonl"
    out_subset = tmp_path / "clean.jsonl"

    with open(golden, "w") as f:
        f.write(json.dumps({"pr_id": "gitlab:x!1"}) + "\n")
    with open(selection, "w") as f:
        f.write(json.dumps({
            "metadata": {"pr_id": "gitlab:x!1", "url": "http://x"},
            "files": [], "review_comments": [], "tags": {}, "total_changed_lines": 0, "fetched_at": "t",
        }) + "\n")
    with open(run, "w") as f:
        f.write(json.dumps(_make_record("gitlab:x!1",
                                        '{"method":"_prComplete","args":{"status":"ok"}}\n')) + "\n")

    report = run_quality_gate(str(run), str(golden))
    n = write_clean_subset(report, str(selection), str(out_subset))
    assert n == 1
    line = out_subset.read_text(encoding="utf-8").splitlines()[0]
    rec = json.loads(line)
    # Verify Candidate schema preserved
    assert rec["metadata"]["pr_id"] == "gitlab:x!1"
    assert "files" in rec


def test_cli_exits_nonzero_when_below_min_clean(tmp_path):
    golden = tmp_path / "golden.jsonl"
    run = tmp_path / "run.jsonl"
    out_subset = tmp_path / "clean.jsonl"
    out_report = tmp_path / "report.md"

    with open(golden, "w") as f:
        for i in range(5):
            f.write(json.dumps({"pr_id": f"gitlab:x!{i}"}) + "\n")
    # Only 1 clean record present
    with open(run, "w") as f:
        f.write(json.dumps(_make_record("gitlab:x!0",
                                        '{"method":"_prComplete","args":{"status":"ok"}}\n')) + "\n")

    from harness.tier3_quality_gate import main
    rc = main([
        "--run", str(run),
        "--golden", str(golden),
        "--out-clean-subset", str(out_subset),
        "--out-report", str(out_report),
        "--min-clean-prs", "3",
    ])
    assert rc == 2
    assert out_report.exists()
    assert out_subset.exists()


def test_clean_no_marker_when_baseline_has_real_review():
    rec = _make_record("gitlab:x/y!7",
                       '{"method":"addedAsReviewer"}\n'
                       '{"method":"addCommentToPrUrl","args":{"text":"# Найдена реальная проблема в коде"}}\n')
    r = classify_pr_clean(rec, require_complete_marker=False)
    assert r.is_clean is True
    assert r.reason == "clean_no_marker"


def test_contaminated_when_only_wait_notif_and_no_marker_required():
    rec = _make_record("gitlab:x/y!8",
                       '{"method":"addCommentToPrUrl","args":{"text":"🕒 Ревью будет готово через ~5 минут."}}\n')
    r = classify_pr_clean(rec, require_complete_marker=False)
    assert r.is_clean is False
    assert r.reason == "no_real_review_content"


def test_marker_requirement_strict_by_default():
    rec = _make_record("gitlab:x/y!9",
                       '{"method":"addCommentToPrUrl","args":{"text":"real review"}}\n')
    # With default require_complete_marker=True, no marker = contaminated
    r = classify_pr_clean(rec)
    assert r.is_clean is False
    assert r.reason == "no_completion_marker"


def test_cli_passes_when_above_min_clean(tmp_path):
    golden = tmp_path / "golden.jsonl"
    run = tmp_path / "run.jsonl"
    out_subset = tmp_path / "clean.jsonl"
    out_report = tmp_path / "report.md"

    with open(golden, "w") as f:
        for i in range(4):
            f.write(json.dumps({"pr_id": f"gitlab:x!{i}"}) + "\n")
    with open(run, "w") as f:
        for i in range(4):
            f.write(json.dumps(_make_record(f"gitlab:x!{i}",
                                            '{"method":"_prComplete","args":{"status":"ok"}}\n')) + "\n")

    from harness.tier3_quality_gate import main
    rc = main([
        "--run", str(run),
        "--golden", str(golden),
        "--out-clean-subset", str(out_subset),
        "--out-report", str(out_report),
        "--min-clean-prs", "3",
    ])
    assert rc == 0
