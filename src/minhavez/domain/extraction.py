"""Pure domain extraction schema, entity resolution helpers, and conservative review gate.

Zero imports of network clients, LLMs, filesystems, or web frameworks.
"""

from __future__ import annotations

import hashlib
import math
import re
import unicodedata
from datetime import date
from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints, model_validator

SCHEMA_VERSION = "v1.0.0"

NonEmptyStr2 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2)]
NonEmptyStr10 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=10)]

_PARTICLES = {"DE", "DA", "DO", "DOS", "DAS", "E"}
_NUMBERED_LINE_RE = re.compile(r"(?:^|[\n;])[ \t]*\d{1,4}[ \t]*[.)º°\-][ \t]+[A-ZÀ-Ú]{2,}")
_PIPE_TABLE_ROW_RE = re.compile(r"(?:^|\n)[ \t]*\d{1,4}[ \t]*\|[ \t]*[A-ZÀ-Ú]{2,}")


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


class ReviewDecision(StrEnum):
    """Deterministic review routing decision after validation."""

    AUTO_APPROVED = "auto_approved"
    PENDING_REVIEW = "pending_review"
    REJECTED = "rejected"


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


class ConfidenceThresholds(BaseModel):
    """Runtime review routing thresholds (initial conservative guard pending M1 calibration)."""

    min_confidence: float = Field(default=0.85, ge=0.0, le=1.0)
    critical_fields: tuple[str, ...] = ("tipo_ato", "orgao", "concurso_ref", "cargo", "pessoas")


class ValidationResult(BaseModel):
    """Outcome of deterministic validation and conservative review-routing checks."""

    decision: ReviewDecision
    reasons: list[str] = Field(default_factory=list)
    estimated_candidate_count: int | None = None


def _collapse_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def normalize_person_name(name: str, *, strip_particles: bool = True) -> str:
    """Normalize a Brazilian candidate name for homonym matching without losing order."""
    decomposed = unicodedata.normalize("NFD", name)
    ascii_upper = "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn").upper()
    tokens = re.sub(r"[^A-Z0-9 ]+", " ", ascii_upper).split()
    if strip_particles:
        tokens = [tok for tok in tokens if tok not in _PARTICLES]
    return " ".join(tokens)


def _normalized_track_candidate_base(
    nome: str,
    *,
    concurso_ref: str,
    track_key: str,
) -> str:
    norm_name = normalize_person_name(nome)
    norm_contest = normalize_person_name(concurso_ref, strip_particles=False)
    norm_track = "|".join(
        normalize_person_name(part, strip_particles=False) for part in track_key.split("|")
    )
    return f"{norm_name}|{norm_contest}|{norm_track}"


def build_track_candidate_name_key(
    nome: str,
    *,
    concurso_ref: str,
    track_key: str,
) -> str:
    """Build SHA-256 hash of candidate normalized name scoped to one isolated track (zero PII)."""
    raw = _normalized_track_candidate_base(nome, concurso_ref=concurso_ref, track_key=track_key)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def build_candidate_entity_key(
    nome: str,
    *,
    concurso_ref: str,
    track_key: str,
    classificacao: int | None,
) -> str:
    """Build composite homonym-safe entity key: name + contest + track + rank."""
    base = _normalized_track_candidate_base(nome, concurso_ref=concurso_ref, track_key=track_key)
    rank_part = str(classificacao) if classificacao is not None else "UNRANKED"
    raw = f"{base}|{rank_part}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def compute_extraction_cache_key(
    act_text: str,
    publication_date: date,
    schema_version: str,
    prompt_version: str,
    model_key: str,
    *,
    prompt_digest: str = "",
) -> str:
    """Compute SHA-256 cache key preventing duplicate LLM calls across retries/replays."""
    normalized_body = _collapse_ws(act_text)
    payload = "|".join(
        [
            normalized_body,
            publication_date.isoformat(),
            schema_version,
            prompt_version,
            model_key,
            prompt_digest,
        ]
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def estimate_candidate_count(raw_text: str) -> int | None:
    """Estimate structured candidate rows in numbered lists or pipe-delimited tables."""
    numbered_hits = len(_NUMBERED_LINE_RE.findall(raw_text))
    table_hits = len(_PIPE_TABLE_ROW_RE.findall(raw_text))
    best = max(numbered_hits, table_hits)
    return best if best >= 2 else None


def validate_extraction(
    raw_text: str,
    extraction: ActExtraction,
    thresholds: ConfidenceThresholds | None = None,
) -> ValidationResult:
    """Apply conservative ADR-004 review routing rules to a structured extraction."""
    cfg = thresholds or ConfidenceThresholds()
    reasons: list[str] = []

    if extraction.tipo_ato not in {ActType.NOMEACAO, ActType.CONVOCACAO}:
        reasons.append(f"mandatory_review:{extraction.tipo_ato.value}")

    if not (extraction.concurso_ref and extraction.concurso_ref.strip()):
        reasons.append("missing:concurso_ref")

    norm_raw = _collapse_ws(raw_text).lower()
    norm_excerpt = _collapse_ws(extraction.trecho_fonte).lower()
    if norm_excerpt not in norm_raw:
        reasons.append("ungrounded:trecho_fonte")

    estimated = estimate_candidate_count(raw_text)
    if (
        estimated is not None
        and extraction.tipo_ato in {ActType.NOMEACAO, ActType.CONVOCACAO}
        and len(extraction.pessoas) < estimated
    ):
        reasons.append("count_mismatch:numbered_candidates")

    for field_name in cfg.critical_fields:
        score = extraction.confianca.get(field_name)
        if score is None:
            reasons.append(f"missing_confidence:{field_name}")
        elif score < cfg.min_confidence:
            reasons.append(f"low_confidence:{field_name}")

    decision = ReviewDecision.PENDING_REVIEW if reasons else ReviewDecision.AUTO_APPROVED
    return ValidationResult(
        decision=decision,
        reasons=reasons,
        estimated_candidate_count=estimated,
    )
