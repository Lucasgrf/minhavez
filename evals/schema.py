"""Pydantic v2 extraction and evaluation smoke-test schemas for MinhaVez.

Re-exports canonical domain models from minhavez.domain.extraction as the single
source of truth without inventing M1 quality thresholds or baseline targets.
"""

from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, StringConstraints, model_validator

from minhavez.domain.extraction import (
    ActExtraction,
    ActType,
    PersonExtraction,
    VacancyType,
)

NonEmptyStr3 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3)]
NonEmptyStr5 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=5)]
NonEmptyStr10 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=10)]


class GoldenSetCase(BaseModel):
    """Annotated evaluation case (real or synthetic) verifying extractor & review gate."""

    case_id: NonEmptyStr3
    synthetic: bool = False
    description: NonEmptyStr5
    raw_excerpt: NonEmptyStr10
    expected: ActExtraction

    @model_validator(mode="after")
    def require_verbatim_evidence(self) -> GoldenSetCase:
        """Ensure expected.trecho_fonte is grounded verbatim inside raw_excerpt."""
        if self.expected.trecho_fonte not in self.raw_excerpt:
            raise ValueError("expected.trecho_fonte must appear verbatim inside raw_excerpt.")
        return self


class SmokeEvalCase(GoldenSetCase):
    """Synthetic smoke-test fixture verifying schema and runner wiring offline."""

    @model_validator(mode="after")
    def require_synthetic_flag_and_evidence(self) -> SmokeEvalCase:
        """Ensure smoke fixtures remain synthetic and grounded in raw_excerpt."""
        if not self.synthetic:
            raise ValueError("Smoke fixtures must set synthetic=true.")
        return self


class SmokeEvalReport(BaseModel):
    """Structured offline smoke-eval execution report."""

    mode: str = "synthetic_smoke"
    baseline_status: str = "pending_m1"
    total_cases: int
    passed_cases: int
    failed_case_ids: list[str]


__all__ = [
    "ActExtraction",
    "ActType",
    "GoldenSetCase",
    "PersonExtraction",
    "SmokeEvalCase",
    "SmokeEvalReport",
    "VacancyType",
]
