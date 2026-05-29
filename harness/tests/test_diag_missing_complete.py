import json
from pathlib import Path

from harness.diag_missing_complete import (
    classify_pr_outcome,
    find_prs_without_complete,
    pr_has_complete_event,
)

FIXTURE = Path(__file__).parent / "fixtures" / "tier3_sample.jsonl"


def test_pr_has_complete_event_true_when_present():
    assert pr_has_complete_event(
        '{"method":"_prComplete","args":{"status":"ok"}}\n'
    ) is True


def test_pr_has_complete_event_false_when_absent():
    assert pr_has_complete_event(
        '{"method":"addedAsReviewer","args":{}}\n'
    ) is False


def test_pr_has_complete_event_true_when_present_twice():
    raw = (
        '{"method":"_prComplete","args":{}}\n'
        '{"method":"_prComplete","args":{}}\n'
    )
    assert pr_has_complete_event(raw) is True


def test_find_prs_without_complete_returns_missing_only(tmp_path):
    golden_path = tmp_path / "golden.jsonl"
    with open(golden_path, "w") as f:
        for pr in [
            "pr-020",
            "pr-004",
            "pr-012",
        ]:
            f.write(json.dumps({"pr_id": pr}) + "\n")

    missing = find_prs_without_complete(str(FIXTURE), str(golden_path))
    assert missing == ["pr-004"]


def test_find_prs_without_complete_flags_golden_pr_not_in_run(tmp_path):
    golden_path = tmp_path / "golden.jsonl"
    with open(golden_path, "w") as f:
        for pr in [
            "pr-020",
            "pr-004",
            "gitlab:999/never-ran!1",
        ]:
            f.write(json.dumps({"pr_id": pr}) + "\n")

    missing = find_prs_without_complete(str(FIXTURE), str(golden_path))
    assert "pr-004" in missing
    assert "gitlab:999/never-ran!1" in missing


def test_classify_error_when_no_events_at_all():
    assert classify_pr_outcome("") == "error"


def test_classify_error_when_only_reviewer_event():
    raw = '{"method":"addedAsReviewer","args":{}}\n'
    assert classify_pr_outcome(raw) == "error"


def test_classify_timeout_with_review_when_real_comments_posted_no_complete():
    raw = (
        '{"method":"addedAsReviewer","args":{}}\n'
        '{"method":"approvePr","args":{}}\n'
        '{"method":"addCommentToPrUrl","args":{"text":"some real review"}}\n'
    )
    assert classify_pr_outcome(raw) == "timeout_with_review"


def test_classify_timeout_wait_only_when_only_wait_notification_posted():
    raw = (
        '{"method":"addedAsReviewer","args":{}}\n'
        '{"method":"addCommentToPrUrl","args":{"text":"\\ud83d\\udd52 Ревью будет готово через ~7.1 минут."}}\n'
    )
    assert classify_pr_outcome(raw) == "timeout_wait_only"


def test_classify_no_findings_clean_when_empty_report():
    raw = (
        '{"method":"addedAsReviewer","args":{}}\n'
        '{"method":"addCommentToPrUrl","args":{"text":"# Отчет\\n\\nНет проблем для отображения."}}\n'
    )
    assert classify_pr_outcome(raw) == "no_findings_clean"


def test_classify_complete_when_marker_present():
    raw = '{"method":"_prComplete","args":{"status":"ok"}}\n'
    assert classify_pr_outcome(raw) == "complete"


def test_cli_emits_markdown_table(tmp_path, capsys):
    golden_path = tmp_path / "golden.jsonl"
    with open(golden_path, "w") as f:
        for pr in [
            "pr-020",
            "pr-004",
            "pr-012",
        ]:
            f.write(json.dumps({"pr_id": pr}) + "\n")

    from harness.diag_missing_complete import main
    rc = main(["--run", str(FIXTURE), "--golden", str(golden_path)])
    assert rc == 0

    out = capsys.readouterr().out
    assert "| pr_id |" in out
    assert "pr-004" in out
    # Should be classified as 'error' (only addedAsReviewer in fixture)
    assert "error" in out
