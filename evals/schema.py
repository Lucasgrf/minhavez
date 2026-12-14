"""Pydantic v2 extraction and evaluation smoke-test schemas for MinhaVez.

Defines the canonical extraction schema from docs/01-specification.md (Section 5.1)
without inventing M1 quality thresholds or baseline targets.
"""

from __future__ import annotations

import math
from datetime import date
from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints, model_validator

NonEmptyStr2 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2)]
NonEmptyStr3 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3)]
NonEmptyStr5 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=5)]
NonEmptyStr10 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=10)]


class ActType(StrEnum):
    """Canonical official gazette personnel act taxonomy."""

    NOMEACAO = "nomeacao"
    CONVOCACAO = "convocacao"
    RETIFICACAO = "retificacao"
    TORNAR_SEM_EFEITO = "tornar_sem_efeito"
    DESISTENCIA = "desistencia"
    OUTRO = "outro"


class VacancyType(StrEnum):
    """Canonical vacancy reserve category."""

    AMPLA = "ampla"
    PCD = "PcD"
    COTAS = "cotas"


class PersonExtraction(BaseModel):
    """Single candidate extracted from an official gazette act."""

    nome: NonEmptyStr2
    classificacao: int | None = Field(default=None, ge=1)
    tipo_vaga: VacancyType


class ActExtraction(BaseModel):
    """Structured output schema for an official gazette personnel act."""

    tipo_ato: ActType
    orgao: NonEmptyStr2
    concurso_ref: str | None = None
    cargo: NonEmptyStr2
    pessoas: list[PersonExtraction]
    ato_referenciado: str | None = None
    data_publicacao: date
    trecho_fonte: NonEmptyStr10
    confianca: dict[str, float] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_domain_invariants(self) -> ActExtraction:
        """Enforce deterministic schema invariants defined in docs/01-specification.md."""
        for field_name, score in self.confianca.items():
            if not math.isfinite(score) or not 0.0 <= score <= 1.0:
                raise ValueError(
                    f"Confidence score for {field_name!r} must be between 0.0 and 1.0."
                )

        if self.tipo_ato in {ActType.RETIFICACAO, ActType.TORNAR_SEM_EFEITO} and not (
            self.ato_referenciado and self.ato_referenciado.strip()
        ):
            raise ValueError(
                f"ato_referenciado is mandatory when tipo_ato is {self.tipo_ato.value!r}."
            )

        if self.tipo_ato in {ActType.NOMEACAO, ActType.CONVOCACAO} and not self.pessoas:
            raise ValueError(f"pessoas must be non-empty for {self.tipo_ato.value!r} acts.")

        return self


class SmokeEvalCase(BaseModel):
    """Synthetic smoke-test fixture verifying schema and runner wiring offline."""

    case_id: NonEmptyStr3
    synthetic: bool
    description: NonEmptyStr5
    raw_excerpt: NonEmptyStr10
    expected: ActExtraction

    @model_validator(mode="after")
    def require_synthetic_flag_and_evidence(self) -> SmokeEvalCase:
        """Ensure smoke fixtures remain synthetic and grounded in raw_excerpt."""
        if not self.synthetic:
            raise ValueError("Smoke fixtures must set synthetic=true.")
        if self.expected.trecho_fonte not in self.raw_excerpt:
            raise ValueError("expected.trecho_fonte must appear verbatim inside raw_excerpt.")
        return self


class SmokeEvalReport(BaseModel):
    """Structured offline smoke-eval execution report."""

    mode: str = "synthetic_smoke"
    baseline_status: str = "pending_m1"
    total_cases: int
    passed_cases: int
    failed_case_ids: list[str]
