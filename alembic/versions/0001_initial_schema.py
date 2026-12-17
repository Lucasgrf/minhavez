"""Initial PostgreSQL 16 schema for MinhaVez M2 pipeline, queues, and outbox.

Revision ID: 0001_initial_schema
Revises: None
Create Date: 2026-12-16
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001_initial_schema"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(sa.text("CREATE EXTENSION IF NOT EXISTS pgcrypto"))

    op.create_table(
        "sources",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("adapter_key", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("adapter_key"),
    )

    op.create_table(
        "editions",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("source_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("section", sa.Text(), nullable=False),
        sa.Column("publication_date", sa.Date(), nullable=False),
        sa.Column("official_url", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("content_hash", sa.Text(), nullable=False),
        sa.Column("original_object_key", sa.Text(), nullable=False),
        sa.Column("ingestion_status", sa.Text(), server_default=sa.text("'new'"), nullable=False),
        sa.Column("article_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "ingestion_status IN ('new', 'processing', 'completed', 'retryable_failure', 'terminal_failure')",
            name="ck_editions_ingestion_status",
        ),
        sa.ForeignKeyConstraint(["source_id"], ["sources.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "source_id",
            "section",
            "publication_date",
            "content_hash",
            name="uq_editions_source_section_date_hash",
        ),
    )
    op.create_index("ix_editions_source_id", "editions", ["source_id"])
    op.create_index(
        "ix_editions_incomplete_pub_date",
        "editions",
        ["publication_date"],
        postgresql_where=sa.text("ingestion_status <> 'completed'"),
    )

    op.create_table(
        "acts",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("edition_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("stable_key", sa.Text(), nullable=False),
        sa.Column("article_id", sa.Text(), nullable=False),
        sa.Column("act_hint", sa.Text(), nullable=False),
        sa.Column("official_url", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("source_excerpt", sa.Text(), nullable=False),
        sa.Column("normalized_text", sa.Text(), nullable=False),
        sa.Column(
            "extraction_status",
            sa.Text(),
            server_default=sa.text("'not_started'"),
            nullable=False,
        ),
        sa.Column(
            "quality_decision",
            sa.Text(),
            server_default=sa.text("'pending_review'"),
            nullable=False,
        ),
        sa.Column(
            "domain_effect",
            sa.Text(),
            server_default=sa.text("'not_applied'"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "extraction_status IN ('not_started', 'completed', 'schema_invalid', 'provider_failure')",
            name="ck_acts_extraction_status",
        ),
        sa.CheckConstraint(
            "quality_decision IN ('auto_approved', 'pending_review', 'reviewer_approved', 'rejected')",
            name="ck_acts_quality_decision",
        ),
        sa.CheckConstraint(
            "domain_effect IN ('not_applied', 'applied', 'reverted_or_superseded')",
            name="ck_acts_domain_effect",
        ),
        sa.ForeignKeyConstraint(["edition_id"], ["editions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("edition_id", "stable_key", name="uq_acts_edition_stable_key"),
    )
    op.create_index("ix_acts_edition_id", "acts", ["edition_id"])
    op.create_index(
        "ix_acts_pending_review",
        "acts",
        ["created_at"],
        postgresql_where=sa.text("quality_decision = 'pending_review'"),
    )

    op.create_table(
        "extractions",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("seq", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("act_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("cache_key", sa.Text(), nullable=True),
        sa.Column("schema_version", sa.Text(), nullable=False),
        sa.Column("prompt_version", sa.Text(), nullable=False),
        sa.Column("model_key", sa.Text(), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("field_confidence", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "validation_reasons",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("input_tokens", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("output_tokens", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("cached_tokens", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "cost_usd",
            sa.Numeric(precision=12, scale=6),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column("latency_ms", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("trace_id", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "payload IS NULL OR jsonb_typeof(payload) = 'object'", name="ck_ext_jsonb"
        ),
        sa.CheckConstraint(
            "field_confidence IS NULL OR jsonb_typeof(field_confidence) = 'object'",
            name="ck_ext_conf_jsonb",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(validation_reasons) = 'array'",
            name="ck_ext_reasons_jsonb",
        ),
        sa.ForeignKeyConstraint(["act_id"], ["acts.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_extractions_act_id_created", "extractions", ["act_id", "created_at", "seq"])
    op.create_index("ix_extractions_cache_key", "extractions", ["cache_key"])
    op.create_index(
        "ux_extractions_cache_key_standalone",
        "extractions",
        ["cache_key"],
        unique=True,
        postgresql_where=sa.text("act_id IS NULL AND cache_key IS NOT NULL"),
    )

    op.create_table(
        "users",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("email", sa.Text(), nullable=False),
        sa.Column("role", sa.Text(), server_default=sa.text("'user'"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("role IN ('user', 'reviewer', 'admin')", name="ck_users_role"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ux_users_active_email_lower",
        "users",
        [sa.text("lower(email)")],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )

    op.create_table(
        "reviews",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("act_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("reviewer_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("decision", sa.Text(), nullable=False),
        sa.Column("correction", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column(
            "golden_set_candidate",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("decision IN ('approved', 'rejected')", name="ck_reviews_decision"),
        sa.CheckConstraint(
            "correction IS NULL OR jsonb_typeof(correction) = 'object'",
            name="ck_reviews_correction_jsonb",
        ),
        sa.ForeignKeyConstraint(["act_id"], ["acts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["reviewer_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_reviews_act_id", "reviews", ["act_id"])
    op.create_index("ix_reviews_reviewer_id", "reviews", ["reviewer_id"])

    op.create_table(
        "contests",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("contest_key", sa.Text(), nullable=False),
        sa.Column("organization", sa.Text(), nullable=False),
        sa.Column("reference", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("contest_key"),
    )

    op.create_table(
        "tracks",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("contest_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("identity_key", sa.Text(), nullable=False),
        sa.Column("track_slug", sa.Text(), nullable=False),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("specialty", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("locality", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("vacancy_type", sa.Text(), nullable=False),
        sa.Column("last_called_rank", sa.Integer(), nullable=True),
        sa.Column("total_appointed", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("total_summoned", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "vacancy_type IN ('ampla', 'PcD', 'cotas')", name="ck_tracks_vacancy_type"
        ),
        sa.ForeignKeyConstraint(["contest_id"], ["contests.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("identity_key"),
        sa.UniqueConstraint("track_slug"),
    )
    op.create_index("ix_tracks_contest_id", "tracks", ["contest_id"])

    op.create_table(
        "queue_entries",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("seq", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("track_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_act_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("reverses_entry_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("candidate_entity_key", sa.Text(), nullable=False),
        sa.Column("candidate_name_hash", sa.Text(), nullable=True),
        sa.Column("rank", sa.Integer(), nullable=True),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("rank IS NULL OR rank >= 1", name="ck_queue_entries_rank_pos"),
        sa.CheckConstraint(
            "state IN ('appointed', 'summoned', 'withdrawn', 'reverted', 'rectified')",
            name="ck_queue_entries_state",
        ),
        sa.ForeignKeyConstraint(["reverses_entry_id"], ["queue_entries.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["source_act_id"], ["acts.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["track_id"], ["tracks.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_queue_entries_reverses_entry_id", "queue_entries", ["reverses_entry_id"])
    op.create_index("ix_queue_entries_source_act_id", "queue_entries", ["source_act_id"])
    op.create_index("ix_queue_entries_track_seq", "queue_entries", ["track_id", "seq"])

    op.create_table(
        "outbox_events",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("idempotency_key", sa.Text(), nullable=False),
        sa.Column("event_type", sa.Text(), nullable=False),
        sa.Column("track_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("act_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "delivery_status", sa.Text(), server_default=sa.text("'pending'"), nullable=False
        ),
        sa.Column("attempt_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "next_attempt_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "delivery_status IN ('pending', 'processed', 'failed', 'needs_reconciliation')",
            name="ck_outbox_delivery_status",
        ),
        sa.CheckConstraint(
            "event_type IN ('notification_alert', 'isr_revalidation')",
            name="ck_outbox_event_type",
        ),
        sa.CheckConstraint("jsonb_typeof(payload) = 'object'", name="ck_outbox_payload_jsonb"),
        sa.ForeignKeyConstraint(["act_id"], ["acts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["track_id"], ["tracks.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("idempotency_key"),
    )
    op.create_index("ix_outbox_events_act_id", "outbox_events", ["act_id"])
    op.create_index("ix_outbox_events_track_id", "outbox_events", ["track_id"])
    op.create_index("ix_outbox_events_user_id", "outbox_events", ["user_id"])
    op.create_index(
        "ix_outbox_pending_dispatch",
        "outbox_events",
        ["next_attempt_at"],
        postgresql_where=sa.text("delivery_status IN ('pending', 'failed')"),
    )

    op.create_table(
        "subscriptions",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("track_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("rank", sa.Integer(), nullable=False),
        sa.Column(
            "approaching_threshold", sa.Integer(), server_default=sa.text("5"), nullable=False
        ),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("approaching_threshold >= 0", name="ck_subscriptions_threshold"),
        sa.CheckConstraint("rank >= 1", name="ck_subscriptions_rank_pos"),
        sa.ForeignKeyConstraint(["track_id"], ["tracks.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "track_id", "rank", name="uq_subscriptions_user_track_rank"),
    )
    op.create_index("ix_subscriptions_track_active", "subscriptions", ["track_id", "is_active"])
    op.create_index("ix_subscriptions_user_id", "subscriptions", ["user_id"])

    op.create_table(
        "notifications",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("idempotency_key", sa.Text(), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("act_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("channel", sa.Text(), server_default=sa.text("'email'"), nullable=False),
        sa.Column("alert_type", sa.Text(), nullable=False),
        sa.Column(
            "delivery_status", sa.Text(), server_default=sa.text("'pending'"), nullable=False
        ),
        sa.Column("provider_message_id", sa.Text(), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "delivery_status IN ('pending', 'processed', 'failed', 'needs_reconciliation')",
            name="ck_notifications_status",
        ),
        sa.ForeignKeyConstraint(["act_id"], ["acts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("idempotency_key"),
    )
    op.create_index("ix_notifications_act_id", "notifications", ["act_id"])
    op.create_index("ix_notifications_user_id", "notifications", ["user_id"])

    op.create_table(
        "pipeline_runs",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("edition_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("correlation_id", sa.Text(), nullable=False),
        sa.Column("stage", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column(
            "metadata_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("jsonb_typeof(metadata_json) = 'object'", name="ck_pipeline_runs_jsonb"),
        sa.CheckConstraint(
            "status IN ('started', 'completed', 'retryable_failure', 'terminal_failure')",
            name="ck_pipeline_runs_status",
        ),
        sa.ForeignKeyConstraint(["edition_id"], ["editions.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_pipeline_runs_correlation_id", "pipeline_runs", ["correlation_id"])
    op.create_index("ix_pipeline_runs_edition_id", "pipeline_runs", ["edition_id"])


def downgrade() -> None:
    op.drop_table("pipeline_runs")
    op.drop_table("notifications")
    op.drop_table("subscriptions")
    op.drop_table("outbox_events")
    op.drop_table("queue_entries")
    op.drop_table("tracks")
    op.drop_table("contests")
    op.drop_table("reviews")
    op.drop_table("users")
    op.drop_table("extractions")
    op.drop_table("acts")
    op.drop_table("editions")
    op.drop_table("sources")
