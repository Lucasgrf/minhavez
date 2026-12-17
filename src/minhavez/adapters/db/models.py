"""PostgreSQL 16 SQLAlchemy 2 ORM schema for MinhaVez M2 persistence.

Follows PostgreSQL best practices:
- UUID primary keys with gen_random_uuid() server defaults
- TEXT (never VARCHAR/CHAR), TIMESTAMPTZ (never naive TIMESTAMP), NUMERIC(12,6)
- Separated operational/quality/domain status dimensions with CHECK constraints
- Explicit B-tree indexes on every FK column, partial indexes for hot queues, JSONB checks
- Zero candidate names in tracks, contests, queue_entries, outbox_events, or pipeline_runs
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    Numeric,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    """Declarative base for all PostgreSQL models."""


class SourceModel(Base):
    """Registered Official Gazette source (e.g. DOU/INLABS, future DOE/Querido Diario)."""

    __tablename__ = "sources"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    adapter_key: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    is_active: Mapped[bool] = mapped_column(nullable=False, server_default=text("true"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class EditionModel(Base):
    """Fetched official gazette edition archived with SHA-256 integrity."""

    __tablename__ = "editions"
    __table_args__ = (
        UniqueConstraint(
            "source_id",
            "section",
            "publication_date",
            "content_hash",
            name="uq_editions_source_section_date_hash",
        ),
        CheckConstraint(
            "ingestion_status IN ('new', 'processing', 'completed', 'retryable_failure', 'terminal_failure')",
            name="ck_editions_ingestion_status",
        ),
        Index("ix_editions_source_id", "source_id"),
        Index(
            "ix_editions_incomplete_pub_date",
            "publication_date",
            postgresql_where=text("ingestion_status <> 'completed'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    source_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("sources.id", ondelete="RESTRICT"), nullable=False
    )
    section: Mapped[str] = mapped_column(Text, nullable=False)
    publication_date: Mapped[date] = mapped_column(Date, nullable=False)
    official_url: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    content_hash: Mapped[str] = mapped_column(Text, nullable=False)
    original_object_key: Mapped[str] = mapped_column(Text, nullable=False)
    ingestion_status: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'new'")
    )
    article_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class ActModel(Base):
    """Segmented individual gazette personnel act preserving verbatim evidence excerpt."""

    __tablename__ = "acts"
    __table_args__ = (
        UniqueConstraint("edition_id", "stable_key", name="uq_acts_edition_stable_key"),
        CheckConstraint(
            "extraction_status IN ('not_started', 'completed', 'schema_invalid', 'provider_failure')",
            name="ck_acts_extraction_status",
        ),
        CheckConstraint(
            "quality_decision IN ('auto_approved', 'pending_review', 'reviewer_approved', 'rejected')",
            name="ck_acts_quality_decision",
        ),
        CheckConstraint(
            "domain_effect IN ('not_applied', 'applied', 'reverted_or_superseded')",
            name="ck_acts_domain_effect",
        ),
        CheckConstraint("version >= 1", name="ck_acts_version_positive"),
        CheckConstraint("jsonb_typeof(layout_flags) = 'array'", name="ck_acts_layout_flags_jsonb"),
        Index("ix_acts_edition_id", "edition_id"),
        Index(
            "ix_acts_pending_review",
            "created_at",
            postgresql_where=text("quality_decision = 'pending_review'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    edition_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("editions.id", ondelete="CASCADE"), nullable=False
    )
    stable_key: Mapped[str] = mapped_column(Text, nullable=False)
    article_id: Mapped[str] = mapped_column(Text, nullable=False)
    act_hint: Mapped[str] = mapped_column(Text, nullable=False)
    official_url: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    source_excerpt: Mapped[str] = mapped_column(Text, nullable=False)
    normalized_text: Mapped[str] = mapped_column(Text, nullable=False)
    layout_flags: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    extraction_status: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'not_started'")
    )
    quality_decision: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'pending_review'")
    )
    domain_effect: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'not_applied'")
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class ExtractionModel(Base):
    """Versioned LLM extraction result & deterministic validation decision."""

    __tablename__ = "extractions"
    __table_args__ = (
        CheckConstraint("payload IS NULL OR jsonb_typeof(payload) = 'object'", name="ck_ext_jsonb"),
        CheckConstraint(
            "field_confidence IS NULL OR jsonb_typeof(field_confidence) = 'object'",
            name="ck_ext_conf_jsonb",
        ),
        CheckConstraint(
            "jsonb_typeof(validation_reasons) = 'array'",
            name="ck_ext_reasons_jsonb",
        ),
        Index("ix_extractions_act_id_created", "act_id", "created_at", "seq"),
        Index("ix_extractions_cache_key", "cache_key"),
        Index(
            "ux_extractions_cache_key_standalone",
            "cache_key",
            unique=True,
            postgresql_where=text("act_id IS NULL AND cache_key IS NOT NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    seq: Mapped[int] = mapped_column(BigInteger, Identity(always=True), nullable=False)
    act_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("acts.id", ondelete="CASCADE"), nullable=True
    )
    cache_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    schema_version: Mapped[str] = mapped_column(Text, nullable=False)
    prompt_version: Mapped[str] = mapped_column(Text, nullable=False)
    model_key: Mapped[str] = mapped_column(Text, nullable=False)
    payload: Mapped[dict[str, object] | None] = mapped_column(
        JSONB(none_as_null=True), nullable=True
    )
    field_confidence: Mapped[dict[str, float] | None] = mapped_column(
        JSONB(none_as_null=True), nullable=True
    )
    validation_reasons: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    input_tokens: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    output_tokens: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    cached_tokens: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    cost_usd: Mapped[Decimal] = mapped_column(
        Numeric(12, 6), nullable=False, server_default=text("0")
    )
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    trace_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class UserModel(Base):
    """Account record retaining strictly minimal fields (zero civil full-name column)."""

    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("role IN ('user', 'reviewer', 'admin')", name="ck_users_role"),
        Index(
            "ux_users_active_email_lower",
            text("lower(email)"),
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    email: Mapped[str] = mapped_column(Text, nullable=False)
    role: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'user'"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ReviewModel(Base):
    """Human review decision and correction audit record for uncertain acts."""

    __tablename__ = "reviews"
    __table_args__ = (
        CheckConstraint("decision IN ('approved', 'rejected')", name="ck_reviews_decision"),
        CheckConstraint(
            "correction IS NULL OR jsonb_typeof(correction) = 'object'",
            name="ck_reviews_correction_jsonb",
        ),
        Index("ix_reviews_act_id", "act_id"),
        Index("ix_reviews_reviewer_id", "reviewer_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    act_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("acts.id", ondelete="CASCADE"), nullable=False
    )
    reviewer_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    decision: Mapped[str] = mapped_column(Text, nullable=False)
    correction: Mapped[dict[str, object] | None] = mapped_column(
        JSONB(none_as_null=True), nullable=True
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    golden_set_candidate: Mapped[bool] = mapped_column(nullable=False, server_default=text("false"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class ContestModel(Base):
    """Normalized civil-service exam / notice identity (zero PII)."""

    __tablename__ = "contests"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    contest_key: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    organization: Mapped[str] = mapped_column(Text, nullable=False)
    reference: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class TrackModel(Base):
    """Isolated appointment queue per (contest, role/specialty, locality, vacancy_type)."""

    __tablename__ = "tracks"
    __table_args__ = (
        CheckConstraint("vacancy_type IN ('ampla', 'PcD', 'cotas')", name="ck_tracks_vacancy_type"),
        Index("ix_tracks_contest_id", "contest_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    contest_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("contests.id", ondelete="CASCADE"), nullable=False
    )
    identity_key: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    track_slug: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    role: Mapped[str] = mapped_column(Text, nullable=False)
    specialty: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    locality: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    vacancy_type: Mapped[str] = mapped_column(Text, nullable=False)
    last_called_rank: Mapped[int | None] = mapped_column(Integer, nullable=True)
    total_appointed: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    total_summoned: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class QueueEntryModel(Base):
    """Append-only auditable queue movement storing hashed candidate identity keys only (zero PII)."""

    __tablename__ = "queue_entries"
    __table_args__ = (
        CheckConstraint(
            "state IN ('appointed', 'summoned', 'withdrawn', 'reverted', 'rectified')",
            name="ck_queue_entries_state",
        ),
        CheckConstraint("rank IS NULL OR rank >= 1", name="ck_queue_entries_rank_pos"),
        Index("ix_queue_entries_track_seq", "track_id", "seq"),
        Index("ix_queue_entries_source_act_id", "source_act_id"),
        Index("ix_queue_entries_reverses_entry_id", "reverses_entry_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    seq: Mapped[int] = mapped_column(BigInteger, Identity(always=True), nullable=False)
    track_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tracks.id", ondelete="CASCADE"), nullable=False
    )
    source_act_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("acts.id", ondelete="RESTRICT"), nullable=False
    )
    reverses_entry_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("queue_entries.id", ondelete="RESTRICT"), nullable=True
    )
    candidate_entity_key: Mapped[str] = mapped_column(Text, nullable=False)
    candidate_name_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    rank: Mapped[int | None] = mapped_column(Integer, nullable=True)
    state: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class OutboxEventModel(Base):
    """Transactional outbox for idempotent user alerts and Next.js ISR revalidation."""

    __tablename__ = "outbox_events"
    __table_args__ = (
        CheckConstraint(
            "event_type IN ('notification_alert', 'isr_revalidation')",
            name="ck_outbox_event_type",
        ),
        CheckConstraint(
            "delivery_status IN ('pending', 'processed', 'failed', 'needs_reconciliation')",
            name="ck_outbox_delivery_status",
        ),
        CheckConstraint("jsonb_typeof(payload) = 'object'", name="ck_outbox_payload_jsonb"),
        Index("ix_outbox_events_track_id", "track_id"),
        Index("ix_outbox_events_act_id", "act_id"),
        Index("ix_outbox_events_user_id", "user_id"),
        Index(
            "ix_outbox_pending_dispatch",
            "next_attempt_at",
            postgresql_where=text("delivery_status IN ('pending', 'failed')"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    idempotency_key: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    event_type: Mapped[str] = mapped_column(Text, nullable=False)
    track_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tracks.id", ondelete="CASCADE"), nullable=False
    )
    act_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("acts.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=True
    )
    delivery_status: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'pending'")
    )
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    next_attempt_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    payload: Mapped[dict[str, object]] = mapped_column(JSONB, nullable=False)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class SubscriptionModel(Base):
    """Subscriber rank watch on one isolated queue track."""

    __tablename__ = "subscriptions"
    __table_args__ = (
        UniqueConstraint("user_id", "track_id", "rank", name="uq_subscriptions_user_track_rank"),
        CheckConstraint("rank >= 1", name="ck_subscriptions_rank_pos"),
        CheckConstraint("approaching_threshold >= 0", name="ck_subscriptions_threshold"),
        Index("ix_subscriptions_user_id", "user_id"),
        Index("ix_subscriptions_track_active", "track_id", "is_active"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    track_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tracks.id", ondelete="CASCADE"), nullable=False
    )
    rank: Mapped[int] = mapped_column(Integer, nullable=False)
    approaching_threshold: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("5")
    )
    is_active: Mapped[bool] = mapped_column(nullable=False, server_default=text("true"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class NotificationModel(Base):
    """Notification delivery ledger linking user, act, and external provider ID."""

    __tablename__ = "notifications"
    __table_args__ = (
        CheckConstraint(
            "delivery_status IN ('pending', 'processed', 'failed', 'needs_reconciliation')",
            name="ck_notifications_status",
        ),
        Index("ix_notifications_user_id", "user_id"),
        Index("ix_notifications_act_id", "act_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    idempotency_key: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    act_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("acts.id", ondelete="CASCADE"), nullable=False
    )
    channel: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'email'"))
    alert_type: Mapped[str] = mapped_column(Text, nullable=False)
    delivery_status: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'pending'")
    )
    provider_message_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class PipelineRunModel(Base):
    """Step-level pipeline checkpoint and execution/error audit log (zero PII)."""

    __tablename__ = "pipeline_runs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('started', 'completed', 'retryable_failure', 'terminal_failure')",
            name="ck_pipeline_runs_status",
        ),
        CheckConstraint("jsonb_typeof(metadata_json) = 'object'", name="ck_pipeline_runs_jsonb"),
        Index("ix_pipeline_runs_edition_id", "edition_id"),
        Index("ix_pipeline_runs_correlation_id", "correlation_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    edition_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("editions.id", ondelete="SET NULL"), nullable=True
    )
    correlation_id: Mapped[str] = mapped_column(Text, nullable=False)
    stage: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    metadata_json: Mapped[dict[str, object]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class MagicLinkTokenModel(Base):
    """Single-use hashed Magic Link token for passwordless end-user authentication."""

    __tablename__ = "magic_link_tokens"
    __table_args__ = (
        UniqueConstraint("token_hash", name="uq_magic_link_tokens_token_hash"),
        Index("ix_magic_link_tokens_user_id", "user_id"),
        Index("ix_magic_link_tokens_expires_at", "expires_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    token_hash: Mapped[str] = mapped_column(Text, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
