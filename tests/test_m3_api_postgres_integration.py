"""Live PostgreSQL 16 + Redis 7 integration tests for M3 FastAPI, LGPD, Review, and Outbox."""

from __future__ import annotations

import json
import os
import uuid
from datetime import UTC, date, datetime, timedelta
from urllib.parse import parse_qs, urlparse

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from redis import Redis
from sqlalchemy import select, text

from minhavez.adapters.api.app import create_app
from minhavez.adapters.api.repository import SqlAlchemyApiRepository
from minhavez.adapters.api.security import (
    AuthSettings,
    JwtTokenService,
    RedisFixedWindowRateLimiter,
    RedisTokenRevocationStore,
)
from minhavez.adapters.db import (
    SqlAlchemyOutboxRepository,
    SqlAlchemyPipelineUnitOfWork,
    create_db_engine,
    create_session_factory,
)
from minhavez.adapters.db.models import (
    ActModel,
    EditionModel,
    ExtractionModel,
    MagicLinkTokenModel,
    NotificationModel,
    OutboxEventModel,
    ReviewModel,
    SourceModel,
    SubscriptionModel,
    UserModel,
)
from minhavez.application.outbox import OutboxDispatcherService
from minhavez.application.queue_pipeline import parse_track_identity
from minhavez.domain.extraction import ActExtraction, ActType, PersonExtraction, VacancyType
from minhavez.domain.ports import NotificationSendResult
from minhavez.domain.queue import QualityDecision

_DEFAULT_LOCAL_DB_URL = (
    "postgresql+psycopg://minhavez:minhavez_local_dev_only@localhost:5432/minhavez"
)
_DEFAULT_LOCAL_REDIS_URL = "redis://localhost:6379/0"


def _live_infra_or_skip() -> tuple[str, str]:
    db_url = os.environ.get("DATABASE_URL") or _DEFAULT_LOCAL_DB_URL
    redis_url = os.environ.get("REDIS_URL") or _DEFAULT_LOCAL_REDIS_URL

    engine = create_db_engine(db_url)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:
        pytest.skip(f"PostgreSQL 16 not reachable: {type(exc).__name__}")
    finally:
        engine.dispose()

    redis_client = Redis.from_url(redis_url)
    try:
        redis_client.ping()
    except Exception as exc:
        pytest.skip(f"Redis 7 not reachable: {type(exc).__name__}")
    finally:
        redis_client.close()

    return db_url, redis_url


class _RecordingMailer:
    def __init__(self) -> None:
        self.magic_links: list[tuple[str, str]] = []
        self.alerts: list[dict[str, str]] = []

    def send_alert_email(
        self,
        *,
        recipient_email: str,
        subject: str,
        html_body: str,
        text_body: str,
        idempotency_key: str,
    ) -> NotificationSendResult:
        self.alerts.append(
            {
                "recipient_email": recipient_email,
                "subject": subject,
                "html_body": html_body,
                "text_body": text_body,
                "idempotency_key": idempotency_key,
            }
        )
        return NotificationSendResult(outcome="sent", provider_message_id=f"msg-{len(self.alerts)}")

    def send_magic_link_email(
        self,
        *,
        recipient_email: str,
        magic_link_url: str,
    ) -> NotificationSendResult:
        self.magic_links.append((recipient_email, magic_link_url))
        return NotificationSendResult(outcome="sent", provider_message_id="magic-live-1")


class _RecordingRevalidator:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str | None]] = []

    def revalidate_track(self, *, track_slug: str, contest_slug: str | None = None) -> None:
        self.calls.append((track_slug, contest_slug))


def test_m3_migration_and_end_to_end_api_review_outbox_lgpd_postgres(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_url, redis_url = _live_infra_or_skip()
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("REDIS_URL", redis_url)

    alembic_cfg = Config("alembic.ini")
    command.upgrade(alembic_cfg, "head")
    command.downgrade(alembic_cfg, "0002_add_act_layout_flags")
    command.upgrade(alembic_cfg, "head")
    command.check(alembic_cfg)

    engine = create_db_engine(db_url)
    session_factory = create_session_factory(engine)
    redis_client = Redis.from_url(redis_url)
    suffix = uuid.uuid4().hex[:10]

    mailer = _RecordingMailer()
    revalidator = _RecordingRevalidator()
    settings = AuthSettings(
        jwt_secret="integration-test-hmac-secret-at-least-32b",
        frontend_base_url="http://localhost:3000",
        secure_cookies=False,
    )
    limiter = RedisFixedWindowRateLimiter(redis_client, max_requests=2, window_seconds=900)
    api_repo = SqlAlchemyApiRepository(session_factory)

    app = create_app(
        repository=api_repo,
        email_sender=mailer,
        settings=settings,
        rate_limiter=limiter,
        revocation_store=RedisTokenRevocationStore(redis_client),
    )
    client = TestClient(app)

    alice_email = f"alice-{suffix}@example.com"
    bob_email = f"bob-{suffix}@example.com"
    reviewer_email = f"reviewer-{suffix}@minhavez.example.com"

    try:
        # 1. Seed source, edition, pending_review act + original LLM extraction (seq=1),
        #    target track, second contest user (bob), and reviewer user.
        initial_extraction = ActExtraction(
            tipo_ato=ActType.NOMEACAO,
            orgao=f"Tribunal Regional {suffix}",
            concurso_ref=f"Concurso TRF {suffix}",
            cargo=f"Analista Judiciario {suffix} - DF",
            pessoas=[
                PersonExtraction(
                    nome=f"CANDIDATO SIGILOSO {suffix}",
                    classificacao=3,
                    tipo_vaga=VacancyType.AMPLA,
                )
            ],
            data_publicacao=date(2026, 12, 16),
            trecho_fonte=f"Nomear CANDIDATO SIGILOSO {suffix} (4o lugar).",
            confianca={"tipo_ato": 0.9, "concurso_ref": 0.72},
        )
        identity = parse_track_identity(initial_extraction, VacancyType.AMPLA)
        with SqlAlchemyPipelineUnitOfWork(session_factory) as uow:
            seeded_track = uow.acquire_track_lock(identity)
            uow.commit()
        track_id = seeded_track.track_id
        track_slug = seeded_track.track_slug

        with session_factory() as session:
            src = SourceModel(adapter_key=f"dou_m3_{suffix}", name="DOU Integration")
            session.add(src)
            session.flush()

            edition = EditionModel(
                source_id=src.id,
                section="DO2",
                publication_date=date(2026, 12, 16),
                official_url=f"https://www.in.gov.br/web/dou/-/{suffix}",
                content_hash=f"hash-{suffix}",
                original_object_key=f"raw/dou/{suffix}.zip",
                ingestion_status="completed",
                article_count=1,
            )
            session.add(edition)
            session.flush()

            act = ActModel(
                edition_id=edition.id,
                stable_key=f"art-{suffix}:0",
                article_id=f"art-{suffix}",
                act_hint="nomeacao",
                official_url=f"https://www.in.gov.br/web/dou/-/ato-{suffix}",
                source_excerpt=initial_extraction.trecho_fonte,
                normalized_text=initial_extraction.trecho_fonte,
                extraction_status="completed",
                quality_decision=QualityDecision.PENDING_REVIEW.value,
            )
            session.add(act)
            session.flush()
            act_id = str(act.id)

            reject_act = ActModel(
                edition_id=edition.id,
                stable_key=f"art-{suffix}:reject",
                article_id=f"art-{suffix}",
                act_hint="outro",
                official_url=f"https://www.in.gov.br/web/dou/-/aviso-{suffix}",
                source_excerpt="Aviso administrativo sem impactar fila",
                normalized_text="Aviso administrativo sem impactar fila",
                extraction_status="completed",
                quality_decision=QualityDecision.PENDING_REVIEW.value,
            )
            session.add(reject_act)
            session.flush()
            reject_act_id = str(reject_act.id)

            unresolvable_act = ActModel(
                edition_id=edition.id,
                stable_key=f"art-{suffix}:unresolvable",
                article_id=f"art-{suffix}",
                act_hint="tornar_sem_efeito",
                official_url=f"https://www.in.gov.br/web/dou/-/rev-{suffix}",
                source_excerpt=f"Tornar sem efeito nomeacao inexistente {suffix}.",
                normalized_text=f"Tornar sem efeito nomeacao inexistente {suffix}.",
                extraction_status="completed",
                quality_decision=QualityDecision.PENDING_REVIEW.value,
            )
            session.add(unresolvable_act)
            session.flush()
            unresolvable_act_id = str(unresolvable_act.id)

            session.add(
                ExtractionModel(
                    act_id=unresolvable_act.id,
                    cache_key=f"cache-rev-{suffix}",
                    schema_version="v1",
                    prompt_version="v1",
                    model_key="gemini-3.5-flash-lite",
                    payload=ActExtraction(
                        tipo_ato=ActType.TORNAR_SEM_EFEITO,
                        orgao=identity.organization,
                        concurso_ref=identity.concurso_ref,
                        cargo=f"Analista Judiciario {suffix} - DF",
                        pessoas=[
                            PersonExtraction(
                                nome=f"NINGUEM EXISTENTE {suffix}",
                                classificacao=999,
                                tipo_vaga=VacancyType.AMPLA,
                            )
                        ],
                        ato_referenciado="Portaria 999/2026",
                        data_publicacao=date(2026, 12, 16),
                        trecho_fonte=f"Tornar sem efeito nomeacao inexistente {suffix}.",
                        confianca={"tipo_ato": 0.9},
                    ).model_dump(mode="json"),
                    field_confidence={"tipo_ato": 0.9},
                    validation_reasons=["reversal_requires_review"],
                )
            )

            session.add(
                ExtractionModel(
                    act_id=act.id,
                    cache_key=f"cache-{suffix}",
                    schema_version="v1",
                    prompt_version="v1",
                    model_key="gemini-3.5-flash-lite",
                    payload=initial_extraction.model_dump(mode="json"),
                    field_confidence=dict(initial_extraction.confianca),
                    validation_reasons=["below_threshold"],
                )
            )

            bob_user = UserModel(email=bob_email, role="user")
            reviewer_user = UserModel(email=reviewer_email, role="reviewer")
            session.add_all([bob_user, reviewer_user])
            session.flush()
            bob_id = str(bob_user.id)
            reviewer_id = str(reviewer_user.id)
            session.commit()

        # 2. Magic Link request + Redis rate limiter (limit=2) + single-use verify + CSRF cookie
        assert (
            client.post("/api/v1/auth/magic-link", json={"email": alice_email}).status_code == 202
        )
        assert (
            client.post("/api/v1/auth/magic-link", json={"email": alice_email}).status_code == 202
        )
        assert (
            client.post("/api/v1/auth/magic-link", json={"email": alice_email}).status_code == 429
        )

        raw_token = parse_qs(urlparse(mailer.magic_links[-1][1]).query)["token"][0]
        verify_resp = client.post("/api/v1/auth/verify", json={"token": raw_token})
        assert verify_resp.status_code == 200
        assert "minhavez_session" in verify_resp.cookies
        alice_id = verify_resp.json()["user"]["id"]
        assert client.post("/api/v1/auth/verify", json={"token": raw_token}).status_code == 401

        # 3. Alice subscribes, updates onto a previously deleted rank (no false 409),
        #    and verifies anti-IDOR isolation with Bob.
        sub_temp = client.post(
            "/api/v1/subscriptions",
            headers={"Origin": "http://localhost:3000"},
            json={"track_id": track_id, "rank": 20, "approaching_threshold": 3},
        )
        assert sub_temp.status_code == 201
        assert (
            client.delete(
                f"/api/v1/subscriptions/{sub_temp.json()['id']}",
                headers={"Origin": "http://localhost:3000"},
            ).status_code
            == 204
        )

        sub_resp = client.post(
            "/api/v1/subscriptions",
            headers={"Origin": "http://localhost:3000"},
            json={"track_id": track_id, "rank": 10, "approaching_threshold": 3},
        )
        assert sub_resp.status_code == 201
        sub_id = sub_resp.json()["id"]

        patch_resp = client.patch(
            f"/api/v1/subscriptions/{sub_id}",
            headers={"Origin": "http://localhost:3000"},
            json={"rank": 20},
        )
        assert patch_resp.status_code == 200
        assert patch_resp.json()["rank"] == 20

        patch_back = client.patch(
            f"/api/v1/subscriptions/{sub_id}",
            headers={"Origin": "http://localhost:3000"},
            json={"rank": 4},
        )
        assert patch_back.status_code == 200
        assert patch_back.json()["rank"] == 4

        jwt_service = JwtTokenService(settings)
        bob_jwt = jwt_service.create_access_token(user_id=bob_id, role="user")
        reviewer_jwt = jwt_service.create_access_token(user_id=reviewer_id, role="reviewer")

        assert (
            client.delete(
                f"/api/v1/subscriptions/{sub_id}",
                headers={"Authorization": f"Bearer {bob_jwt}"},
            ).status_code
            == 404
        )

        # Verify public directory & review console listing endpoints against live DB
        contests_json = client.get(f"/api/v1/contests?q={suffix}").json()
        assert contests_json["total"] == 1
        assert client.get(f"/api/v1/contests/{contests_json['items'][0]['id']}").status_code == 200
        assert client.get(f"/api/v1/tracks?q={suffix}").json()["total"] == 1
        review_queue = client.get(
            "/api/v1/review/acts", headers={"Authorization": f"Bearer {reviewer_jwt}"}
        )
        assert review_queue.status_code == 200
        assert review_queue.json()["total"] >= 3

        # Approving unresolvable tornar_sem_efeito rolls back review atomically in Postgres -> 422
        assert (
            client.post(
                f"/api/v1/review/acts/{unresolvable_act_id}/approve",
                headers={"Authorization": f"Bearer {reviewer_jwt}"},
                json={"expected_version": 1},
            ).status_code
            == 422
        )
        with session_factory() as session:
            unres_row = session.execute(
                select(ActModel).where(ActModel.id == uuid.UUID(unresolvable_act_id))
            ).scalar_one()
            assert unres_row.version == 1
            assert unres_row.quality_decision == QualityDecision.PENDING_REVIEW.value

        # Reject flow persists audit row without mutating queues
        reject_resp = client.post(
            f"/api/v1/review/acts/{reject_act_id}/reject",
            headers={"Authorization": f"Bearer {reviewer_jwt}"},
            json={"expected_version": 1, "notes": "Sem efeito na fila de nomeacao."},
        )
        assert reject_resp.status_code == 200
        assert reject_resp.json()["act"]["quality_decision"] == "rejected"

        # 4. Reviewer approves act with human correction (rank 3 -> rank 4) & golden_set_candidate
        assert (
            client.post(
                f"/api/v1/review/acts/{act_id}/approve",
                headers={"Authorization": f"Bearer {reviewer_jwt}"},
                json={"expected_version": 99},
            ).status_code
            == 409
        )

        corrected_payload = initial_extraction.model_copy(
            update={
                "pessoas": [
                    PersonExtraction(
                        nome=f"CANDIDATO SIGILOSO {suffix}",
                        classificacao=4,
                        tipo_vaga=VacancyType.AMPLA,
                    )
                ]
            }
        ).model_dump(mode="json")

        approve_resp = client.post(
            f"/api/v1/review/acts/{act_id}/approve",
            headers={"Authorization": f"Bearer {reviewer_jwt}"},
            json={
                "expected_version": 1,
                "correction": corrected_payload,
                "notes": "Ajustada classificacao de 3o para 4o conforme texto.",
                "golden_set_candidate": True,
            },
        )
        assert approve_resp.status_code == 200
        approve_body = approve_resp.json()
        assert approve_body["act"]["version"] == 2
        assert approve_body["apply_result"]["last_called_rank"] == 4

        with session_factory() as session:
            extractions = (
                session.execute(
                    select(ExtractionModel)
                    .where(ExtractionModel.act_id == uuid.UUID(act_id))
                    .order_by(ExtractionModel.seq.asc())
                )
                .scalars()
                .all()
            )
            assert [e.model_key for e in extractions] == ["gemini-3.5-flash-lite", "human-reviewer"]
            reviews = (
                session.execute(select(ReviewModel).where(ReviewModel.act_id == uuid.UUID(act_id)))
                .scalars()
                .all()
            )
            assert len(reviews) == 1
            assert reviews[0].golden_set_candidate is True

        # Public GET /api/v1/tracks/{track_slug} exposes updated rank with ZERO PII
        public_track = client.get(f"/api/v1/tracks/{track_slug}")
        assert public_track.status_code == 200
        assert public_track.json()["last_called_rank"] == 4
        public_text = json.dumps(public_track.json())
        assert f"CANDIDATO SIGILOSO {suffix}" not in public_text
        assert alice_email not in public_text
        assert "candidate_entity_key" not in public_text

        # 5. Dispatch outbox via PostgreSQL FOR UPDATE SKIP LOCKED + Resend/ISR adapters
        dispatcher = OutboxDispatcherService(
            repository=SqlAlchemyOutboxRepository(session_factory),
            email_sender=mailer,
            revalidator=revalidator,
        )
        batch = dispatcher.dispatch_pending(limit=20)
        assert batch.claimed_count >= 2
        assert batch.processed_count >= 2
        assert (track_slug, None) in revalidator.calls

        alice_alerts = [a for a in mailer.alerts if a["recipient_email"] == alice_email]
        assert len(alice_alerts) == 1
        assert f"https://www.in.gov.br/web/dou/-/ato-{suffix}" in alice_alerts[0]["text_body"]
        assert (
            "Confirme sempre na publicação oficial do Diário Oficial."
            in alice_alerts[0]["text_body"]
        )

        second_batch = dispatcher.dispatch_pending(limit=20)
        assert second_batch.claimed_count == 0

        with session_factory() as session:
            notifs = (
                session.execute(
                    select(NotificationModel).where(
                        NotificationModel.user_id == uuid.UUID(alice_id)
                    )
                )
                .scalars()
                .all()
            )
            assert len(notifs) == 1

            # Test retry/reclaim (`FAILED` with due `next_attempt_at`) & `needs_reconciliation`
            outbox_repo = SqlAlchemyOutboxRepository(session_factory)
            retry_evt = OutboxEventModel(
                idempotency_key=f"retry-test:{suffix}",
                event_type="isr_revalidation",
                track_id=uuid.UUID(track_id),
                act_id=uuid.UUID(act_id),
                delivery_status="pending",
                payload={"track_slug": track_slug},
            )
            session.add(retry_evt)
            session.commit()
            retry_evt_id = str(retry_evt.id)

        claimed_1 = outbox_repo.claim_pending_events(limit=10)
        assert any(e.event_id == retry_evt_id for e in claimed_1)
        outbox_repo.mark_outbox_failed(
            retry_evt_id,
            error_message="ISR 503",
            next_attempt_at=datetime.now(UTC) - timedelta(seconds=5),
        )
        reclaimed = outbox_repo.claim_pending_events(limit=10)
        assert any(e.event_id == retry_evt_id and e.attempt_count == 1 for e in reclaimed)
        outbox_repo.mark_outbox_needs_reconciliation(
            retry_evt_id, error_message="Exhausted attempts"
        )
        with session_factory() as session:
            reconcile_row = session.execute(
                select(OutboxEventModel).where(OutboxEventModel.id == uuid.UUID(retry_evt_id))
            ).scalar_one()
            assert reconcile_row.delivery_status == "needs_reconciliation"

            # Enqueue an un-dispatched pending outbox row for Alice to verify LGPD purge
            session.add(
                OutboxEventModel(
                    idempotency_key=f"pending-lgpd-test:{suffix}",
                    event_type="notification_alert",
                    track_id=uuid.UUID(track_id),
                    act_id=uuid.UUID(act_id),
                    user_id=uuid.UUID(alice_id),
                    delivery_status="pending",
                    payload={"alert_type": "rank_approaching", "track_slug": track_slug},
                )
            )
            session.commit()

        # 6. Immediate LGPD deletion clears PII, deactivates subscriptions, deletes outbox & tokens
        del_resp = client.delete(
            "/api/v1/me",
            headers={"Origin": "http://localhost:3000"},
        )
        assert del_resp.status_code == 204
        assert client.get("/api/v1/me").status_code == 401

        with session_factory() as session:
            alice_row = session.execute(
                select(UserModel).where(UserModel.id == uuid.UUID(alice_id))
            ).scalar_one()
            assert isinstance(alice_row.deleted_at, datetime)
            assert alice_row.email == f"deleted-{alice_id}@deleted.invalid"

            active_subs = (
                session.execute(
                    select(SubscriptionModel).where(
                        SubscriptionModel.user_id == uuid.UUID(alice_id),
                        SubscriptionModel.is_active.is_(True),
                    )
                )
                .scalars()
                .all()
            )
            assert active_subs == []

            pending_outbox = (
                session.execute(
                    select(OutboxEventModel).where(
                        OutboxEventModel.user_id == uuid.UUID(alice_id),
                        OutboxEventModel.delivery_status.in_(["pending", "failed"]),
                    )
                )
                .scalars()
                .all()
            )
            assert pending_outbox == []

            leftover_tokens = (
                session.execute(
                    select(MagicLinkTokenModel).where(
                        MagicLinkTokenModel.user_id == uuid.UUID(alice_id)
                    )
                )
                .scalars()
                .all()
            )
            assert leftover_tokens == []

        # Fresh registration with original email after deletion succeeds via partial index!
        recreated = api_repo.get_or_create_active_user_by_email(alice_email)
        assert recreated.user_id != alice_id
        assert recreated.email == alice_email
    finally:
        # Clean test rows & rate-limiter keys
        with session_factory() as session:
            session.execute(
                text(
                    "DELETE FROM reviews WHERE act_id IN (SELECT id FROM acts WHERE stable_key LIKE :k)"
                ),
                {"k": f"art-{suffix}%"},
            )
            session.execute(
                text("DELETE FROM tracks WHERE track_slug = :slug"),
                {"slug": track_slug},
            )
            session.execute(
                text("DELETE FROM contests WHERE reference LIKE :ref"),
                {"ref": f"%{suffix}%"},
            )
            session.execute(
                text("DELETE FROM editions WHERE content_hash = :h"),
                {"h": f"hash-{suffix}"},
            )
            session.execute(
                text("DELETE FROM sources WHERE adapter_key = :a"),
                {"a": f"dou_m3_{suffix}"},
            )
            session.execute(
                text("DELETE FROM users WHERE email LIKE :e OR email LIKE :d"),
                {"e": f"%-{suffix}@%", "d": "deleted-%"},
            )
            session.commit()
        for key in redis_client.scan_iter("minhavez:rl:*"):
            redis_client.delete(key)
        for key in redis_client.scan_iter("minhavez:revoked:*"):
            redis_client.delete(key)
        redis_client.close()
        engine.dispose()
