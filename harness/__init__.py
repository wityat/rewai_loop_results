"""Measurement harness for rewAI evaluation thesis.

Computes Precision / Recall / FPR / Severity metrics for code review agents
against a golden dataset. Supports jury aggregation and bootstrap CI.

Protocol: ../golden_dataset/labeling_protocol.md (v1+).
"""

from harness.schemas import (
    Category,
    Finding,
    GroundTruth,
    JurorOutput,
    AgentComment,
    MetricResult,
    Severity,
    Source,
    Verdict,
)

__all__ = [
    "Category",
    "Finding",
    "GroundTruth",
    "JurorOutput",
    "AgentComment",
    "MetricResult",
    "Severity",
    "Source",
    "Verdict",
]
