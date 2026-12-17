"""Live Docker Compose integration tests for Redis 7 + Celery + PostgreSQL 16 pipeline.

Skips cleanly in offline CI runs when local Docker Postgres/Redis containers are stopped;
run `make docker-up && make test-db` locally to execute end-to-end.
"""

from __future__ import annotations

import io
import os
import uuid
import zipfile
from datetime import date
from pathlib import Path

import pytest
import redis
from alembic import command
from alembic.config import Config
from sqlalchemy import select, text

from minhavez.adapters.db import (
    PostgresExtractionCache,
    SqlAlchemyDailyPipelineRepository,
    SqlAlchemyPipelineUnitOfWork,
    create_db_engine,
    create_session_factory,
)
from minhavez.adapters.db.models import (
    ActModel,
    OutboxEventModel,
    PipelineRunModel,
    QueueEntryModel,
)
from minhavez.adapters.inlabs import InlabsXmlParser
from minhavez.adapters.local_storage import LocalObjectStorage
from minhavez.adapters.workers.celery_app import create_celery_app
from minhavez.application.daily_pipeline import DailyPipelineService
from minhavez.application.extraction import TieredExtractionService
from minhavez.application.queue_pipeline import QueueApplicationService
from minhavez.domain.extraction import ActExtraction, ActType, PersonExtraction, VacancyType
from minhavez.domain.models import GazetteSection, RawEditionArtifact
from minhavez.domain.ports import LlmInvocationResult
from minhavez.domain.queue import QualityDecision
from minhavez.domain.segmentation import compute_sha256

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

    client = redis.Redis.from_url(redis_url, socket_connect_timeout=2.0)
    try:
        assert client.ping() is True
    except Exception as exc:
        pytest.skip(f"Redis 7 not reachable: {type(exc).__name__}")
    finally:
        client.close()

    return db_url, redis_url


def _synthetic_mixed_zip(suffix: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(
            "101.xml",
            (
                '<?xml version="1.0" encoding="UTF-8"?>'
                f'<xml><article id="nom-{suffix}" artType="Portaria" artCategory="Orgao {suffix}" '
                'pubDate="11/12/2026" editionNumber="238" numberPage="1" '
                f'pdfPage="https://www.in.gov.br/web/dou/-/nom-{suffix}">'
                '<body xml:space="preserve">'
                f"<Identifica>PORTARIA {suffix} (Edital 01/2026)</Identifica>"
                f"<Texto>&lt;p&gt;Concurso publico Edital 01/2026 {suffix}: "
                f"Resolve nomear CANDIDATO LIVE {suffix} (1o), ampla concorrencia.&lt;/p&gt;</Texto>"
                "</body></article></xml>"
            ),
        )
        zf.writestr(
            "102.xml",
            (
                '<?xml version="1.0" encoding="UTF-8"?>'
                f'<xml><article id="ret-{suffix}" artType="Retificação" artCategory="Orgao {suffix}" '
                'pubDate="11/12/2026" editionNumber="238" numberPage="2" '
                f'pdfPage="https://www.in.gov.br/web/dou/-/ret-{suffix}">'
                '<body xml:space="preserve">'
                f"<Identifica>RETIFICACAO {suffix} (Edital 01/2026)</Identifica>"
                f"<Texto>&lt;p&gt;Retificacao do Edital 01/2026 {suffix}: onde se le RANK 3, leia-se RANK 4 para CANDIDATO RET {suffix}.&lt;/p&gt;</Texto>"
                "</body></article></xml>"
            ),
        )
    return buf.getvalue()


def test_live_redis_celery_and_postgres_daily_pipeline_end_to_end(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    db_url, redis_url = _live_infra_or_skip()
    monkeypatch.setenv("DATABASE_URL", db_url)
    alembic_cfg = Config("alembic.ini")
    command.upgrade(alembic_cfg, "head")
    command.downgrade(alembic_cfg, "0001_initial_schema")
    command.upgrade(alembic_cfg, "head")

    # 1. Verify live Redis 7 + Celery broker connectivity
    celery_app = create_celery_app(broker_url=redis_url, result_backend=redis_url)
    with celery_app.connection_for_write() as conn:
        conn.ensure_connection(max_retries=1)
        assert conn.connected

    # 2. Verify full DailyPipelineService end-to-end against PostgreSQL 16
    engine = create_db_engine(db_url)
    session_factory = create_session_factory(engine)
    suffix = uuid.uuid4().hex[:10]
    corr_id = f"it-{suffix}"

    class _DeterministicLlm:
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
            del system_prompt
            if "retificacao" in act_text.lower():
                ext = ActExtraction(
                    tipo_ato=ActType.RETIFICACAO,
                    orgao=f"Orgao {suffix}",
                    concurso_ref=f"Edital 01/2026 {suffix}",
                    cargo="Analista - DF",
                    pessoas=[
                        PersonExtraction(
                            nome=f"CANDIDATO RET {suffix}",
                            classificacao=4,
                            tipo_vaga=VacancyType.AMPLA,
                        )
                    ],
                    ato_referenciado="Portaria anterior",
                    data_publicacao=publication_date,
                    trecho_fonte=f"Retificacao do Edital 01/2026 {suffix}: onde se le RANK 3, leia-se RANK 4 para CANDIDATO RET {suffix}.",
                    confianca={"tipo_ato": 0.99},
                )
            else:
                ext = ActExtraction(
                    tipo_ato=ActType.NOMEACAO,
                    orgao=f"Orgao {suffix}",
                    concurso_ref=f"Edital 01/2026 {suffix}",
                    cargo="Analista - DF",
                    pessoas=[
                        PersonExtraction(
                            nome=f"CANDIDATO LIVE {suffix}",
                            classificacao=1,
                            tipo_vaga=VacancyType.AMPLA,
                        )
                    ],
                    data_publicacao=publication_date,
                    trecho_fonte=f"Resolve nomear CANDIDATO LIVE {suffix} (1o), ampla concorrencia.",
                    confianca={
                        "tipo_ato": 0.99,
                        "orgao": 0.99,
                        "concurso_ref": 0.99,
                        "cargo": 0.99,
                        "pessoas": 0.99,
                    },
                )
            return LlmInvocationResult(
                model_key=model_key,
                prompt_version=prompt_version,
                schema_version=schema_version,
                extraction=ext,
                cost_usd=0.001,
                latency_ms=40,
            )

    try:
        repo = SqlAlchemyDailyPipelineRepository(session_factory)
        service = DailyPipelineService(
            source=None,
            storage=LocalObjectStorage(tmp_path / "storage"),
            parser=InlabsXmlParser(),
            repo=repo,
            extraction_service=TieredExtractionService(
                extractor=_DeterministicLlm(),
                cache=PostgresExtractionCache(session_factory),
            ),
            queue_service=QueueApplicationService(
                lambda: SqlAlchemyPipelineUnitOfWork(session_factory)
            ),
        )

        zip_bytes = _synthetic_mixed_zip(suffix)
        artifact = RawEditionArtifact(
            source_key="dou_inlabs",
            section=GazetteSection.DO2,
            publication_date=date(2026, 12, 11),
            official_url=f"https://www.in.gov.br/web/dou/-/ed-{suffix}",
            filename=f"2026-12-11-DO2-{suffix}.zip",
            content_type="application/zip",
            content_hash=compute_sha256(zip_bytes),
            raw_bytes=zip_bytes,
        )

        ing1 = service.ingest_artifact(artifact, correlation_id=corr_id)
        assert ing1.newly_persisted_edition is True
        assert len(ing1.act_ids_pending_extraction) == 2

        # Idempotent replay creates zero duplicate editions/acts
        ing2 = service.ingest_artifact(artifact, correlation_id=corr_id)
        assert ing2.edition_id == ing1.edition_id
        assert ing2.newly_persisted_edition is False
        assert ing2.act_ids_pending_extraction == ing1.act_ids_pending_extraction

        auto_act_id: str | None = None
        review_act_id: str | None = None
        for act_id in ing1.act_ids_pending_extraction:
            ext_res = service.extract_act(act_id, correlation_id=corr_id)
            if ext_res.quality_decision == QualityDecision.AUTO_APPROVED:
                auto_act_id = act_id
            else:
                review_act_id = act_id

            # Checkpoint skips duplicate extraction call
            replay = service.extract_act(act_id, correlation_id=corr_id)
            assert replay.already_completed is True

        assert auto_act_id is not None
        assert review_act_id is not None

        # Auto-approved nomeacao mutates queue & outbox cleanly
        app_res = service.apply_approved_act(auto_act_id, correlation_id=corr_id)
        assert app_res.movements_written == 1
        assert app_res.outbox_events_written == 1  # ISR revalidation

        # Retificacao remains pending_review and fails closed if applied prematurely
        with pytest.raises(ValueError, match="approved"):
            service.apply_approved_act(review_act_id, correlation_id=corr_id)

        with session_factory() as verify_session:
            act_uuids = [uuid.UUID(auto_act_id), uuid.UUID(review_act_id)]
            acts = (
                verify_session.execute(select(ActModel).where(ActModel.id.in_(act_uuids)))
                .scalars()
                .all()
            )
            by_id = {str(a.id): a for a in acts}
            assert by_id[auto_act_id].domain_effect == "applied"
            assert by_id[review_act_id].domain_effect == "not_applied"

            movs = (
                verify_session.execute(
                    select(QueueEntryModel).where(
                        QueueEntryModel.source_act_id == uuid.UUID(auto_act_id)
                    )
                )
                .scalars()
                .all()
            )
            assert len(movs) == 1

            outbox = (
                verify_session.execute(
                    select(OutboxEventModel).where(
                        OutboxEventModel.act_id == uuid.UUID(auto_act_id)
                    )
                )
                .scalars()
                .all()
            )
            assert len(outbox) == 1

            runs = (
                verify_session.execute(
                    select(PipelineRunModel).where(PipelineRunModel.correlation_id == corr_id)
                )
                .scalars()
                .all()
            )
            assert len(runs) >= 6
            # Verify metadata merge in finish_pipeline_run preserved start metadata
            ingest_runs = [r for r in runs if r.stage == "ingest_artifact"]
            assert ingest_runs
            assert ingest_runs[0].metadata_json.get("section") == "DO2"
            assert "total_segmented" in ingest_runs[0].metadata_json

            # Mark review_act_id REJECTED and verify persist_segmented_acts does not re-queue it
            review_uuid = uuid.UUID(review_act_id)
            rev_row = verify_session.get(ActModel, review_uuid)
            assert rev_row is not None
            rev_row.quality_decision = QualityDecision.REJECTED.value
            verify_session.commit()

        ing_after_reject = service.ingest_artifact(artifact, correlation_id=corr_id)
        assert review_act_id not in ing_after_reject.act_ids_pending_extraction
        assert repo.get_today_spend_usd(date(2026, 12, 11)) >= 0.0
    finally:
        engine.dispose()
