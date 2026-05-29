"""Tests for per-file Detailed-mode crossmodel runner (Tier-2 component mode).

Production semantics: DetailedReviewSubProcessor iterates over PathToDiff,
each file → one LLM call with that file's diff. Our golden candidates store
hunks per file in `Candidate.files[].diff`. The runner must:

1. Skip binary files and files with empty/missing diff.
2. Build a per-file user prompt that contains only that file's path + diff.
3. Aggregate findings across files into a single AgentComment list.
4. Override each finding's `file` to the file the call was issued for
   (defends against models that omit/garble `filepath` in output).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness.run_crossmodel_juror_perfile import (
    build_perfile_user_prompt,
    iter_reviewable_files,
    run_perfile_pr,
)
from harness.schemas import (
    Candidate,
    CandidateTags,
    ChangedFile,
    ChangeType,
    CommentsBucket,
    DepthHint,
    PRMetadata,
    SizeBucket,
)


def _make_candidate() -> Candidate:
    md = PRMetadata(
        pr_id="gitlab:foo/bar!1",
        provider="gitlab",
        project="foo",
        repository="bar",
        number=1,
        title="t",
        description="d",
        author="alice",
        state="merged",
        created_at="2026-01-01T00:00:00Z",
        url="https://example.com/foo/bar/-/merge_requests/1",
    )
    files = [
        ChangedFile(
            path="src/Good.java",
            added_lines=3,
            removed_lines=0,
            is_binary=False,
            status="modified",
            diff="@@ -1,3 +1,3 @@\n-old\n+new\n context",
        ),
        ChangedFile(
            path="image.png",
            added_lines=0,
            removed_lines=0,
            is_binary=True,
            status="modified",
            diff=None,
        ),
        ChangedFile(
            path="src/Empty.java",
            added_lines=0,
            removed_lines=0,
            is_binary=False,
            status="modified",
            diff="",
        ),
        ChangedFile(
            path="src/Other.py",
            added_lines=5,
            removed_lines=1,
            is_binary=False,
            status="modified",
            diff="@@ -10,2 +10,6 @@\n-x = 1\n+x = 2\n+y = 3",
        ),
    ]
    tags = CandidateTags(
        language="java",
        size=SizeBucket.S,
        num_comments=CommentsBucket.ZERO,
        has_tests=False,
        change_type=ChangeType.REFACTOR,
        depth_hint=DepthHint.UNKNOWN,
    )
    return Candidate(
        metadata=md,
        files=files,
        review_comments=[],
        tags=tags,
        total_changed_lines=8,
        fetched_at="2026-05-19T00:00:00Z",
    )


def test_iter_reviewable_files_skips_binary_and_empty():
    cand = _make_candidate()
    paths = [f.path for f in iter_reviewable_files(cand)]
    assert paths == ["src/Good.java", "src/Other.py"]


def test_build_perfile_user_prompt_contains_only_file_diff():
    cand = _make_candidate()
    f = cand.files[0]
    prompt = build_perfile_user_prompt(cand, f)
    # Must contain the file path and the diff text
    assert "src/Good.java" in prompt
    assert "-old" in prompt and "+new" in prompt
    # Must NOT contain OTHER files' diffs
    assert "x = 2" not in prompt
    assert "src/Other.py" not in prompt
    # Should contain pr_url (mirrors production appendPrUrlToDiff)
    assert cand.metadata.url in prompt


def test_run_perfile_pr_calls_backend_once_per_reviewable_file_and_aggregates():
    cand = _make_candidate()
    calls: list[str] = []

    class FakeBackend:
        model_label = "fake"

        def chat(self, system_prompt: str, user_prompt: str,
                 max_tokens: int = 16000) -> str:
            calls.append(user_prompt)
            # Return findings — pretend the model emitted a wrong filepath; the
            # runner should overwrite it from the call's file.
            return json.dumps([{
                "filepath": "WRONG/path.java",
                "codeLines": {"startLine": 1, "endLine": 2},
                "problemDescription": "issue here",
                "severity": "MINOR",
            }])

    comments, n_calls = run_perfile_pr(
        backend=FakeBackend(),
        system_prompt="SYS",
        candidate=cand,
        max_tokens=2048,
    )
    # 2 reviewable files (binary and empty-diff are skipped)
    assert n_calls == 2
    assert len(calls) == 2
    # Findings aggregated, file path overridden to the call's file
    assert len(comments) == 2
    files = sorted(c.file for c in comments)
    assert files == ["src/Good.java", "src/Other.py"]


def test_run_perfile_pr_continues_when_one_file_fails():
    cand = _make_candidate()
    call_idx = {"n": 0}

    class FlakyBackend:
        model_label = "flaky"

        def chat(self, system_prompt: str, user_prompt: str,
                 max_tokens: int = 16000) -> str:
            call_idx["n"] += 1
            if call_idx["n"] == 1:
                raise RuntimeError("transient")
            return json.dumps([{
                "filepath": "ignored",
                "codeLines": {"startLine": 1, "endLine": 1},
                "problemDescription": "ok",
                "severity": "INFO",
            }])

    comments, n_calls = run_perfile_pr(
        backend=FlakyBackend(),
        system_prompt="SYS",
        candidate=cand,
        max_tokens=2048,
    )
    # 2 attempts; 1st failed, 2nd succeeded → 1 comment
    assert n_calls == 2
    assert len(comments) == 1


def test_run_perfile_pr_no_reviewable_files_returns_empty():
    """A PR consisting only of binary/empty-diff files yields no calls and
    no comments — but is not an error (it's a valid degenerate case)."""
    md = PRMetadata(
        pr_id="gitlab:foo/bar!2",
        provider="gitlab",
        project="foo",
        repository="bar",
        number=2,
        title="t",
        description="d",
        author="alice",
        state="merged",
        created_at="2026-01-01T00:00:00Z",
        url="https://example.com",
    )
    cand = Candidate(
        metadata=md,
        files=[
            ChangedFile(path="img.png", added_lines=0, removed_lines=0,
                        is_binary=True, status="modified", diff=None),
        ],
        review_comments=[],
        tags=CandidateTags(
            language="other", size=SizeBucket.XS,
            num_comments=CommentsBucket.ZERO,
            has_tests=False, change_type=ChangeType.CHORE,
            depth_hint=DepthHint.UNKNOWN,
        ),
        total_changed_lines=0,
        fetched_at="2026-05-19T00:00:00Z",
    )

    class NeverCalled:
        model_label = "x"

        def chat(self, *a, **k):
            raise AssertionError("should not be called")

    comments, n_calls = run_perfile_pr(
        backend=NeverCalled(), system_prompt="", candidate=cand, max_tokens=2048,
    )
    assert comments == []
    assert n_calls == 0
