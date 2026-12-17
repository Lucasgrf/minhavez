"""Live PostgreSQL 16 integration tests for Alembic migrations, QueueApplicationService, and cache.

Skips cleanly in offline unit-test runs (CI `make check`) when no PostgreSQL instance is running;
run `make docker-up && make test-db` locally to verify against real PostgreSQL 16.
"""

from __future__ import annotations

import os
import uuid
from datetime import UTC, date, datetime

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import select, text

from minhavez.adapters.db import (
    PostgresExtractionCache,
    SqlAlchemyPipelineUnitOfWork,
    create_db_engine,
    create_session_factory,
)
from minhavez.adapters.db.models import (
    ActModel,
    EditionModel,
    ExtractionModel,
    OutboxEventModel,
    QueueEntryModel,
    SourceModel,
    SubscriptionModel,
    TrackModel,
    UserModel,
)
from minhavez.application.queue_pipeline import QueueApplicationService, parse_track_identity
from minhavez.domain.extraction import ActExtraction, ActType, PersonExtraction, VacancyType
from minhavez.domain.ports import LlmInvocationResult
from minhavez.domain.queue import QualityDecision, build_track_identity_key

_DEFAULT_LOCAL_TEST_URL = (
    "postgresql+psycopg://minhavez:minhavez_local_dev_only@localhost:5432/minhavez"
)


def _live_db_url_or_skip() -> str:
    url = os.environ.get("DATABASE_URL") or _DEFAULT_LOCAL_TEST_URL
    engine = create_db_engine(url)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:
        pytest.skip(f"PostgreSQL 16 not reachable for integration test: {type(exc).__name__}")
    finally:
        engine.dispose()
    return url


def test_alembic_roundtrip_and_queue_outbox_postgres_integration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_url = _live_db_url_or_skip()
    monkeypatch.setenv("DATABASE_URL", db_url)

    alembic_cfg = Config("alembic.ini")
    command.upgrade(alembic_cfg, "head")
    command.downgrade(alembic_cfg, "base")
    command.upgrade(alembic_cfg, "head")

    engine = create_db_engine(db_url)
    session_factory = create_session_factory(engine)
    suffix = uuid.uuid4().hex[:10]

    try:
        ext_nomeacao = ActExtraction(
            tipo_ato=ActType.NOMEACAO,
            orgao=f"Ministerio Alfa {suffix}",
            concurso_ref=f"Edital 01/2026 {suffix}",
            cargo="Analista Judiciario - DF",
            pessoas=[
                PersonExtraction(
                    nome=f"CANDIDATO ALFA {suffix}", classificacao=1, tipo_vaga=VacancyType.AMPLA
                ),
                PersonExtraction(
                    nome=f"CANDIDATO BETA {suffix}", classificacao=2, tipo_vaga=VacancyType.AMPLA
                ),
                PersonExtraction(
                    nome=f"CANDIDATO PCD {suffix}", classificacao=1, tipo_vaga=VacancyType.PCD
                ),
            ],
            data_publicacao=date(2026, 12, 11),
            trecho_fonte="Resolve nomear CANDIDATO ALFA, CANDIDATO BETA e CANDIDATO PCD.",
            confianca={
                "tipo_ato": 0.99,
                "orgao": 0.99,
                "concurso_ref": 0.99,
                "cargo": 0.99,
                "pessoas": 0.99,
            },
        )
        ext_tse = ActExtraction(
            tipo_ato=ActType.TORNAR_SEM_EFEITO,
            orgao=ext_nomeacao.orgao,
            concurso_ref=ext_nomeacao.concurso_ref,
            cargo=ext_nomeacao.cargo,
            pessoas=[
                PersonExtraction(
                    nome=f"CANDIDATO BETA {suffix}", classificacao=2, tipo_vaga=VacancyType.AMPLA
                )
            ],
            ato_referenciado="Portaria anterior",
            data_publicacao=date(2026, 12, 12),
            trecho_fonte="Torna sem efeito a nomeacao de CANDIDATO BETA.",
            confianca={"tipo_ato": 0.99},
        )

        ampla_id = parse_track_identity(ext_nomeacao, VacancyType.AMPLA)
        with SqlAlchemyPipelineUnitOfWork(session_factory) as lock_uow:
            seeded_track = lock_uow.acquire_track_lock(ampla_id)
            # Also prove distinct specialties & same-4-char-prefix agencies do NOT collide on track_slug
            spec_a = lock_uow.acquire_track_lock(
                parse_track_identity(
                    ext_nomeacao.model_copy(update={"cargo": "Analista - Enfermagem - DF"}),
                    VacancyType.AMPLA,
                )
            )
            spec_b = lock_uow.acquire_track_lock(
                parse_track_identity(
                    ext_nomeacao.model_copy(update={"cargo": "Analista - Farmacia - DF"}),
                    VacancyType.AMPLA,
                )
            )
            agency_b = lock_uow.acquire_track_lock(
                parse_track_identity(
                    ext_nomeacao.model_copy(update={"orgao": f"Ministerio Beta {suffix}"}),
                    VacancyType.AMPLA,
                )
            )
            assert (
                len(
                    {
                        seeded_track.track_slug,
                        spec_a.track_slug,
                        spec_b.track_slug,
                        agency_b.track_slug,
                    }
                )
                == 4
            )
            lock_uow.commit()

        track_uuid = uuid.UUID(seeded_track.track_id)
        with session_factory() as seed_session:
            src = SourceModel(adapter_key=f"dou_inlabs_{suffix}", name="DOU INLABS Test")
            seed_session.add(src)
            seed_session.flush()

            ed1 = EditionModel(
                source_id=src.id,
                section="DO2",
                publication_date=date(2026, 12, 11),
                official_url="https://www.in.gov.br/web/dou/-/ed1",
                content_hash=f"hash1_{suffix}",
                original_object_key=f"dou/ed1_{suffix}.zip",
                ingestion_status="completed",
            )
            ed2 = EditionModel(
                source_id=src.id,
                section="DO2",
                publication_date=date(2026, 12, 12),
                official_url="https://www.in.gov.br/web/dou/-/ed2",
                content_hash=f"hash2_{suffix}",
                original_object_key=f"dou/ed2_{suffix}.zip",
                ingestion_status="completed",
            )
            seed_session.add_all([ed1, ed2])
            seed_session.flush()

            act1 = ActModel(
                edition_id=ed1.id,
                stable_key=f"stable1_{suffix}",
                article_id="art-1",
                act_hint="nomeacao",
                official_url="https://www.in.gov.br/web/dou/-/act1",
                source_excerpt=ext_nomeacao.trecho_fonte,
                normalized_text=ext_nomeacao.trecho_fonte,
                extraction_status="completed",
                quality_decision=QualityDecision.AUTO_APPROVED.value,
            )
            act2 = ActModel(
                edition_id=ed2.id,
                stable_key=f"stable2_{suffix}",
                article_id="art-2",
                act_hint="tornar_sem_efeito",
                official_url="https://www.in.gov.br/web/dou/-/act2",
                source_excerpt=ext_tse.trecho_fonte,
                normalized_text=ext_tse.trecho_fonte,
                extraction_status="completed",
                quality_decision=QualityDecision.REVIEWER_APPROVED.value,
            )
            seed_session.add_all([act1, act2])
            seed_session.flush()

            seed_session.add_all(
                [
                    ExtractionModel(
                        act_id=act1.id,
                        schema_version="v1.0.0",
                        prompt_version="extract-dou-v1.0.0",
                        model_key="gemini-3.5-flash-lite",
                        payload=ext_nomeacao.model_dump(mode="json"),
                        field_confidence=ext_nomeacao.confianca,
                    ),
                    ExtractionModel(
                        act_id=act2.id,
                        schema_version="v1.0.0",
                        prompt_version="extract-dou-v1.0.0",
                        model_key="gemini-4-hydrogen",
                        payload=ext_tse.model_dump(mode="json"),
                        field_confidence=ext_tse.confianca,
                    ),
                ]
            )

            active_user = UserModel(email=f"Active.{suffix}@example.com")
            deleted_user = UserModel(
                email=f"Deleted.{suffix}@example.com",
                deleted_at=datetime.now(UTC),
            )
            seed_session.add_all([active_user, deleted_user])
            seed_session.flush()

            seed_session.add_all(
                [
                    SubscriptionModel(
                        user_id=active_user.id,
                        track_id=track_uuid,
                        rank=2,
                        approaching_threshold=3,
                    ),
                    SubscriptionModel(
                        user_id=deleted_user.id,
                        track_id=track_uuid,
                        rank=2,
                        approaching_threshold=3,
                        is_active=True,
                    ),
                ]
            )
            seed_session.commit()
            act1_id = str(act1.id)
            act2_id = str(act2.id)
            deleted_user_uuid = deleted_user.id

        svc = QueueApplicationService(lambda: SqlAlchemyPipelineUnitOfWork(session_factory))

        # 1. Apply auto-approved multi-track nomeacao (ampla + PcD) + verify idempotent replay
        r1 = svc.apply_approved_act(act1_id)
        assert r1.movements_written == 3
        assert len(r1.track_ids) == 2
        # Only active_user gets alerted; soft-deleted user MUST NOT receive outbox events
        assert r1.outbox_events_written == 3  # 2 ISR (PcD + ampla) + 1 active_user alert

        replay = svc.apply_approved_act(act1_id)
        assert replay.already_applied is True
        assert replay.movements_written == 0
        assert replay.outbox_events_written == 0

        # 2. Apply reviewer-approved tornar_sem_efeito -> reverts rank 2 back to 1
        r2 = svc.apply_approved_act(act2_id)
        assert r2.movements_written == 1
        assert r2.last_called_rank == 1

        with session_factory() as verify_session:
            track_row = verify_session.execute(
                select(TrackModel).where(TrackModel.id == track_uuid)
            ).scalar_one()
            assert track_row.identity_key == build_track_identity_key(ampla_id)
            assert track_row.last_called_rank == 1
            assert track_row.total_appointed == 1

            entries = (
                verify_session.execute(
                    select(QueueEntryModel)
                    .where(QueueEntryModel.track_id == track_uuid)
                    .order_by(QueueEntryModel.seq.asc())
                )
                .scalars()
                .all()
            )
            assert len(entries) == 3
            assert entries[2].state == "reverted"
            assert entries[2].reverses_entry_id == entries[1].id

            outbox = (
                verify_session.execute(
                    select(OutboxEventModel).where(OutboxEventModel.track_id == track_uuid)
                )
                .scalars()
                .all()
            )
            assert len(outbox) == 4  # act1(isr + active alert) + act2(isr + active reversal)
            assert all(ev.user_id != deleted_user_uuid for ev in outbox)

        # 3. Verify PostgresExtractionCache round-trip & duplicate put idempotency
        pg_cache = PostgresExtractionCache(session_factory)
        cache_key = uuid.uuid4().hex + uuid.uuid4().hex
        assert pg_cache.get(cache_key) is None
        inv = LlmInvocationResult(
            model_key="gemini-3.5-flash-lite",
            prompt_version="extract-dou-v1.0.0",
            schema_version="v1.0.0",
            extraction=ext_nomeacao,
            cost_usd=0.0012,
            latency_ms=140,
        )
        pg_cache.put(cache_key, inv)
        pg_cache.put(cache_key, inv)  # duplicate put must not fail or duplicate row
        cached = pg_cache.get(cache_key)
        assert cached is not None
        assert cached.cache_hit is True
        assert cached.extraction == ext_nomeacao
    finally:
        engine.dispose()
