"""Clean Architecture ports and pure object-key helper for gazette sources, storage, and LLM."""

from __future__ import annotations

import re
from datetime import date
from types import TracebackType
from typing import Protocol, Self

from pydantic import BaseModel, Field

from minhavez.domain.extraction import ActExtraction
from minhavez.domain.models import (
    EditionMetadata,
    GazetteSection,
    RawEditionArtifact,
    RawGazetteArticle,
)
from minhavez.domain.queue import (
    DomainEffect,
    OutboxEventSpec,
    QualityDecision,
    QueueMovement,
    SubscriberTarget,
    TrackAggregate,
    TrackIdentity,
)

_SAFE_KEY_CHARS_RE = re.compile(r"[^A-Za-z0-9._-]+")


def build_edition_object_key(
    source_key: str,
    section: GazetteSection,
    publication_date: date,
    content_hash: str,
    filename: str,
) -> str:
    """Build a deterministic, traversal-safe object key for a raw edition artifact."""
    safe_source = _SAFE_KEY_CHARS_RE.sub("_", source_key).strip(".") or "source"
    leaf_name = filename.replace("\\", "/").rsplit("/", maxsplit=1)[-1]
    safe_file = _SAFE_KEY_CHARS_RE.sub("_", leaf_name).lstrip(".") or "edition.zip"
    return (
        f"{safe_source}/{publication_date.year:04d}/{publication_date.month:02d}/"
        f"{publication_date.day:02d}/{section.value}/{content_hash[:16]}_{safe_file}"
    )


class LlmInvocationResult(BaseModel):
    """Structured result emitted by an LlmExtractorPort call."""

    model_key: str
    prompt_version: str
    schema_version: str
    extraction: ActExtraction | None = None
    raw_json_text: str = ""
    error: str | None = None
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    cached_tokens: int = Field(default=0, ge=0)
    cost_usd: float = Field(default=0.0, ge=0.0)
    latency_ms: int = Field(default=0, ge=0)
    cache_hit: bool = False


class GazetteSourcePort(Protocol):
    """Port implemented by Official Gazette source collectors (INLABS, future DOE/QD)."""

    @property
    def adapter_key(self) -> str:
        """Stable identifier for the source adapter (e.g. 'dou_inlabs')."""
        ...

    def fetch_edition(
        self,
        publication_date: date,
        section: GazetteSection = GazetteSection.DO2,
    ) -> RawEditionArtifact | None:
        """Fetch raw edition bundle, returning None when no edition was published that day."""
        ...


class EditionParserPort(Protocol):
    """Port implemented by raw edition bundle parsers (e.g. INLABS XML ZIP parser)."""

    def parse_zip_bytes(
        self,
        zip_bytes: bytes,
        section: GazetteSection,
        publication_date: date,
    ) -> list[RawGazetteArticle]:
        """Extract RawGazetteArticle records from a raw edition bundle."""
        ...


class ObjectStoragePort(Protocol):
    """Port implemented by private durable storage for raw gazette originals."""

    def put_if_absent(
        self,
        object_key: str,
        data: bytes,
        metadata: EditionMetadata,
    ) -> bool:
        """Persist raw bytes idempotently. Returns True if newly written, False if already present."""
        ...

    def get_bytes(self, object_key: str) -> bytes:
        """Retrieve raw bytes for an archived artifact."""
        ...

    def exists(self, object_key: str) -> bool:
        """Return True if an artifact already exists at object_key."""
        ...


class LlmExtractorPort(Protocol):
    """Port implemented by structured-output LLM extraction adapters (e.g. Google Gemini)."""

    def extract_act(
        self,
        *,
        act_text: str,
        publication_date: date,
        model_key: str,
        system_prompt: str,
        prompt_version: str,
        schema_version: str,
    ) -> LlmInvocationResult:
        """Run structured extraction for one act segment without side effects."""
        ...


class ExtractionCachePort(Protocol):
    """Port for SHA-256 hash-keyed LLM extraction caching."""

    def get(self, cache_key: str) -> LlmInvocationResult | None:
        """Return a cached valid extraction result if present."""
        ...

    def put(self, cache_key: str, result: LlmInvocationResult) -> None:
        """Persist a valid extraction result under `cache_key`."""
        ...


class PersistedActRecord(BaseModel):
    """Hydrated approved/pending act record loaded inside a repository transaction."""

    act_id: str
    edition_id: str
    publication_date: date
    official_url: str
    quality_decision: QualityDecision
    domain_effect: DomainEffect
    extraction: ActExtraction | None = None


class PersistedTrackRecord(BaseModel):
    """Hydrated isolated queue track loaded under a row-level lock."""

    track_id: str
    track_slug: str
    identity_key: str
    last_called_rank: int | None = None
    total_appointed: int = 0
    total_summoned: int = 0


class ApplyActResult(BaseModel):
    """Outcome summary after attempting transactional application of an approved act."""

    act_id: str
    track_id: str | None = None
    track_ids: list[str] = Field(default_factory=list)
    already_applied: bool = False
    movements_written: int = 0
    outbox_events_written: int = 0
    last_called_rank: int | None = None


class PipelineUnitOfWorkPort(Protocol):
    """Transactional persistence boundary isolating PostgreSQL & row locks from application logic."""

    def __enter__(self) -> Self: ...

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None: ...

    def get_act_for_application(self, act_id: str) -> PersistedActRecord | None:
        """Load the act and its latest valid extraction within the active transaction."""
        ...

    def acquire_track_lock(self, identity: TrackIdentity) -> PersistedTrackRecord:
        """Get-or-create the isolated track and lock its row (SELECT ... FOR UPDATE)."""
        ...

    def list_track_movements(self, track_id: str) -> list[QueueMovement]:
        """Return ordered append-only movements for `track_id` inside the transaction."""
        ...

    def append_queue_movement(self, track_id: str, movement: QueueMovement) -> QueueMovement:
        """Persist one immutable queue movement and return it with assigned DB `movement_id`."""
        ...

    def update_track_aggregate(self, track_id: str, aggregate: TrackAggregate) -> None:
        """Update materialized rank counters on the locked track row."""
        ...

    def list_active_subscribers(self, track_id: str) -> list[SubscriberTarget]:
        """Return opaque zero-PII subscriber rank targets on `track_id`."""
        ...

    def enqueue_outbox_events(self, events: list[OutboxEventSpec]) -> int:
        """Insert idempotent outbox events cleanly (ignoring already-enqueued idempotency keys)."""
        ...

    def mark_act_domain_effect(self, act_id: str, effect: DomainEffect) -> None:
        """Mark the act's domain effect state before committing."""
        ...

    def commit(self) -> None: ...

    def rollback(self) -> None: ...
