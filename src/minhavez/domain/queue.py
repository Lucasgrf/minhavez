"""Pure domain queue state machine, track identity, and zero-PII outbox specification.

Zero imports of SQLAlchemy, Alembic, FastAPI, Celery, Redis, filesystem, or network SDKs.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from datetime import date, datetime
from enum import StrEnum

from pydantic import BaseModel, Field

from minhavez.domain.extraction import ActType, VacancyType


class IngestionStatus(StrEnum):
    """Operational edition ingestion lifecycle state."""

    NEW = "new"
    PROCESSING = "processing"
    COMPLETED = "completed"
    RETRYABLE_FAILURE = "retryable_failure"
    TERMINAL_FAILURE = "terminal_failure"


class ExtractionStatus(StrEnum):
    """Structured extraction execution status per act."""

    NOT_STARTED = "not_started"
    COMPLETED = "completed"
    SCHEMA_INVALID = "schema_invalid"
    PROVIDER_FAILURE = "provider_failure"


class QualityDecision(StrEnum):
    """Human/automated quality approval status gating queue mutations."""

    AUTO_APPROVED = "auto_approved"
    PENDING_REVIEW = "pending_review"
    REVIEWER_APPROVED = "reviewer_approved"
    REJECTED = "rejected"


class DomainEffect(StrEnum):
    """Domain side-effect application state for an extracted act."""

    NOT_APPLIED = "not_applied"
    APPLIED = "applied"
    REVERTED_OR_SUPERSEDED = "reverted_or_superseded"


class QueueEntryState(StrEnum):
    """Append-only candidate movement state within an isolated queue track."""

    APPOINTED = "appointed"
    SUMMONED = "summoned"
    WITHDRAWN = "withdrawn"
    REVERTED = "reverted"
    RECTIFIED = "rectified"


class OutboxEventType(StrEnum):
    """Supported transactional outbox event types."""

    NOTIFICATION_ALERT = "notification_alert"
    ISR_REVALIDATION = "isr_revalidation"


class OutboxDeliveryStatus(StrEnum):
    """External side-effect dispatch state in the transactional outbox."""

    PENDING = "pending"
    PROCESSED = "processed"
    FAILED = "failed"
    NEEDS_RECONCILIATION = "needs_reconciliation"


class AlertType(StrEnum):
    """Subscriber notification alert categories (zero-PII allowlist)."""

    RANK_REACHED = "rank_reached"
    RANK_APPROACHING = "rank_approaching"
    RECTIFICATION = "rectification"
    REVERSAL = "reversal"


class TrackIdentity(BaseModel):
    """Normalized identity keys defining an isolated queue track."""

    organization: str
    concurso_ref: str
    role: str
    specialty: str = ""
    locality: str = ""
    vacancy_type: VacancyType


class QueueMovement(BaseModel):
    """One immutable append-only queue movement linked to an approved official act."""

    movement_id: str
    source_act_id: str
    candidate_entity_key: str
    candidate_name_hash: str | None = None
    rank: int | None = Field(default=None, ge=1)
    state: QueueEntryState
    reverses_entry_id: str | None = None
    created_at: datetime | None = None


class TrackAggregate(BaseModel):
    """Derived aggregate queue state computed by replaying active movements."""

    last_called_rank: int | None = None
    total_appointed: int = 0
    total_summoned: int = 0
    active_entry_ids: tuple[str, ...] = ()


class SubscriberTarget(BaseModel):
    """Opaque subscriber target used to compute outbox notification events without PII."""

    user_id: str
    track_id: str
    rank: int = Field(ge=1)
    approaching_threshold: int = Field(default=5, ge=0)
    is_active: bool = True


class OutboxEventSpec(BaseModel):
    """Zero-PII transactional outbox event descriptor to persist atomically with queue mutations."""

    event_type: OutboxEventType
    idempotency_key: str
    track_id: str
    act_id: str
    user_id: str | None = None
    alert_type: AlertType | None = None
    payload: dict[str, object]


_NON_SLUG_RE = re.compile(r"[^a-z0-9]+")


def normalize_track_slug(value: str) -> str:
    """Convert arbitrary Brazilian Portuguese label into a clean ASCII URL/key slug."""
    decomposed = unicodedata.normalize("NFD", value)
    ascii_lower = "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn").lower()
    return _NON_SLUG_RE.sub("-", ascii_lower).strip("-")


def build_track_identity_key(identity: TrackIdentity) -> str:
    """Build deterministic track isolation key: org|contest|role|specialty|locality|vacancy."""
    parts = [
        normalize_track_slug(identity.organization) or "org",
        normalize_track_slug(identity.concurso_ref) or "concurso",
        normalize_track_slug(identity.role) or "cargo",
        normalize_track_slug(identity.specialty),
        normalize_track_slug(identity.locality),
        identity.vacancy_type.value,
    ]
    return "|".join(parts)


def compute_track_aggregate(movements: Sequence[QueueMovement]) -> TrackAggregate:
    """Replay append-only queue movements without erasing history to derive current track state."""
    superseded_ids = {
        m.reverses_entry_id
        for m in movements
        if m.state in {QueueEntryState.REVERTED, QueueEntryState.RECTIFIED} and m.reverses_entry_id
    }
    state_by_id = {m.movement_id: m.state for m in movements}

    last_called: int | None = None
    appointed = 0
    summoned = 0
    active_ids: list[str] = []

    for movement in movements:
        if movement.state == QueueEntryState.REVERTED:
            continue
        if movement.movement_id in superseded_ids:
            continue

        active_ids.append(movement.movement_id)
        effective_state = movement.state
        if movement.state == QueueEntryState.RECTIFIED:
            prior_state = (
                state_by_id.get(movement.reverses_entry_id, QueueEntryState.APPOINTED)
                if movement.reverses_entry_id
                else QueueEntryState.APPOINTED
            )
            effective_state = (
                QueueEntryState.SUMMONED
                if prior_state == QueueEntryState.SUMMONED
                else QueueEntryState.APPOINTED
            )

        if effective_state == QueueEntryState.APPOINTED:
            appointed += 1
        elif effective_state == QueueEntryState.SUMMONED:
            summoned += 1
        else:
            continue

        if movement.rank is not None:
            last_called = movement.rank if last_called is None else max(last_called, movement.rank)

    return TrackAggregate(
        last_called_rank=last_called,
        total_appointed=appointed,
        total_summoned=summoned,
        active_entry_ids=tuple(active_ids),
    )


def compute_outbox_events_for_act(
    *,
    track_id: str,
    track_slug: str,
    act_id: str,
    act_type: ActType,
    publication_date: date,
    official_url: str,
    affected_ranks: set[int],
    last_called_rank: int | None,
    subscribers: Sequence[SubscriberTarget],
) -> list[OutboxEventSpec]:
    """Compute idempotent, zero-PII ISR revalidation and alert outbox events for one act."""
    events: dict[str, OutboxEventSpec] = {}
    isr_key = f"isr:{track_id}:{act_id}"
    events[isr_key] = OutboxEventSpec(
        event_type=OutboxEventType.ISR_REVALIDATION,
        idempotency_key=isr_key,
        track_id=track_id,
        act_id=act_id,
        payload={
            "track_id": track_id,
            "track_slug": track_slug,
            "act_id": act_id,
            "act_type": act_type.value,
            "publication_date": publication_date.isoformat(),
            "official_url": official_url,
            "last_called_rank": last_called_rank,
        },
    )

    for sub in subscribers:
        if not sub.is_active or sub.track_id != track_id:
            continue

        alert_type = _classify_subscriber_alert(
            act_type=act_type,
            sub=sub,
            affected_ranks=affected_ranks,
            last_called_rank=last_called_rank,
        )
        if alert_type is None:
            continue

        alert_key = f"alert:{sub.user_id}:{act_id}:email:{alert_type.value}"
        positions_away = None if last_called_rank is None else sub.rank - last_called_rank
        events[alert_key] = OutboxEventSpec(
            event_type=OutboxEventType.NOTIFICATION_ALERT,
            idempotency_key=alert_key,
            track_id=track_id,
            act_id=act_id,
            user_id=sub.user_id,
            alert_type=alert_type,
            payload={
                "track_id": track_id,
                "track_slug": track_slug,
                "act_id": act_id,
                "act_type": act_type.value,
                "alert_type": alert_type.value,
                "publication_date": publication_date.isoformat(),
                "official_url": official_url,
                "subscriber_rank": sub.rank,
                "last_called_rank": last_called_rank,
                "positions_away": positions_away,
            },
        )

    return [events[k] for k in sorted(events)]


def _classify_subscriber_alert(
    *,
    act_type: ActType,
    sub: SubscriberTarget,
    affected_ranks: set[int],
    last_called_rank: int | None,
) -> AlertType | None:
    if act_type == ActType.RETIFICACAO:
        return AlertType.RECTIFICATION

    if act_type == ActType.TORNAR_SEM_EFEITO:
        near_next = (
            last_called_rank is not None
            and 0 < (sub.rank - last_called_rank) <= sub.approaching_threshold
        ) or (last_called_rank is None and sub.rank <= max(1, sub.approaching_threshold))
        if sub.rank in affected_ranks or near_next:
            return AlertType.REVERSAL
        return None

    if act_type in {ActType.NOMEACAO, ActType.CONVOCACAO}:
        if sub.rank in affected_ranks:
            return AlertType.RANK_REACHED
        if (
            last_called_rank is not None
            and 0 < (sub.rank - last_called_rank) <= sub.approaching_threshold
        ):
            return AlertType.RANK_APPROACHING

    return None
