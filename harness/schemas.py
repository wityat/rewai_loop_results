"""Pydantic schemas aligned with labeling_protocol.md v1.

Severity is 4-level (CRITICAL/MAJOR/MINOR/INFO) per CVSS alignment.
Category enumerates defect types from protocol section 2.6.
"""

from __future__ import annotations

from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field, field_validator


class Severity(str, Enum):
    CRITICAL = "CRITICAL"
    MAJOR = "MAJOR"
    MINOR = "MINOR"
    INFO = "INFO"

    @property
    def level(self) -> int:
        return _SEVERITY_LEVEL[self]

    @classmethod
    def from_level(cls, value: int) -> "Severity":
        return _LEVEL_SEVERITY[value]

    def collapse_to_3level(self) -> "Severity":
        """For comparison with 3-level agents (rewAI): CRITICAL collapses to MAJOR."""
        return Severity.MAJOR if self is Severity.CRITICAL else self


_SEVERITY_LEVEL = {
    Severity.CRITICAL: 4,
    Severity.MAJOR: 3,
    Severity.MINOR: 2,
    Severity.INFO: 1,
}
_LEVEL_SEVERITY = {v: k for k, v in _SEVERITY_LEVEL.items()}


class Category(str, Enum):
    BUG = "BUG"
    SECURITY = "SECURITY"
    PERFORMANCE = "PERFORMANCE"
    ARCHITECTURE = "ARCHITECTURE"
    CORRECTNESS = "CORRECTNESS"
    TESTING = "TESTING"
    STYLE = "STYLE"


_CATEGORY_PRIORITY = {
    Category.SECURITY: 7,
    Category.BUG: 6,
    Category.PERFORMANCE: 5,
    Category.CORRECTNESS: 4,
    Category.ARCHITECTURE: 3,
    Category.TESTING: 2,
    Category.STYLE: 1,
}


def category_priority(cat: Category) -> int:
    return _CATEGORY_PRIORITY[cat]


class Source(str, Enum):
    HISTORICAL_REVIEW = "historical_review"
    JUROR = "juror"
    ADJUDICATION = "adjudication"


class Verdict(str, Enum):
    ACCEPTED = "accepted"
    RECLASSIFIED = "reclassified"
    REJECTED = "rejected"


class Finding(BaseModel):
    """Single defect annotation. See labeling_protocol.md §5."""

    finding_id: str
    file: str
    line_start: int
    line_end: int
    category: Category
    severity: Severity
    is_defect: bool
    source: Source
    historical_comment_id: Optional[str] = None
    original_severity: Optional[str] = None
    verdict: Optional[Verdict] = None
    reason: str
    confidence: float = Field(ge=0.0, le=1.0)

    @field_validator("line_end")
    @classmethod
    def _line_end_after_start(cls, v: int, info) -> int:
        start = info.data.get("line_start")
        if start is not None and v < start:
            raise ValueError("line_end must be >= line_start")
        return v


class JurorOutput(BaseModel):
    """Output of one LLM juror (or human arbiter) on one PR."""

    pr_id: str
    juror_id: str
    protocol_version: str
    timestamp: str
    findings: list[Finding]


class GroundTruth(BaseModel):
    """Aggregated ground truth for one PR after jury + adjudication."""

    pr_id: str
    protocol_version: str
    findings: list[Finding]
    jury_composition: list[str]  # juror_ids used
    adjudicated_count: int = 0  # # findings touched by adjudicator


class AgentComment(BaseModel):
    """Comment produced by an agent under evaluation (rewAI or new agent)."""

    comment_id: str
    file: str
    line_start: int
    line_end: int
    severity: Severity
    category: Optional[Category] = None  # rewAI may not emit category
    text: str
    confidence: Optional[float] = None
    latency_ms: Optional[int] = None

    @field_validator("line_end")
    @classmethod
    def _line_end_after_start(cls, v: int, info) -> int:
        start = info.data.get("line_start")
        if start is not None and v < start:
            raise ValueError("line_end must be >= line_start")
        return v


class AgentRun(BaseModel):
    """All comments produced by one agent across the dataset."""

    agent_id: str  # e.g. "rewai-baseline", "new-agent-v1"
    dataset_id: str  # golden dataset revision
    comments_per_pr: dict[str, list[AgentComment]]


class MetricResult(BaseModel):
    """Computed metrics for one agent on one dataset."""

    agent_id: str
    dataset_id: str
    n_prs: int
    n_gt_defects: int  # total defects in ground truth across dataset
    n_agent_comments: int

    tp: int
    fp: int
    fn: int

    precision: float
    recall: float
    fpr: float  # FP / (FP + TP) per protocol — "share of noise among output"

    severity_accuracy_strict: float  # exact match, with CRITICAL->MAJOR collapse for 3-level agents
    severity_mae: float  # mean absolute error on ordinal 1..4 scale

    latency_p50_ms: Optional[float] = None
    latency_p95_ms: Optional[float] = None

    # Per-category/per-severity breakdown (key -> sub-metrics)
    by_category: dict[str, "CategoryMetric"] = Field(default_factory=dict)
    by_severity: dict[str, "SeverityMetric"] = Field(default_factory=dict)


class CategoryMetric(BaseModel):
    precision: float
    recall: float
    tp: int
    fp: int
    fn: int


# ---------- Candidate / fetched PR schema ----------


class ChangeType(str, Enum):
    FEATURE = "feature"
    BUGFIX = "bugfix"
    REFACTOR = "refactor"
    HOTFIX = "hotfix"
    DOCS = "docs"
    CHORE = "chore"
    TEST = "test"
    UNKNOWN = "unknown"


class SizeBucket(str, Enum):
    XS = "XS"  # < 50 loc
    S = "S"   # 50-200
    M = "M"   # 200-500
    L = "L"   # 500-1000
    XL = "XL"  # > 1000


class CommentsBucket(str, Enum):
    ZERO = "0"
    LOW = "1-3"
    MID = "4-10"
    HIGH = "11+"


class DepthHint(str, Enum):
    STYLE_ONLY = "style_only"
    MIXED = "mixed"
    LOGIC_HEAVY = "logic_heavy"
    UNKNOWN = "unknown"


class ReviewComment(BaseModel):
    """A human-reviewer comment attached to a PR, as fetched from Bitbucket/GitLab."""

    comment_id: str
    author: str
    file: Optional[str] = None
    line_start: Optional[int] = None
    line_end: Optional[int] = None
    text: str
    severity_label: Optional[str] = None  # raw label from tool (e.g. "blocker"); unnormalized
    created_at: Optional[str] = None
    # Snapshot of the file at the commit the comment was anchored to (±20 lines
    # around line_start). Populated by the fetcher when the provider exposes the
    # commit hash on the comment's position. None when comment is general (no file)
    # or when the snapshot fetch failed.
    commented_context: Optional[str] = None
    commented_commit: Optional[str] = None  # the sha used to fetch commented_context


class ChangedFile(BaseModel):
    """One changed file in a PR diff."""

    path: str
    added_lines: int = 0
    removed_lines: int = 0
    is_binary: bool = False
    status: Optional[str] = None  # "added" / "modified" / "removed" / "renamed"
    diff: Optional[str] = None    # unified diff text; None for binary or when not fetched yet


class PRMetadata(BaseModel):
    """Core metadata about one PR/MR."""

    pr_id: str  # canonical: "<provider>:<project>/<repo>!<number>"
    provider: str  # "bitbucket" | "gitlab"
    project: str
    repository: str
    number: int
    title: str
    description: str = ""
    author: str
    state: str  # "merged" | "open" | "declined" | ...
    created_at: str
    merged_at: Optional[str] = None
    url: str


class CandidateTags(BaseModel):
    language: str
    language_distribution: dict[str, int] = Field(default_factory=dict)
    size: SizeBucket
    num_comments: CommentsBucket  # counts HUMAN review comments only
    num_human_comments: int = 0
    num_bot_comments: int = 0
    num_inline_comments: int = 0  # human comments anchored to file+line
    has_tests: bool
    change_type: ChangeType
    depth_hint: DepthHint = DepthHint.UNKNOWN


class Candidate(BaseModel):
    """A PR candidate for the golden dataset. One row in candidates.jsonl."""

    metadata: PRMetadata
    files: list[ChangedFile]
    review_comments: list[ReviewComment]
    tags: CandidateTags
    total_changed_lines: int
    fetched_at: str


class SeverityMetric(BaseModel):
    precision: float
    recall: float
    tp: int
    fp: int
    fn: int


MetricResult.model_rebuild()
