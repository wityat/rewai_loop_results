import json
from unittest.mock import patch

from harness.tier3_smoke import pick_smoke_prs, validate_smoke_output


def test_pick_smoke_prs_takes_first_gitlab_and_first_bitbucket(tmp_path):
    sel = tmp_path / "sel.jsonl"
    records = [
        {"metadata": {"pr_id": "gitlab:1/a!1"}},
        {"metadata": {"pr_id": "gitlab:1/a!2"}},
        {"metadata": {"pr_id": "bitbucket:X/y!10"}},
        {"metadata": {"pr_id": "bitbucket:X/y!11"}},
    ]
    with open(sel, "w") as f:
        for r in records:
            f.write(json.dumps(r) + "\n")
    gl, bb = pick_smoke_prs(str(sel))
    assert gl == "gitlab:1/a!1"
    assert bb == "bitbucket:X/y!10"


def test_pick_smoke_prs_returns_none_when_missing(tmp_path):
    sel = tmp_path / "sel.jsonl"
    with open(sel, "w") as f:
        f.write(json.dumps({"metadata": {"pr_id": "gitlab:1/a!1"}}) + "\n")
    gl, bb = pick_smoke_prs(str(sel))
    assert gl == "gitlab:1/a!1"
    assert bb is None


def test_validate_smoke_output_passes_when_all_clean(tmp_path):
    out = tmp_path / "smoke.jsonl"
    with open(out, "w") as f:
        f.write(json.dumps({
            "pr_id": "gitlab:1/a!1",
            "raw_records": '{"method":"_prComplete","args":{"status":"ok"}}\n',
        }) + "\n")
        f.write(json.dumps({
            "pr_id": "bitbucket:X/y!10",
            "raw_records": '{"method":"_prComplete","args":{"status":"ok"}}\n',
        }) + "\n")
    passed, issues = validate_smoke_output(str(out))
    assert passed is True
    assert issues == []


def test_validate_smoke_output_fails_on_branch_not_found(tmp_path):
    out = tmp_path / "smoke.jsonl"
    with open(out, "w") as f:
        f.write(json.dumps({
            "pr_id": "gitlab:1/a!1",
            "raw_records": '{"method":"_prComplete","args":{"status":"ok"}}\n',
        }) + "\n")
        f.write(json.dumps({
            "pr_id": "bitbucket:X/y!10",
            "raw_records": '{"method":"_prComplete","args":{"status":"error"}}\n'
                            '{"method":"addCommentToPrUrl","args":{"text":"Произошла ошибка при обработке PR: Branch not found: feature/baseline"}}\n',
        }) + "\n")
    passed, issues = validate_smoke_output(str(out))
    assert passed is False
    assert any("branch_not_found" in i for i in issues)


def test_validate_smoke_output_fails_when_no_records(tmp_path):
    out = tmp_path / "smoke.jsonl"
    out.write_text("", encoding="utf-8")
    passed, issues = validate_smoke_output(str(out))
    assert passed is False
    assert "no records produced" in issues[0]


def test_check_pod_dryrun_state_clean_passes_when_dir_empty(monkeypatch):
    """When pod's dryrun dir is empty, gate passes."""
    from harness.tier3_preflight import check_pod_dryrun_state_clean

    class FakeProc:
        returncode = 0
        stdout = "0\n"
        stderr = ""

    monkeypatch.setattr(
        "harness.tier3_preflight._kubectl_get_pods_json",
        lambda **kw: {"items": [{"metadata": {"name": "p1"}, "status": {"phase": "Running"}}]},
    )
    monkeypatch.setattr("harness.tier3_preflight._kubectl", lambda *a, **kw: FakeProc())

    ok, msg = check_pod_dryrun_state_clean(max_stale_files=0)
    assert ok is True
    assert "0 files" in msg


def test_check_pod_dryrun_state_clean_fails_when_stale_files(monkeypatch):
    from harness.tier3_preflight import check_pod_dryrun_state_clean

    class FakeProc:
        returncode = 0
        stdout = "52\n"
        stderr = ""

    monkeypatch.setattr(
        "harness.tier3_preflight._kubectl_get_pods_json",
        lambda **kw: {"items": [{"metadata": {"name": "p1"}, "status": {"phase": "Running"}}]},
    )
    monkeypatch.setattr("harness.tier3_preflight._kubectl", lambda *a, **kw: FakeProc())

    ok, msg = check_pod_dryrun_state_clean(max_stale_files=2)
    assert ok is False
    assert "52 stale files" in msg
