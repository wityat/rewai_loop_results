"""Shared fixtures: synthetic findings/comments for deterministic tests."""

from __future__ import annotations

from typing import Callable, Sequence

import pytest

from harness.schemas import (
    AgentComment,
    Category,
    Finding,
    JurorOutput,
    Severity,
    Source,
    Verdict,
)


def make_finding(
    fid: str = "f-1",
    file: str = "src/a.java",
    line_start: int = 10,
    line_end: int | None = None,
    category: Category = Category.BUG,
    severity: Severity = Severity.MAJOR,
    is_defect: bool = True,
    source: Source = Source.JUROR,
    reason: str = "null dereference",
    confidence: float = 0.9,
    **overrides,
) -> Finding:
    data = dict(
        finding_id=fid,
        file=file,
        line_start=line_start,
        line_end=line_start if line_end is None else line_end,
        category=category,
        severity=severity,
        is_defect=is_defect,
        source=source,
        reason=reason,
        confidence=confidence,
    )
    data.update(overrides)
    return Finding(**data)


def make_comment(
    cid: str = "c-1",
    file: str = "src/a.java",
    line_start: int = 10,
    line_end: int | None = None,
    severity: Severity = Severity.MAJOR,
    category: Category | None = Category.BUG,
    text: str = "null dereference",
    confidence: float | None = 0.8,
    latency_ms: int | None = 500,
) -> AgentComment:
    return AgentComment(
        comment_id=cid,
        file=file,
        line_start=line_start,
        line_end=line_start if line_end is None else line_end,
        severity=severity,
        category=category,
        text=text,
        confidence=confidence,
        latency_ms=latency_ms,
    )


def make_juror_output(juror_id: str, findings: list[Finding], pr_id: str = "pr-1") -> JurorOutput:
    return JurorOutput(
        pr_id=pr_id,
        juror_id=juror_id,
        protocol_version="v1",
        timestamp="2026-04-20T12:00:00Z",
        findings=findings,
    )


@pytest.fixture
def finding_factory() -> Callable[..., Finding]:
    return make_finding


@pytest.fixture
def comment_factory() -> Callable[..., AgentComment]:
    return make_comment


@pytest.fixture
def juror_factory() -> Callable[..., JurorOutput]:
    return make_juror_output


@pytest.fixture
def stub_embedder() -> Callable[[str], Sequence[float]]:
    """Deterministic character-bag embedder — similar strings get similar vectors.

    Not semantically meaningful; fine for testing matching logic. Production runs
    should inject a real sentence-transformers model.
    """

    def embed(text: str) -> list[float]:
        vec = [0.0] * 128
        for ch in text.lower():
            vec[ord(ch) % 128] += 1.0
        norm = sum(x * x for x in vec) ** 0.5 or 1.0
        return [x / norm for x in vec]

    return embed
