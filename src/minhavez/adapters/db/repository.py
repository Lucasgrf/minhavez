"""SQLAlchemy 2 repository adapters: PostgreSQL UoW with track row locks & DB extraction cache."""

from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from types import TracebackType
from typing import Self
from zoneinfo import ZoneInfo

from pydantic import ValidationError
from sqlalchemy import func, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session, sessionmaker

from minhavez.adapters.db.models import (
    ActModel,
    ContestModel,
    EditionModel,
    ExtractionModel,
    OutboxEventModel,
    PipelineRunModel,
    QueueEntryModel,
    SourceModel,
    SubscriptionModel,
    TrackModel,
    UserModel,
)
from minhavez.domain.extraction import ActExtraction, ValidationResult
from minhavez.domain.models import CandidateActHint, GazetteSection, SegmentedAct, TriageDisposition
from minhavez.domain.ports import (
    LlmInvocationResult,
    PersistedActForExtraction,
    PersistedActRecord,
    PersistedTrackRecord,
)
from minhavez.domain.queue import (
    DomainEffect,
    ExtractionStatus,
    IngestionStatus,
    OutboxEventSpec,
    QualityDecision,
    QueueEntryState,
    QueueMovement,
    SubscriberTarget,
    TrackAggregate,
    TrackIdentity,
    build_track_identity_key,
    normalize_track_slug,
)


def _contest_key(identity: TrackIdentity) -> str:
    return "|".join(
        [
            normalize_track_slug(identity.organization) or "org",
            normalize_track_slug(identity.concurso_ref) or "concurso",
        ]
    )


def _track_slug(identity: TrackIdentity, identity_key: str) -> str:
    parts = [
        normalize_track_slug(identity.concurso_ref),
        normalize_track_slug(identity.role),
        normalize_track_slug(identity.specialty),
        normalize_track_slug(identity.locality),
        identity.vacancy_type.value.lower(),
    ]
    base = "-".join(p for p in parts if p)[:80] or "track"
    suffix = hashlib.sha256(identity_key.encode("utf-8")).hexdigest()[:10]
    return f"{base}-{suffix}"


class SqlAlchemyPipelineUnitOfWork:
    """PostgreSQL transactional UoW implementing `SELECT ... FOR UPDATE` track serialization."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory
        self._session: Session | None = None

    def __enter__(self) -> Self:
        self._session = self._session_factory()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        if self._session is None:
            return
        try:
            if exc_type is not None:
                self._session.rollback()
        finally:
            self._session.close()
            self._session = None

    def _require_session(self) -> Session:
        if self._session is None:
            raise RuntimeError("UnitOfWork must be used inside a `with` context manager.")
        return self._session

    def get_act_for_application(self, act_id: str) -> PersistedActRecord | None:
        session = self._require_session()
        act_uuid = uuid.UUID(act_id)
        row = session.execute(
            select(ActModel, EditionModel.publication_date)
            .join(EditionModel, EditionModel.id == ActModel.edition_id)
            .where(ActModel.id == act_uuid)
            .with_for_update(of=ActModel)
        ).first()
        if row is None:
            return None
        act_model, pub_date = row

        ext_model = session.execute(
            select(ExtractionModel)
            .where(ExtractionModel.act_id == act_uuid, ExtractionModel.payload.is_not(None))
            .order_by(ExtractionModel.created_at.desc(), ExtractionModel.seq.desc())
            .limit(1)
        ).scalar_one_or_none()

        parsed_ext = (
            ActExtraction.model_validate(ext_model.payload)
            if ext_model is not None and ext_model.payload is not None
            else None
        )
        return PersistedActRecord(
            act_id=str(act_model.id),
            edition_id=str(act_model.edition_id),
            publication_date=pub_date,
            official_url=act_model.official_url,
            quality_decision=QualityDecision(act_model.quality_decision),
            domain_effect=DomainEffect(act_model.domain_effect),
            extraction=parsed_ext,
        )

    def acquire_track_lock(self, identity: TrackIdentity) -> PersistedTrackRecord:
        session = self._require_session()
        c_key = _contest_key(identity)
        session.execute(
            pg_insert(ContestModel)
            .values(
                contest_key=c_key,
                organization=identity.organization,
                reference=identity.concurso_ref,
            )
            .on_conflict_do_nothing(index_elements=["contest_key"])
        )
        contest_id = session.execute(
            select(ContestModel.id).where(ContestModel.contest_key == c_key)
        ).scalar_one()

        t_key = build_track_identity_key(identity)
        t_slug = _track_slug(identity, t_key)
        session.execute(
            pg_insert(TrackModel)
            .values(
                contest_id=contest_id,
                identity_key=t_key,
                track_slug=t_slug,
                role=identity.role,
                specialty=identity.specialty,
                locality=identity.locality,
                vacancy_type=identity.vacancy_type.value,
            )
            .on_conflict_do_nothing(index_elements=["identity_key"])
        )

        # Acquire PostgreSQL FOR UPDATE row lock to serialize concurrent queue mutations on this track.
        track_row = session.execute(
            select(TrackModel).where(TrackModel.identity_key == t_key).with_for_update()
        ).scalar_one()
        return PersistedTrackRecord(
            track_id=str(track_row.id),
            track_slug=track_row.track_slug,
            identity_key=track_row.identity_key,
            last_called_rank=track_row.last_called_rank,
            total_appointed=track_row.total_appointed,
            total_summoned=track_row.total_summoned,
        )

    def list_track_movements(self, track_id: str) -> list[QueueMovement]:
        session = self._require_session()
        rows = session.execute(
            select(QueueEntryModel)
            .where(QueueEntryModel.track_id == uuid.UUID(track_id))
            .order_by(QueueEntryModel.seq.asc())
        ).scalars()
        return [
            QueueMovement(
                movement_id=str(r.id),
                source_act_id=str(r.source_act_id),
                candidate_entity_key=r.candidate_entity_key,
                candidate_name_hash=r.candidate_name_hash,
                rank=r.rank,
                state=QueueEntryState(r.state),
                reverses_entry_id=str(r.reverses_entry_id) if r.reverses_entry_id else None,
                created_at=r.created_at,
            )
            for r in rows
        ]

    def append_queue_movement(self, track_id: str, movement: QueueMovement) -> QueueMovement:
        session = self._require_session()
        entry = QueueEntryModel(
            track_id=uuid.UUID(track_id),
            source_act_id=uuid.UUID(movement.source_act_id),
            reverses_entry_id=(
                uuid.UUID(movement.reverses_entry_id) if movement.reverses_entry_id else None
            ),
            candidate_entity_key=movement.candidate_entity_key,
            candidate_name_hash=movement.candidate_name_hash,
            rank=movement.rank,
            state=movement.state.value,
        )
        session.add(entry)
        session.flush()
        return movement.model_copy(
            update={"movement_id": str(entry.id), "created_at": entry.created_at}
        )

    def update_track_aggregate(self, track_id: str, aggregate: TrackAggregate) -> None:
        session = self._require_session()
        session.execute(
            update(TrackModel)
            .where(TrackModel.id == uuid.UUID(track_id))
            .values(
                last_called_rank=aggregate.last_called_rank,
                total_appointed=aggregate.total_appointed,
                total_summoned=aggregate.total_summoned,
            )
        )

    def list_active_subscribers(self, track_id: str) -> list[SubscriberTarget]:
        session = self._require_session()
        rows = session.execute(
            select(SubscriptionModel)
            .join(UserModel, UserModel.id == SubscriptionModel.user_id)
            .where(
                SubscriptionModel.track_id == uuid.UUID(track_id),
                SubscriptionModel.is_active.is_(True),
                UserModel.deleted_at.is_(None),
            )
        ).scalars()
        return [
            SubscriberTarget(
                user_id=str(r.user_id),
                track_id=str(r.track_id),
                rank=r.rank,
                approaching_threshold=r.approaching_threshold,
                is_active=r.is_active,
            )
            for r in rows
        ]

    def enqueue_outbox_events(self, events: list[OutboxEventSpec]) -> int:
        if not events:
            return 0
        session = self._require_session()
        rows = [
            {
                "idempotency_key": ev.idempotency_key,
                "event_type": ev.event_type.value,
                "track_id": uuid.UUID(ev.track_id),
                "act_id": uuid.UUID(ev.act_id),
                "user_id": uuid.UUID(ev.user_id) if ev.user_id else None,
                "payload": ev.payload,
            }
            for ev in events
        ]
        result = session.execute(
            pg_insert(OutboxEventModel)
            .values(rows)
            .on_conflict_do_nothing(index_elements=["idempotency_key"])
            .returning(OutboxEventModel.id)
        )
        return len(result.scalars().all())

    def mark_act_domain_effect(self, act_id: str, effect: DomainEffect) -> None:
        session = self._require_session()
        session.execute(
            update(ActModel)
            .where(ActModel.id == uuid.UUID(act_id))
            .values(domain_effect=effect.value)
        )

    def commit(self) -> None:
        self._require_session().commit()

    def rollback(self) -> None:
        if self._session is not None:
            self._session.rollback()


class PostgresExtractionCache:
    """ExtractionCachePort adapter backed by PostgreSQL `extractions` table."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def get(self, cache_key: str) -> LlmInvocationResult | None:
        with self._session_factory() as session:
            row = session.execute(
                select(ExtractionModel)
                .where(
                    ExtractionModel.cache_key == cache_key,
                    ExtractionModel.payload.is_not(None),
                )
                .order_by(ExtractionModel.created_at.desc(), ExtractionModel.seq.desc())
                .limit(1)
            ).scalar_one_or_none()
            if row is None or row.payload is None:
                return None
            try:
                parsed = ActExtraction.model_validate(row.payload)
            except (ValidationError, ValueError):
                return None
            return LlmInvocationResult(
                model_key=row.model_key,
                prompt_version=row.prompt_version,
                schema_version=row.schema_version,
                extraction=parsed,
                input_tokens=row.input_tokens,
                output_tokens=row.output_tokens,
                cached_tokens=row.cached_tokens,
                cost_usd=float(row.cost_usd),
                latency_ms=row.latency_ms,
                cache_hit=True,
            )

    def put(self, cache_key: str, result: LlmInvocationResult) -> None:
        if result.extraction is None:
            return
        with self._session_factory() as session:
            session.execute(
                pg_insert(ExtractionModel)
                .values(
                    act_id=None,
                    cache_key=cache_key,
                    schema_version=result.schema_version,
                    prompt_version=result.prompt_version,
                    model_key=result.model_key,
                    payload=result.extraction.model_dump(mode="json"),
                    field_confidence=dict(result.extraction.confianca),
                    input_tokens=result.input_tokens,
                    output_tokens=result.output_tokens,
                    cached_tokens=result.cached_tokens,
                    cost_usd=Decimal(str(result.cost_usd)),
                    latency_ms=result.latency_ms,
                )
                .on_conflict_do_nothing(
                    index_elements=["cache_key"],
                    index_where=text("act_id IS NULL AND cache_key IS NOT NULL"),
                )
            )
            session.commit()


class SqlAlchemyDailyPipelineRepository:
    """PostgreSQL checkpoint and step-audit repository for DailyPipelineService."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def start_pipeline_run(
        self,
        *,
        edition_id: str | None,
        correlation_id: str,
        stage: str,
        metadata_json: dict[str, object] | None = None,
    ) -> str:
        with self._session_factory() as session:
            row = PipelineRunModel(
                edition_id=uuid.UUID(edition_id) if edition_id else None,
                correlation_id=correlation_id,
                stage=stage,
                status="started",
                metadata_json=dict(metadata_json or {}),
            )
            session.add(row)
            session.commit()
            return str(row.id)

    def finish_pipeline_run(
        self,
        run_id: str,
        *,
        status: str,
        edition_id: str | None = None,
        error_message: str | None = None,
        metadata_json: dict[str, object] | None = None,
    ) -> None:
        with self._session_factory() as session:
            row = session.get(PipelineRunModel, uuid.UUID(run_id))
            if row is None:
                return
            row.status = status
            row.error_message = error_message
            row.finished_at = datetime.now(UTC)
            if edition_id is not None:
                row.edition_id = uuid.UUID(edition_id)
            if metadata_json is not None:
                row.metadata_json = {**dict(row.metadata_json or {}), **metadata_json}
            session.commit()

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
        with self._session_factory() as session:
            session.execute(
                pg_insert(SourceModel)
                .values(adapter_key=adapter_key, name=source_name)
                .on_conflict_do_nothing(index_elements=["adapter_key"])
            )
            source_id = session.execute(
                select(SourceModel.id).where(SourceModel.adapter_key == adapter_key)
            ).scalar_one()

            inserted = session.execute(
                pg_insert(EditionModel)
                .values(
                    source_id=source_id,
                    section=section.value,
                    publication_date=publication_date,
                    official_url=official_url,
                    content_hash=content_hash,
                    original_object_key=object_key,
                    ingestion_status=IngestionStatus.PROCESSING.value,
                    article_count=article_count,
                )
                .on_conflict_do_nothing(
                    constraint="uq_editions_source_section_date_hash",
                )
                .returning(EditionModel.id)
            ).scalar_one_or_none()

            if inserted is not None:
                session.commit()
                return str(inserted), True

            existing_id = session.execute(
                select(EditionModel.id).where(
                    EditionModel.source_id == source_id,
                    EditionModel.section == section.value,
                    EditionModel.publication_date == publication_date,
                    EditionModel.content_hash == content_hash,
                )
            ).scalar_one()
            session.commit()
            return str(existing_id), False

    def persist_segmented_acts(self, edition_id: str, acts: list[SegmentedAct]) -> list[str]:
        ed_uuid = uuid.UUID(edition_id)
        candidate_acts = [
            a
            for a in acts
            if a.disposition in {TriageDisposition.RELEVANT, TriageDisposition.NEEDS_LLM_TRIAGE}
        ]
        if not candidate_acts:
            return []

        with self._session_factory() as session:
            rows = [
                {
                    "edition_id": ed_uuid,
                    "stable_key": act.stable_key,
                    "article_id": act.article_id,
                    "act_hint": act.act_hint.value,
                    "official_url": act.official_url,
                    "source_excerpt": act.trecho_fonte,
                    "normalized_text": act.normalized_text,
                    "layout_flags": list(act.layout_flags),
                    "extraction_status": ExtractionStatus.NOT_STARTED.value,
                    "quality_decision": QualityDecision.PENDING_REVIEW.value,
                    "domain_effect": DomainEffect.NOT_APPLIED.value,
                }
                for act in candidate_acts
            ]
            session.execute(
                pg_insert(ActModel)
                .values(rows)
                .on_conflict_do_nothing(constraint="uq_acts_edition_stable_key")
            )
            pending_rows = session.execute(
                select(ActModel.id)
                .where(
                    ActModel.edition_id == ed_uuid,
                    ActModel.extraction_status != ExtractionStatus.COMPLETED.value,
                    ActModel.quality_decision.not_in(
                        [QualityDecision.REVIEWER_APPROVED.value, QualityDecision.REJECTED.value]
                    ),
                )
                .order_by(ActModel.created_at.asc(), ActModel.id.asc())
            ).scalars()
            pending_ids = [str(act_id) for act_id in pending_rows]
            session.commit()
            return pending_ids

    def mark_edition_ingestion_status(self, edition_id: str, status: IngestionStatus) -> None:
        with self._session_factory() as session:
            session.execute(
                update(EditionModel)
                .where(EditionModel.id == uuid.UUID(edition_id))
                .values(ingestion_status=status.value)
            )
            session.commit()

    def get_act_for_extraction(self, act_id: str) -> PersistedActForExtraction | None:
        with self._session_factory() as session:
            row = session.execute(
                select(ActModel, EditionModel.publication_date, EditionModel.section)
                .join(EditionModel, EditionModel.id == ActModel.edition_id)
                .where(ActModel.id == uuid.UUID(act_id))
            ).first()
            if row is None:
                return None
            act_model, pub_date, section_str = row
            return PersistedActForExtraction(
                act_id=str(act_model.id),
                edition_id=str(act_model.edition_id),
                section=GazetteSection(section_str),
                publication_date=pub_date,
                official_url=act_model.official_url,
                normalized_text=act_model.normalized_text,
                act_hint=CandidateActHint(act_model.act_hint),
                layout_flags=[str(f) for f in (act_model.layout_flags or [])],
                extraction_status=ExtractionStatus(act_model.extraction_status),
                quality_decision=QualityDecision(act_model.quality_decision),
                stable_key=act_model.stable_key,
            )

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
        act_uuid = uuid.UUID(act_id)
        payload = (
            invocation.extraction.model_dump(mode="json")
            if invocation.extraction is not None
            else None
        )
        conf = dict(invocation.extraction.confianca) if invocation.extraction is not None else None
        reasons = list(validation.reasons) if validation is not None else []
        with self._session_factory() as session:
            session.add(
                ExtractionModel(
                    act_id=act_uuid,
                    cache_key=cache_key,
                    schema_version=invocation.schema_version,
                    prompt_version=invocation.prompt_version,
                    model_key=invocation.model_key,
                    payload=payload,
                    field_confidence=conf,
                    validation_reasons=reasons,
                    error_message=invocation.error,
                    input_tokens=invocation.input_tokens,
                    output_tokens=invocation.output_tokens,
                    cached_tokens=invocation.cached_tokens,
                    cost_usd=Decimal(str(invocation.cost_usd)),
                    latency_ms=invocation.latency_ms,
                )
            )
            session.execute(
                update(ActModel)
                .where(ActModel.id == act_uuid)
                .values(
                    extraction_status=extraction_status.value,
                    quality_decision=quality_decision.value,
                )
            )
            session.commit()

    def count_editions_and_acts(self) -> tuple[int, int]:
        with self._session_factory() as session:
            editions_count = session.execute(select(func.count(EditionModel.id))).scalar_one()
            acts_count = session.execute(select(func.count(ActModel.id))).scalar_one()
            return int(editions_count), int(acts_count)

    def get_today_spend_usd(self, reference_date: date | None = None) -> float:
        """Sum recorded LLM extraction spend in USD for the current BRT day."""
        brt = ZoneInfo("America/Sao_Paulo")
        target_day = reference_date or datetime.now(brt).date()
        start_utc = datetime.combine(target_day, time.min, tzinfo=brt).astimezone(UTC)
        end_utc = start_utc + timedelta(days=1)
        with self._session_factory() as session:
            total = session.execute(
                select(func.coalesce(func.sum(ExtractionModel.cost_usd), 0)).where(
                    ExtractionModel.created_at >= start_utc,
                    ExtractionModel.created_at < end_utc,
                )
            ).scalar_one()
            return float(total)
