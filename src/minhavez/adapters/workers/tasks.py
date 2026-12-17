"""Celery asynchronous pipeline tasks passing only opaque IDs and zero PII."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from zoneinfo import ZoneInfo

from celery import Task

from minhavez.adapters.workers.celery_app import celery_app
from minhavez.adapters.workers.runtime import (
    build_outbox_dispatcher_from_env,
    build_pipeline_service_from_env,
)
from minhavez.domain.errors import SourceUnavailableError
from minhavez.domain.models import GazetteSection
from minhavez.domain.queue import QualityDecision

_BRT = ZoneInfo("America/Sao_Paulo")


@celery_app.task(name="minhavez.ingest_daily_edition", bind=True, max_retries=3)
def ingest_daily_edition(
    self: Task,
    *,
    publication_date: str | None = None,
    section: str = "DO2",
    correlation_id: str | None = None,
) -> dict[str, object]:
    """Fetch one DOU edition, persist checkpoints, and fan out `extract_persisted_act` tasks."""
    target_date = (
        date.fromisoformat(publication_date) if publication_date else datetime.now(_BRT).date()
    )
    corr = correlation_id or uuid.uuid4().hex
    service = build_pipeline_service_from_env(include_source=True, include_llm=False)

    try:
        res = service.ingest_date(target_date, GazetteSection(section), correlation_id=corr)
    except SourceUnavailableError as exc:
        countdown = 60 * (2**self.request.retries)
        raise self.retry(exc=exc, countdown=countdown) from None

    for act_id in res.act_ids_pending_extraction:
        extract_persisted_act.delay(act_id=act_id, correlation_id=corr)

    return {
        "published": res.published,
        "edition_id": res.edition_id,
        "acts_enqueued": len(res.act_ids_pending_extraction),
        "correlation_id": corr,
    }


@celery_app.task(name="minhavez.extract_persisted_act", bind=True, max_retries=3)
def extract_persisted_act(
    self: Task,
    *,
    act_id: str,
    correlation_id: str,
) -> dict[str, object]:
    """Run tiered LLM extraction on one persisted act; trigger queue mutation if auto-approved."""
    service = build_pipeline_service_from_env(include_source=False, include_llm=True)
    try:
        res = service.extract_act(act_id, correlation_id=correlation_id)
    except SourceUnavailableError as exc:
        countdown = 60 * (2**self.request.retries)
        raise self.retry(exc=exc, countdown=countdown) from None

    if res.quality_decision in {
        QualityDecision.AUTO_APPROVED,
        QualityDecision.REVIEWER_APPROVED,
    }:
        apply_approved_act_task.delay(act_id=act_id, correlation_id=correlation_id)

    return {
        "act_id": res.act_id,
        "extraction_status": res.extraction_status.value,
        "quality_decision": res.quality_decision.value,
        "correlation_id": correlation_id,
    }


@celery_app.task(name="minhavez.apply_approved_act", bind=True, max_retries=3)
def apply_approved_act_task(
    self: Task,
    *,
    act_id: str,
    correlation_id: str,
) -> dict[str, object]:
    """Apply an approved act atomically to isolated PostgreSQL queue tracks & outbox."""
    del self
    service = build_pipeline_service_from_env(include_source=False, include_llm=False)
    res = service.apply_approved_act(act_id, correlation_id=correlation_id)
    if res.outbox_events_written > 0:
        dispatch_pending_outbox_task.delay(limit=50)
    return {
        "act_id": res.act_id,
        "track_ids": res.track_ids,
        "already_applied": res.already_applied,
        "movements_written": res.movements_written,
        "outbox_events_written": res.outbox_events_written,
        "correlation_id": correlation_id,
    }


@celery_app.task(name="minhavez.dispatch_pending_outbox", bind=True, max_retries=1)
def dispatch_pending_outbox_task(self: Task, *, limit: int = 50) -> dict[str, int]:
    """Dispatch pending transactional outbox email alerts and Next.js ISR revalidations."""
    del self
    dispatcher = build_outbox_dispatcher_from_env()
    try:
        res = dispatcher.dispatch_pending(limit=limit)
    finally:
        dispatcher.close()
    return {
        "claimed_count": res.claimed_count,
        "processed_count": res.processed_count,
        "failed_count": res.failed_count,
        "reconciliation_count": res.reconciliation_count,
        "suppressed_count": res.suppressed_count,
    }
