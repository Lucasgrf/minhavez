"""SQLAlchemy 2 repository implementation and port for FastAPI `/api/v1` endpoints."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime
from decimal import Decimal
from typing import Literal, Protocol

from pydantic import ValidationError
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from minhavez.adapters.api.schemas import (
    ApiUserRecord,
    PublicActHistorySummary,
    PublicContestDetail,
    PublicContestSummary,
    PublicTrackDetail,
    PublicTrackSummary,
    ReviewActItem,
    ReviewExtractionSnapshot,
    ReviewRecordSummary,
    SubscriptionItem,
)
from minhavez.adapters.db import SqlAlchemyPipelineUnitOfWork
from minhavez.adapters.db.models import (
    ActModel,
    ContestModel,
    EditionModel,
    ExtractionModel,
    MagicLinkTokenModel,
    OutboxEventModel,
    QueueEntryModel,
    ReviewModel,
    SubscriptionModel,
    TrackModel,
    UserModel,
)
from minhavez.application.queue_pipeline import QueueApplicationService
from minhavez.domain.extraction import ActExtraction, ActType
from minhavez.domain.ports import ApplyActResult
from minhavez.domain.queue import OutboxDeliveryStatus, QualityDecision


class ApiRepositoryPort(Protocol):
    """Persistence port for FastAPI public, private subscriber, LGPD, and review routes."""

    def list_public_contests(
        self, *, q: str | None = None, limit: int = 50, offset: int = 0
    ) -> tuple[list[PublicContestSummary], int]: ...

    def get_public_contest(self, contest_ref: str) -> PublicContestDetail | None: ...

    def list_public_tracks(
        self,
        *,
        q: str | None = None,
        vacancy_type: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[PublicTrackSummary], int]: ...

    def get_public_track_by_slug(self, track_slug: str) -> PublicTrackDetail | None: ...

    def get_or_create_active_user_by_email(self, email: str) -> ApiUserRecord: ...

    def get_active_user_by_id(self, user_id: str) -> ApiUserRecord | None: ...

    def store_magic_link_token(
        self, *, user_id: str, token_hash: str, expires_at: datetime
    ) -> None: ...

    def consume_magic_link_token(
        self, *, token_hash: str, now: datetime
    ) -> ApiUserRecord | None: ...

    def delete_user_account_lgpd(self, user_id: str, *, now: datetime) -> bool: ...

    def list_user_subscriptions(self, user_id: str) -> list[SubscriptionItem]: ...

    def create_or_reactivate_subscription(
        self,
        *,
        user_id: str,
        track_id: str,
        rank: int,
        approaching_threshold: int,
    ) -> SubscriptionItem | None: ...

    def update_user_subscription(
        self,
        *,
        user_id: str,
        subscription_id: str,
        rank: int | None = None,
        approaching_threshold: int | None = None,
    ) -> tuple[SubscriptionItem | None, bool]: ...

    def deactivate_user_subscription(self, *, user_id: str, subscription_id: str) -> bool: ...

    def list_review_acts(
        self, *, quality_decision: str = "pending_review", limit: int = 50, offset: int = 0
    ) -> tuple[list[ReviewActItem], int]: ...

    def approve_review_act(
        self,
        *,
        act_id: str,
        reviewer_id: str,
        expected_version: int,
        correction: ActExtraction | None,
        notes: str | None,
        golden_set_candidate: bool,
    ) -> tuple[ReviewActItem | None, ApplyActResult | None, str | None]: ...

    def reject_review_act(
        self,
        *,
        act_id: str,
        reviewer_id: str,
        expected_version: int,
        notes: str,
        golden_set_candidate: bool,
    ) -> tuple[ReviewActItem | None, str | None]: ...


def _to_role(role: str) -> Literal["user", "reviewer", "admin"]:
    if role == "admin":
        return "admin"
    if role == "reviewer":
        return "reviewer"
    return "user"


def _parse_uuid(value: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(value)
    except ValueError:
        return None


class SqlAlchemyApiRepository:
    """PostgreSQL 16 implementation of `ApiRepositoryPort` using allowlist queries."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def list_public_contests(
        self, *, q: str | None = None, limit: int = 50, offset: int = 0
    ) -> tuple[list[PublicContestSummary], int]:
        with self._session_factory() as session:
            filters = []
            if q and q.strip():
                pattern = f"%{q.strip()}%"
                filters.append(
                    or_(
                        ContestModel.organization.ilike(pattern),
                        ContestModel.reference.ilike(pattern),
                    )
                )

            total = int(
                session.execute(select(func.count(ContestModel.id)).where(*filters)).scalar_one()
            )
            rows = session.execute(
                select(
                    ContestModel.id,
                    ContestModel.contest_key,
                    ContestModel.organization,
                    ContestModel.reference,
                    func.count(TrackModel.id).label("track_count"),
                )
                .outerjoin(TrackModel, TrackModel.contest_id == ContestModel.id)
                .where(*filters)
                .group_by(ContestModel.id)
                .order_by(ContestModel.organization.asc(), ContestModel.reference.asc())
                .limit(limit)
                .offset(offset)
            ).all()

            items = [
                PublicContestSummary(
                    id=str(r.id),
                    contest_key=r.contest_key,
                    organization=r.organization,
                    reference=r.reference,
                    track_count=int(r.track_count),
                )
                for r in rows
            ]
            return items, total

    def get_public_contest(self, contest_ref: str) -> PublicContestDetail | None:
        with self._session_factory() as session:
            parsed_uuid = _parse_uuid(contest_ref)
            stmt = select(ContestModel)
            if parsed_uuid is not None:
                stmt = stmt.where(
                    or_(ContestModel.id == parsed_uuid, ContestModel.contest_key == contest_ref)
                )
            else:
                stmt = stmt.where(ContestModel.contest_key == contest_ref)
            contest = session.execute(stmt).scalar_one_or_none()
            if contest is None:
                return None

            track_rows = (
                session.execute(
                    select(TrackModel)
                    .where(TrackModel.contest_id == contest.id)
                    .order_by(TrackModel.role.asc(), TrackModel.vacancy_type.asc())
                )
                .scalars()
                .all()
            )
            return PublicContestDetail(
                id=str(contest.id),
                contest_key=contest.contest_key,
                organization=contest.organization,
                reference=contest.reference,
                tracks=[self._to_track_summary(t, contest) for t in track_rows],
            )

    def list_public_tracks(
        self,
        *,
        q: str | None = None,
        vacancy_type: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[PublicTrackSummary], int]:
        with self._session_factory() as session:
            filters = []
            if q and q.strip():
                pattern = f"%{q.strip()}%"
                filters.append(
                    or_(
                        TrackModel.role.ilike(pattern),
                        TrackModel.specialty.ilike(pattern),
                        TrackModel.locality.ilike(pattern),
                        TrackModel.track_slug.ilike(pattern),
                        ContestModel.organization.ilike(pattern),
                        ContestModel.reference.ilike(pattern),
                    )
                )
            if vacancy_type:
                filters.append(TrackModel.vacancy_type == vacancy_type)

            total = int(
                session.execute(
                    select(func.count(TrackModel.id))
                    .join(ContestModel, ContestModel.id == TrackModel.contest_id)
                    .where(*filters)
                ).scalar_one()
            )
            rows = session.execute(
                select(TrackModel, ContestModel)
                .join(ContestModel, ContestModel.id == TrackModel.contest_id)
                .where(*filters)
                .order_by(TrackModel.updated_at.desc(), TrackModel.track_slug.asc())
                .limit(limit)
                .offset(offset)
            ).all()
            return [self._to_track_summary(t, c) for t, c in rows], total

    def get_public_track_by_slug(self, track_slug: str) -> PublicTrackDetail | None:
        with self._session_factory() as session:
            row = session.execute(
                select(TrackModel, ContestModel)
                .join(ContestModel, ContestModel.id == TrackModel.contest_id)
                .where(TrackModel.track_slug == track_slug)
            ).first()
            if row is None:
                return None
            track, contest = row
            track_count = int(
                session.execute(
                    select(func.count(TrackModel.id)).where(TrackModel.contest_id == contest.id)
                ).scalar_one()
            )
            act_rows = session.execute(
                select(
                    ActModel.id,
                    EditionModel.publication_date,
                    EditionModel.section,
                    ActModel.official_url,
                    func.count(QueueEntryModel.id).label("movement_count"),
                    func.min(QueueEntryModel.rank).label("min_rank"),
                    func.max(QueueEntryModel.rank).label("max_rank"),
                )
                .join(ActModel, ActModel.id == QueueEntryModel.source_act_id)
                .join(EditionModel, EditionModel.id == ActModel.edition_id)
                .where(QueueEntryModel.track_id == track.id)
                .group_by(
                    ActModel.id,
                    EditionModel.publication_date,
                    EditionModel.section,
                    ActModel.official_url,
                    ActModel.created_at,
                )
                .order_by(EditionModel.publication_date.desc(), ActModel.created_at.desc())
                .limit(25)
            ).all()

            return PublicTrackDetail(
                id=str(track.id),
                track_slug=track.track_slug,
                contest=PublicContestSummary(
                    id=str(contest.id),
                    contest_key=contest.contest_key,
                    organization=contest.organization,
                    reference=contest.reference,
                    track_count=track_count,
                ),
                role=track.role,
                specialty=track.specialty,
                locality=track.locality,
                vacancy_type=track.vacancy_type,
                last_called_rank=track.last_called_rank,
                total_appointed=track.total_appointed,
                total_summoned=track.total_summoned,
                updated_at=track.updated_at,
                recent_acts=[
                    PublicActHistorySummary(
                        act_id=str(r.id),
                        publication_date=r.publication_date,
                        section=r.section,
                        official_url=r.official_url,
                        movement_count=int(r.movement_count),
                        min_rank=r.min_rank,
                        max_rank=r.max_rank,
                    )
                    for r in act_rows
                ],
            )

    def _to_track_summary(self, track: TrackModel, contest: ContestModel) -> PublicTrackSummary:
        return PublicTrackSummary(
            id=str(track.id),
            track_slug=track.track_slug,
            contest_id=str(contest.id),
            organization=contest.organization,
            reference=contest.reference,
            role=track.role,
            specialty=track.specialty,
            locality=track.locality,
            vacancy_type=track.vacancy_type,
            last_called_rank=track.last_called_rank,
            total_appointed=track.total_appointed,
            total_summoned=track.total_summoned,
            updated_at=track.updated_at,
        )

    def get_or_create_active_user_by_email(self, email: str) -> ApiUserRecord:
        normalized = email.strip().lower()
        with self._session_factory() as session:
            existing = session.execute(
                select(UserModel).where(
                    func.lower(UserModel.email) == normalized,
                    UserModel.deleted_at.is_(None),
                )
            ).scalar_one_or_none()
            if existing is not None:
                return ApiUserRecord(
                    user_id=str(existing.id),
                    email=existing.email,
                    role=_to_role(existing.role),
                    created_at=existing.created_at,
                    deleted_at=existing.deleted_at,
                )

            session.execute(
                pg_insert(UserModel)
                .values(email=normalized, role="user")
                .on_conflict_do_nothing(
                    index_elements=[func.lower(UserModel.email)],
                    index_where=UserModel.deleted_at.is_(None),
                )
            )
            session.commit()
            user = session.execute(
                select(UserModel).where(
                    func.lower(UserModel.email) == normalized,
                    UserModel.deleted_at.is_(None),
                )
            ).scalar_one()
            return ApiUserRecord(
                user_id=str(user.id),
                email=user.email,
                role=_to_role(user.role),
                created_at=user.created_at,
                deleted_at=user.deleted_at,
            )

    def get_active_user_by_id(self, user_id: str) -> ApiUserRecord | None:
        uid = _parse_uuid(user_id)
        if uid is None:
            return None
        with self._session_factory() as session:
            user = session.execute(
                select(UserModel).where(UserModel.id == uid, UserModel.deleted_at.is_(None))
            ).scalar_one_or_none()
            if user is None:
                return None
            return ApiUserRecord(
                user_id=str(user.id),
                email=user.email,
                role=_to_role(user.role),
                created_at=user.created_at,
                deleted_at=user.deleted_at,
            )

    def store_magic_link_token(
        self, *, user_id: str, token_hash: str, expires_at: datetime
    ) -> None:
        with self._session_factory() as session:
            session.add(
                MagicLinkTokenModel(
                    user_id=uuid.UUID(user_id),
                    token_hash=token_hash,
                    expires_at=expires_at,
                )
            )
            session.commit()

    def consume_magic_link_token(self, *, token_hash: str, now: datetime) -> ApiUserRecord | None:
        with self._session_factory() as session:
            user_id = session.execute(
                update(MagicLinkTokenModel)
                .where(
                    MagicLinkTokenModel.token_hash == token_hash,
                    MagicLinkTokenModel.consumed_at.is_(None),
                    MagicLinkTokenModel.expires_at > now,
                )
                .values(consumed_at=now)
                .returning(MagicLinkTokenModel.user_id)
            ).scalar_one_or_none()
            if user_id is None:
                session.rollback()
                return None
            user = session.execute(
                select(UserModel).where(
                    UserModel.id == user_id,
                    UserModel.deleted_at.is_(None),
                )
            ).scalar_one_or_none()
            session.commit()
            if user is None:
                return None
            return ApiUserRecord(
                user_id=str(user.id),
                email=user.email,
                role=_to_role(user.role),
                created_at=user.created_at,
                deleted_at=user.deleted_at,
            )

    def delete_user_account_lgpd(self, user_id: str, *, now: datetime) -> bool:
        uid = _parse_uuid(user_id)
        if uid is None:
            return False
        anonymized_email = f"deleted-{uid}@deleted.invalid"
        with self._session_factory() as session:
            updated_id = session.execute(
                update(UserModel)
                .where(UserModel.id == uid, UserModel.deleted_at.is_(None))
                .values(email=anonymized_email, deleted_at=now)
                .returning(UserModel.id)
            ).scalar_one_or_none()
            if updated_id is None:
                session.rollback()
                return False

            session.execute(
                update(SubscriptionModel)
                .where(SubscriptionModel.user_id == uid)
                .values(is_active=False)
            )
            session.execute(
                delete(OutboxEventModel).where(
                    OutboxEventModel.user_id == uid,
                    OutboxEventModel.delivery_status.in_(
                        [
                            OutboxDeliveryStatus.PENDING.value,
                            OutboxDeliveryStatus.FAILED.value,
                        ]
                    ),
                )
            )
            session.execute(delete(MagicLinkTokenModel).where(MagicLinkTokenModel.user_id == uid))
            session.commit()
            return True

    def list_user_subscriptions(self, user_id: str) -> list[SubscriptionItem]:
        uid = _parse_uuid(user_id)
        if uid is None:
            return []
        with self._session_factory() as session:
            rows = session.execute(
                select(SubscriptionModel, TrackModel)
                .join(TrackModel, TrackModel.id == SubscriptionModel.track_id)
                .where(SubscriptionModel.user_id == uid, SubscriptionModel.is_active.is_(True))
                .order_by(SubscriptionModel.created_at.desc())
            ).all()
            return [self._to_subscription_item(sub, track) for sub, track in rows]

    def create_or_reactivate_subscription(
        self,
        *,
        user_id: str,
        track_id: str,
        rank: int,
        approaching_threshold: int,
    ) -> SubscriptionItem | None:
        uid = _parse_uuid(user_id)
        tid = _parse_uuid(track_id)
        if uid is None or tid is None:
            return None
        with self._session_factory() as session:
            track = session.execute(
                select(TrackModel).where(TrackModel.id == tid)
            ).scalar_one_or_none()
            if track is None:
                return None

            sub_id = session.execute(
                pg_insert(SubscriptionModel)
                .values(
                    user_id=uid,
                    track_id=tid,
                    rank=rank,
                    approaching_threshold=approaching_threshold,
                    is_active=True,
                )
                .on_conflict_do_update(
                    constraint="uq_subscriptions_user_track_rank",
                    set_={
                        "approaching_threshold": approaching_threshold,
                        "is_active": True,
                    },
                )
                .returning(SubscriptionModel.id)
            ).scalar_one()
            session.commit()
            sub = session.execute(
                select(SubscriptionModel).where(SubscriptionModel.id == sub_id)
            ).scalar_one()
            return self._to_subscription_item(sub, track)

    def update_user_subscription(
        self,
        *,
        user_id: str,
        subscription_id: str,
        rank: int | None = None,
        approaching_threshold: int | None = None,
    ) -> tuple[SubscriptionItem | None, bool]:
        uid = _parse_uuid(user_id)
        sid = _parse_uuid(subscription_id)
        if uid is None or sid is None:
            return None, False
        with self._session_factory() as session:
            row = session.execute(
                select(SubscriptionModel, TrackModel)
                .join(TrackModel, TrackModel.id == SubscriptionModel.track_id)
                .where(
                    SubscriptionModel.id == sid,
                    SubscriptionModel.user_id == uid,
                    SubscriptionModel.is_active.is_(True),
                )
            ).first()
            if row is None:
                return None, False
            sub, track = row
            if rank is not None and rank != sub.rank:
                session.execute(
                    delete(SubscriptionModel).where(
                        SubscriptionModel.user_id == uid,
                        SubscriptionModel.track_id == sub.track_id,
                        SubscriptionModel.rank == rank,
                        SubscriptionModel.is_active.is_(False),
                    )
                )
                sub.rank = rank
            if approaching_threshold is not None:
                sub.approaching_threshold = approaching_threshold
            try:
                session.commit()
            except IntegrityError:
                session.rollback()
                return None, True
            session.refresh(sub)
            return self._to_subscription_item(sub, track), False

    def deactivate_user_subscription(self, *, user_id: str, subscription_id: str) -> bool:
        uid = _parse_uuid(user_id)
        sid = _parse_uuid(subscription_id)
        if uid is None or sid is None:
            return False
        with self._session_factory() as session:
            updated_id = session.execute(
                update(SubscriptionModel)
                .where(
                    SubscriptionModel.id == sid,
                    SubscriptionModel.user_id == uid,
                    SubscriptionModel.is_active.is_(True),
                )
                .values(is_active=False)
                .returning(SubscriptionModel.id)
            ).scalar_one_or_none()
            session.commit()
            return updated_id is not None

    def _to_subscription_item(self, sub: SubscriptionModel, track: TrackModel) -> SubscriptionItem:
        return SubscriptionItem(
            id=str(sub.id),
            track_id=str(sub.track_id),
            track_slug=track.track_slug,
            role=track.role,
            vacancy_type=track.vacancy_type,
            rank=sub.rank,
            approaching_threshold=sub.approaching_threshold,
            last_called_rank=track.last_called_rank,
            created_at=sub.created_at,
        )

    def list_review_acts(
        self, *, quality_decision: str = "pending_review", limit: int = 50, offset: int = 0
    ) -> tuple[list[ReviewActItem], int]:
        with self._session_factory() as session:
            total = int(
                session.execute(
                    select(func.count(ActModel.id)).where(
                        ActModel.quality_decision == quality_decision
                    )
                ).scalar_one()
            )
            acts = (
                session.execute(
                    select(ActModel)
                    .where(ActModel.quality_decision == quality_decision)
                    .order_by(ActModel.created_at.asc())
                    .limit(limit)
                    .offset(offset)
                )
                .scalars()
                .all()
            )
            if not acts:
                return [], total

            act_ids = [act.id for act in acts]
            latest_seq_subq = (
                select(
                    ExtractionModel.act_id.label("act_id"),
                    func.max(ExtractionModel.seq).label("max_seq"),
                )
                .where(ExtractionModel.act_id.in_(act_ids))
                .group_by(ExtractionModel.act_id)
                .subquery()
            )
            latest_exts = {
                ext.act_id: ext
                for ext in session.execute(
                    select(ExtractionModel).join(
                        latest_seq_subq,
                        (ExtractionModel.act_id == latest_seq_subq.c.act_id)
                        & (ExtractionModel.seq == latest_seq_subq.c.max_seq),
                    )
                )
                .scalars()
                .all()
            }
            reviews_by_act: dict[uuid.UUID, list[ReviewModel]] = {aid: [] for aid in act_ids}
            for rev in (
                session.execute(
                    select(ReviewModel)
                    .where(ReviewModel.act_id.in_(act_ids))
                    .order_by(ReviewModel.created_at.asc())
                )
                .scalars()
                .all()
            ):
                reviews_by_act[rev.act_id].append(rev)

            return [
                self._to_review_act_item(act, latest_exts.get(act.id), reviews_by_act[act.id])
                for act in acts
            ], total

    def approve_review_act(
        self,
        *,
        act_id: str,
        reviewer_id: str,
        expected_version: int,
        correction: ActExtraction | None,
        notes: str | None,
        golden_set_candidate: bool,
    ) -> tuple[ReviewActItem | None, ApplyActResult | None, str | None]:
        aid = _parse_uuid(act_id)
        rid = _parse_uuid(reviewer_id)
        if aid is None or rid is None:
            return None, None, "not_found"

        with self._session_factory() as session:
            act = session.execute(select(ActModel).where(ActModel.id == aid)).scalar_one_or_none()
            if act is None:
                return None, None, "not_found"
            if (
                act.version != expected_version
                or act.quality_decision != QualityDecision.PENDING_REVIEW.value
            ):
                return None, None, "conflict"

            latest_ext = session.execute(
                select(ExtractionModel)
                .where(ExtractionModel.act_id == aid)
                .order_by(ExtractionModel.seq.desc())
                .limit(1)
            ).scalar_one_or_none()

            effective_payload = (
                correction.model_dump(mode="json")
                if correction is not None
                else (latest_ext.payload if latest_ext is not None else None)
            )
            if effective_payload is None:
                return None, None, "missing_extraction"

            try:
                parsed = ActExtraction.model_validate(effective_payload)
            except ValidationError:
                return None, None, "invalid_extraction"

            if parsed.tipo_ato != ActType.OUTRO and not (
                parsed.concurso_ref and parsed.concurso_ref.strip()
            ):
                return None, None, "missing_concurso_ref"
            if parsed.tipo_ato == ActType.TORNAR_SEM_EFEITO and not parsed.pessoas:
                return None, None, "missing_pessoas"

            updated_id = session.execute(
                update(ActModel)
                .where(
                    ActModel.id == aid,
                    ActModel.version == expected_version,
                    ActModel.quality_decision == QualityDecision.PENDING_REVIEW.value,
                )
                .values(
                    version=ActModel.version + 1,
                    quality_decision=QualityDecision.REVIEWER_APPROVED.value,
                )
                .returning(ActModel.id)
            ).scalar_one_or_none()
            if updated_id is None:
                session.rollback()
                return None, None, "conflict"

            if correction is not None:
                session.add(
                    ExtractionModel(
                        act_id=aid,
                        cache_key=None,
                        schema_version=latest_ext.schema_version if latest_ext else "v1",
                        prompt_version="human-review-v1",
                        model_key="human-reviewer",
                        payload=correction.model_dump(mode="json"),
                        field_confidence={},
                        validation_reasons=[],
                        input_tokens=0,
                        output_tokens=0,
                        cached_tokens=0,
                        cost_usd=Decimal("0"),
                        latency_ms=0,
                    )
                )

            session.add(
                ReviewModel(
                    act_id=aid,
                    reviewer_id=rid,
                    decision="approved",
                    correction=correction.model_dump(mode="json")
                    if correction is not None
                    else None,
                    notes=notes,
                    golden_set_candidate=golden_set_candidate,
                )
            )
            session.flush()

            try:
                apply_res = QueueApplicationService(
                    lambda: SqlAlchemyPipelineUnitOfWork(
                        self._session_factory, external_session=session
                    )
                ).apply_approved_act(act_id)
            except ValueError:
                session.rollback()
                return None, None, "queue_application_failed"

            session.commit()
            refreshed = session.execute(select(ActModel).where(ActModel.id == aid)).scalar_one()
            return self._hydrate_review_act(session, refreshed), apply_res, None

    def reject_review_act(
        self,
        *,
        act_id: str,
        reviewer_id: str,
        expected_version: int,
        notes: str,
        golden_set_candidate: bool,
    ) -> tuple[ReviewActItem | None, str | None]:
        aid = _parse_uuid(act_id)
        rid = _parse_uuid(reviewer_id)
        if aid is None or rid is None:
            return None, "not_found"

        with self._session_factory() as session:
            exists = session.execute(
                select(ActModel.id).where(ActModel.id == aid)
            ).scalar_one_or_none()
            if exists is None:
                return None, "not_found"

            updated_id = session.execute(
                update(ActModel)
                .where(
                    ActModel.id == aid,
                    ActModel.version == expected_version,
                    ActModel.quality_decision == QualityDecision.PENDING_REVIEW.value,
                )
                .values(
                    version=ActModel.version + 1,
                    quality_decision=QualityDecision.REJECTED.value,
                )
                .returning(ActModel.id)
            ).scalar_one_or_none()
            if updated_id is None:
                session.rollback()
                return None, "conflict"

            session.add(
                ReviewModel(
                    act_id=aid,
                    reviewer_id=rid,
                    decision="rejected",
                    correction=None,
                    notes=notes,
                    golden_set_candidate=golden_set_candidate,
                )
            )
            session.commit()
            refreshed = session.execute(select(ActModel).where(ActModel.id == aid)).scalar_one()
            return self._hydrate_review_act(session, refreshed), None

    def _hydrate_review_act(self, session: Session, act: ActModel) -> ReviewActItem:
        latest_ext = session.execute(
            select(ExtractionModel)
            .where(ExtractionModel.act_id == act.id)
            .order_by(ExtractionModel.seq.desc())
            .limit(1)
        ).scalar_one_or_none()
        reviews = (
            session.execute(
                select(ReviewModel)
                .where(ReviewModel.act_id == act.id)
                .order_by(ReviewModel.created_at.asc())
            )
            .scalars()
            .all()
        )
        return self._to_review_act_item(act, latest_ext, reviews)

    def _to_review_act_item(
        self,
        act: ActModel,
        latest_ext: ExtractionModel | None,
        reviews: Sequence[ReviewModel],
    ) -> ReviewActItem:
        return ReviewActItem(
            act_id=str(act.id),
            version=act.version,
            quality_decision=act.quality_decision,
            extraction_status=act.extraction_status,
            domain_effect=act.domain_effect,
            official_url=act.official_url,
            source_excerpt=act.source_excerpt,
            layout_flags=[str(f) for f in (act.layout_flags or [])],
            latest_extraction=(
                ReviewExtractionSnapshot(
                    seq=latest_ext.seq,
                    model_key=latest_ext.model_key,
                    prompt_version=latest_ext.prompt_version,
                    schema_version=latest_ext.schema_version,
                    validation_reasons=[str(r) for r in (latest_ext.validation_reasons or [])],
                    payload=dict(latest_ext.payload) if latest_ext.payload else None,
                    field_confidence=(
                        {str(k): float(v) for k, v in latest_ext.field_confidence.items()}
                        if latest_ext.field_confidence
                        else None
                    ),
                )
                if latest_ext is not None
                else None
            ),
            reviews=[
                ReviewRecordSummary(
                    reviewer_id=str(rev.reviewer_id) if rev.reviewer_id is not None else None,
                    decision=rev.decision,
                    notes=rev.notes,
                    golden_set_candidate=rev.golden_set_candidate,
                    created_at=rev.created_at,
                )
                for rev in reviews
            ],
        )
