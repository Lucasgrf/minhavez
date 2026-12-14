"""Domain models for Official Gazette editions, raw articles, and v1 segmented acts."""

from __future__ import annotations

from datetime import date
from enum import StrEnum

from pydantic import BaseModel, Field


class GazetteSection(StrEnum):
    """DOU gazette section identifiers supported by INLABS."""

    DO1 = "DO1"
    DO2 = "DO2"
    DO3 = "DO3"
    DO2E = "DO2E"


class TriageDisposition(StrEnum):
    """Deterministic v1 pre-LLM triage outcomes."""

    RELEVANT = "relevant"
    IRRELEVANT = "irrelevant"
    NEEDS_LLM_TRIAGE = "needs_llm_triage"


class CandidateActHint(StrEnum):
    """Preliminary act classification hint aligned with canonical tipo_ato enum."""

    NOMEACAO = "nomeacao"
    CONVOCACAO = "convocacao"
    RETIFICACAO = "retificacao"
    TORNAR_SEM_EFEITO = "tornar_sem_efeito"
    DESISTENCIA = "desistencia"
    OUTRO = "outro"


class RawEditionArtifact(BaseModel):
    """Raw official gazette bundle fetched from a source adapter."""

    source_key: str = Field(min_length=2)
    section: GazetteSection
    publication_date: date
    official_url: str = Field(min_length=5)
    filename: str = Field(min_length=3)
    content_type: str = Field(min_length=3)
    content_hash: str = Field(min_length=64, max_length=64)
    raw_bytes: bytes = Field(min_length=1)


class EditionMetadata(BaseModel):
    """Non-binary edition archival metadata persisted alongside raw object storage."""

    source_key: str
    section: GazetteSection
    publication_date: date
    official_url: str
    object_key: str
    content_hash: str
    size_bytes: int = Field(ge=1)


class RawGazetteArticle(BaseModel):
    """Single XML/HTML article parsed from an official gazette edition."""

    article_id: str = Field(min_length=1)
    section: GazetteSection
    publication_date: date
    edition_number: str = ""
    number_page: str = ""
    art_type: str = ""
    art_category: str = ""
    identifica: str = ""
    texto_html: str = ""
    official_url: str = ""


class SegmentedAct(BaseModel):
    """Normalized personnel-act candidate produced by deterministic v1 segmentation."""

    stable_key: str = Field(min_length=16)
    article_id: str
    section: GazetteSection
    publication_date: date
    edition_number: str
    number_page: str
    art_type: str
    art_category: str
    identifica: str
    official_url: str
    normalized_text: str
    trecho_fonte: str
    disposition: TriageDisposition
    act_hint: CandidateActHint
    matched_rules: list[str]
    layout_flags: list[str]


class EditionIngestionSummary(BaseModel):
    """Zero-PII aggregate summary returned for an edition ingestion run."""

    source_key: str
    section: GazetteSection
    publication_date: date
    published: bool
    object_key: str | None = None
    content_hash: str | None = None
    already_archived: bool = False
    total_articles: int = 0
    relevant_count: int = 0
    needs_llm_triage_count: int = 0
    irrelevant_count: int = 0
    layout_flag_counts: dict[str, int] = Field(default_factory=dict)
