"""Clean Architecture ports and pure object-key helper for gazette sources, storage, and LLM."""

from __future__ import annotations

import re
from datetime import date, datetime
from types import TracebackType
from typing import Literal, Protocol, Self

from pydantic import BaseModel, Field

from minhavez.domain.extraction import ActExtraction, ValidationResult
from minhavez.domain.models import (
    CandidateActHint,
    EditionMetadata,
    GazetteSection,
    RawEditionArtifact,
    RawGazetteArticle,
    SegmentedAct,
)
from minhavez.domain.queue import (
    DomainEffect,
    ExtractionStatus,
    IngestionStatus,
    OutboxDeliveryStatus,
    OutboxEventSpec,
    OutboxEventType,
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


class PersistedActForExtraction(BaseModel):
    """Hydrated segmented act loaded from PostgreSQL for LLM extraction stage."""

    act_id: str
    edition_id: str
    section: GazetteSection = GazetteSection.DO2
    publication_date: date
    official_url: str
    normalized_text: str
    act_hint: CandidateActHint
    layout_flags: list[str] = Field(default_factory=list)
    extraction_status: ExtractionStatus
    quality_decision: QualityDecision
    stable_key: str


class EditionIngestStageResult(BaseModel):
    """Zero-PII outcome summary from ingesting one gazette edition."""

    source_key: str
    section: GazetteSection
    publication_date: date
    published: bool
    edition_id: str | None = None
    newly_persisted_edition: bool = False
    act_ids_pending_extraction: list[str] = Field(default_factory=list)
    total_segmented: int = 0
    relevant_count: int = 0
    needs_llm_triage_count: int = 0


class ExtractActStageResult(BaseModel):
    """Zero-PII outcome summary from extracting and validating one persisted act."""

    act_id: str
    already_completed: bool = False
    extraction_status: ExtractionStatus
    quality_decision: QualityDecision
    cost_usd: float = 0.0


class DailyPipelineRepositoryPort(Protocol):
    """Port for PostgreSQL edition/act checkpointing and step-level audit logging."""

    def start_pipeline_run(
        self,
        *,
        edition_id: str | None,
        correlation_id: str,
        stage: str,
        metadata_json: dict[str, object] | None = None,
    ) -> str:
        """Record start of one pipeline stage and return its opaque `run_id`."""
        ...

    def finish_pipeline_run(
        self,
        run_id: str,
        *,
        status: str,
        edition_id: str | None = None,
        error_message: str | None = None,
        metadata_json: dict[str, object] | None = None,
    ) -> None:
        """Finalize a `pipeline_runs` row merging metadata cleanly."""
        ...

    def upsert_source_and_edition(
        self,
        *,
        adapter_key: str,
        source_name: str,
        section: GazetteSection,
        publication_date: date,
        official_url: str,
        content_hash: str,
        object_key: str,
        article_count: int,
    ) -> tuple[str, bool]:
        """Idempotently persist source + edition metadata and return `(edition_id, created)`."""
        ...

    def persist_segmented_acts(self, edition_id: str, acts: list[SegmentedAct]) -> list[str]:
        """Persist `RELEVANT`/`NEEDS_LLM_TRIAGE` acts and return act IDs not yet extracted."""
        ...

    def mark_edition_ingestion_status(self, edition_id: str, status: IngestionStatus) -> None:
        """Update `editions.ingestion_status` atomically."""
        ...

    def get_act_for_extraction(self, act_id: str) -> PersistedActForExtraction | None:
        """Load one persisted act and its checkpoint state."""
        ...

    def record_extraction_and_update_act(
        self,
        *,
        act_id: str,
        cache_key: str | None,
        invocation: LlmInvocationResult,
        validation: ValidationResult | None,
        extraction_status: ExtractionStatus,
        quality_decision: QualityDecision,
    ) -> None:
        """Persist an `extractions` row and update `acts.extraction_status` & `quality_decision`."""
        ...

    def count_editions_and_acts(self) -> tuple[int, int]:
        """Return total persisted `(editions_count, acts_count)` for operational reporting."""
        ...


class OutboxEventRecord(BaseModel):
    """Persisted outbox event claimed for idempotent side-effect delivery."""

    event_id: str
    idempotency_key: str
    event_type: OutboxEventType
    track_id: str
    track_slug: str
    act_id: str
    user_id: str | None = None
    delivery_status: OutboxDeliveryStatus
    attempt_count: int = 0
    payload: dict[str, object]


class NotificationSendResult(BaseModel):
    """Outcome of attempting one transactional email send via provider."""

    outcome: Literal["sent", "retryable_error", "terminal_error", "ambiguous_timeout"]
    provider_message_id: str | None = None
    error_message: str | None = None


class OutboxBatchResult(BaseModel):
    """Zero-PII operational summary from processing a batch of outbox events."""

    claimed_count: int = 0
    processed_count: int = 0
    failed_count: int = 0
    reconciliation_count: int = 0
    suppressed_count: int = 0


class EmailSenderPort(Protocol):
    """Outbound transactional email adapter (zero-PII logging)."""

    def send_alert_email(
        self,
        *,
        recipient_email: str,
        subject: str,
        html_body: str,
        text_body: str,
        idempotency_key: str,
    ) -> NotificationSendResult:
        """Send one rank/rectification/reversal alert email."""
        ...

    def send_magic_link_email(
        self,
        *,
        recipient_email: str,
        magic_link_url: str,
    ) -> NotificationSendResult:
        """Send one passwordless login link email."""
        ...


class RevalidationPort(Protocol):
    """Outbound on-demand ISR revalidation port for public Next.js track/contest pages."""

    def revalidate_track(self, *, track_slug: str, contest_slug: str | None = None) -> None:
        """Trigger cache revalidation for a public track (and optional contest) route."""
        ...


class OutboxRepositoryPort(Protocol):
    """Persistence port for claiming outbox rows and recording delivery state."""

    def claim_pending_events(self, *, limit: int = 50) -> list[OutboxEventRecord]:
        """Claim pending or due retryable outbox events with row locking (`SKIP LOCKED`)."""
        ...

    def get_active_user_email(self, user_id: str) -> str | None:
        """Return active user's email or `None` when account has been deleted/suppressed."""
        ...

    def record_notification_sent(
        self, *, event: OutboxEventRecord, provider_message_id: str | None
    ) -> None:
        """Persist `notifications` delivery record and mark outbox event `processed`."""
        ...

    def mark_outbox_processed(self, event_id: str) -> None:
        """Mark one outbox event as cleanly processed."""
        ...

    def mark_outbox_failed(
        self, event_id: str, *, error_message: str, next_attempt_at: datetime
    ) -> None:
        """Record a retryable delivery failure and schedule exponential backoff."""
        ...

    def mark_outbox_needs_reconciliation(self, event_id: str, *, error_message: str) -> None:
        """Flag an outbox event for manual/cron reconciliation without blind resending."""
        ...
