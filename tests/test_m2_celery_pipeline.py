"""Offline TDD tests for DailyPipelineService, Celery app configuration, and worker tasks."""

from __future__ import annotations

import io
import zipfile
from datetime import date
from pathlib import Path
from unittest.mock import patch

import pytest

from minhavez.adapters.extraction_cache import InMemoryExtractionCache
from minhavez.adapters.inlabs import InlabsXmlParser
from minhavez.adapters.local_storage import LocalObjectStorage
from minhavez.adapters.r2_storage import R2ObjectStorage
from minhavez.adapters.workers import tasks as worker_tasks
from minhavez.adapters.workers.celery_app import celery_app as default_celery_app
from minhavez.adapters.workers.celery_app import create_celery_app
from minhavez.adapters.workers.runtime import (
    build_pipeline_service_from_env,
    build_storage_from_env,
    clear_runtime_engine_cache,
    get_cached_session_factory,
)
from minhavez.application.daily_pipeline import DailyPipelineService
from minhavez.application.extraction import TieredExtractionService
from minhavez.cli import _run_local_pipeline
from minhavez.domain.errors import (
    BudgetExceededError,
    SourceAuthError,
    SourceFormatError,
    SourceUnavailableError,
    StorageIntegrityError,
)
from minhavez.domain.extraction import ActExtraction, ActType, PersonExtraction, VacancyType
from minhavez.domain.models import (
    CandidateActHint,
    GazetteSection,
    RawEditionArtifact,
    SegmentedAct,
    TriageDisposition,
)
from minhavez.domain.ports import (
    ApplyActResult,
    EditionIngestStageResult,
    ExtractActStageResult,
    LlmInvocationResult,
    PersistedActForExtraction,
)
from minhavez.domain.queue import (
    ExtractionStatus,
    IngestionStatus,
    QualityDecision,
)
from minhavez.domain.segmentation import compute_sha256


def _sample_zip_bytes() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(
            "101.xml",
            (
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<xml><article id="art-nom" artType="Portaria" artCategory="Orgao Alpha" '
                'pubDate="11/12/2026" editionNumber="238" numberPage="1" '
                'pdfPage="https://www.in.gov.br/web/dou/-/art-nom">'
                '<body xml:space="preserve">'
                "<Identifica>PORTARIA N 10 (Edital 01/2026)</Identifica>"
                "<Texto>&lt;p&gt;Concurso publico Edital 01/2026: Resolve nomear CANDIDATO ALFA (1o), ampla concorrencia.&lt;/p&gt;</Texto>"
                "</body></article></xml>"
            ),
        )
    return buf.getvalue()


class _FakePipelineRepo:
    def __init__(self) -> None:
        self.runs: list[dict[str, object]] = []
        self.editions: dict[tuple[str, str, str, str], str] = {}
        self.edition_status: dict[str, IngestionStatus] = {}
        self.acts_by_key: dict[tuple[str, str], PersistedActForExtraction] = {}
        self.acts_by_id: dict[str, PersistedActForExtraction] = {}
        self.extractions_recorded: list[tuple[str, ExtractionStatus, QualityDecision]] = []

    def start_pipeline_run(
        self,
        *,
        edition_id: str | None,
        correlation_id: str,
        stage: str,
        metadata_json: dict[str, object] | None = None,
    ) -> str:
        run_id = f"run-{len(self.runs) + 1}"
        self.runs.append(
            {
                "run_id": run_id,
                "edition_id": edition_id,
                "correlation_id": correlation_id,
                "stage": stage,
                "status": "started",
                "metadata": metadata_json or {},
            }
        )
        return run_id

    def finish_pipeline_run(
        self,
        run_id: str,
        *,
        status: str,
        edition_id: str | None = None,
        error_message: str | None = None,
        metadata_json: dict[str, object] | None = None,
    ) -> None:
        for run in self.runs:
            if run["run_id"] == run_id:
                run["status"] = status
                run["error_message"] = error_message
                if edition_id is not None:
                    run["edition_id"] = edition_id
                if metadata_json is not None:
                    existing = run.get("metadata")
                    merged = {**(existing if isinstance(existing, dict) else {}), **metadata_json}
                    run["metadata"] = merged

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
        del source_name, official_url, object_key, article_count
        key = (adapter_key, section.value, publication_date.isoformat(), content_hash)
        if key in self.editions:
            return self.editions[key], False
        ed_id = f"ed-{len(self.editions) + 1}"
        self.editions[key] = ed_id
        self.edition_status[ed_id] = IngestionStatus.NEW
        return ed_id, True

    def persist_segmented_acts(self, edition_id: str, acts: list[SegmentedAct]) -> list[str]:
        pending_ids: list[str] = []
        for act in acts:
            if act.disposition not in {
                TriageDisposition.RELEVANT,
                TriageDisposition.NEEDS_LLM_TRIAGE,
            }:
                continue
            k = (edition_id, act.stable_key)
            if k not in self.acts_by_key:
                act_id = f"act-{len(self.acts_by_id) + 1}"
                rec = PersistedActForExtraction(
                    act_id=act_id,
                    edition_id=edition_id,
                    section=GazetteSection.DO2,
                    publication_date=act.publication_date,
                    official_url=act.official_url,
                    normalized_text=act.normalized_text,
                    act_hint=act.act_hint,
                    layout_flags=list(act.layout_flags),
                    extraction_status=ExtractionStatus.NOT_STARTED,
                    quality_decision=QualityDecision.PENDING_REVIEW,
                    stable_key=act.stable_key,
                )
                self.acts_by_key[k] = rec
                self.acts_by_id[act_id] = rec
            stored = self.acts_by_key[k]
            if (
                stored.extraction_status != ExtractionStatus.COMPLETED
                and stored.quality_decision
                not in {QualityDecision.REVIEWER_APPROVED, QualityDecision.REJECTED}
            ):
                pending_ids.append(stored.act_id)
        return pending_ids

    def mark_edition_ingestion_status(self, edition_id: str, status: IngestionStatus) -> None:
        self.edition_status[edition_id] = status

    def get_act_for_extraction(self, act_id: str) -> PersistedActForExtraction | None:
        return self.acts_by_id.get(act_id)

    def record_extraction_and_update_act(
        self,
        *,
        act_id: str,
        cache_key: str | None,
        invocation: LlmInvocationResult,
        validation: object | None,
        extraction_status: ExtractionStatus,
        quality_decision: QualityDecision,
    ) -> None:
        del cache_key, invocation, validation
        rec = self.acts_by_id[act_id]
        self.acts_by_id[act_id] = rec.model_copy(
            update={
                "extraction_status": extraction_status,
                "quality_decision": quality_decision,
            }
        )
        self.acts_by_key[(rec.edition_id, rec.stable_key)] = self.acts_by_id[act_id]
        self.extractions_recorded.append((act_id, extraction_status, quality_decision))

    def count_editions_and_acts(self) -> tuple[int, int]:
        return len(self.editions), len(self.acts_by_id)


class _StubSource:
    adapter_key = "dou_inlabs"

    def __init__(self, artifact: RawEditionArtifact | None) -> None:
        self._artifact = artifact

    def fetch_edition(
        self, publication_date: date, section: GazetteSection = GazetteSection.DO2
    ) -> RawEditionArtifact | None:
        del publication_date, section
        return self._artifact


class _StubQueueService:
    def __init__(self) -> None:
        self.applied_ids: list[str] = []

    def apply_approved_act(self, act_id: str) -> ApplyActResult:
        self.applied_ids.append(act_id)
        return ApplyActResult(
            act_id=act_id, track_id="track-1", track_ids=["track-1"], movements_written=1
        )


def test_daily_pipeline_service_stages_checkpoints_and_failure_paths(
    tmp_path: Path,
) -> None:
    repo = _FakePipelineRepo()
    storage = LocalObjectStorage(tmp_path / "storage")
    zip_bytes = _sample_zip_bytes()
    artifact = RawEditionArtifact(
        source_key="dou_inlabs",
        section=GazetteSection.DO2,
        publication_date=date(2026, 12, 11),
        official_url="https://www.in.gov.br/web/dou",
        filename="2026-12-11-DO2.zip",
        content_type="application/zip",
        content_hash=compute_sha256(zip_bytes),
        raw_bytes=zip_bytes,
    )

    class _StubLlm:
        def __init__(self) -> None:
            self.calls = 0
            self.fail = False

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
            self.calls += 1
            if self.fail:
                raise SourceUnavailableError("transient gemini outage")
            return LlmInvocationResult(
                model_key=model_key,
                prompt_version=prompt_version,
                schema_version=schema_version,
                extraction=ActExtraction(
                    tipo_ato=ActType.NOMEACAO,
                    orgao="Orgao Alpha",
                    concurso_ref="Edital 01/2026",
                    cargo="Analista - DF",
                    pessoas=[
                        PersonExtraction(
                            nome="CANDIDATO ALFA", classificacao=1, tipo_vaga=VacancyType.AMPLA
                        )
                    ],
                    data_publicacao=publication_date,
                    trecho_fonte="Resolve nomear CANDIDATO ALFA (1o), ampla concorrencia.",
                    confianca={
                        "tipo_ato": 0.99,
                        "orgao": 0.99,
                        "concurso_ref": 0.99,
                        "cargo": 0.99,
                        "pessoas": 0.99,
                    },
                ),
                cost_usd=0.001,
                latency_ms=50,
            )

    llm = _StubLlm()
    extractor_svc = TieredExtractionService(extractor=llm, cache=InMemoryExtractionCache())
    queue_svc = _StubQueueService()

    # 1. Non-publication day succeeds cleanly without error
    no_pub_svc = DailyPipelineService(
        source=_StubSource(None),
        storage=storage,
        parser=InlabsXmlParser(),
        repo=repo,
        extraction_service=extractor_svc,
        queue_service=queue_svc,  # type: ignore[arg-type]
    )
    non_pub = no_pub_svc.ingest_date(
        date(2026, 12, 13), GazetteSection.DO2, correlation_id="corr-0"
    )
    assert non_pub.published is False
    assert repo.runs[-1]["status"] == "completed"

    # 2. Ingest real artifact -> 1 edition, 1 relevant act -> idempotent replay
    svc = DailyPipelineService(
        source=_StubSource(artifact),
        storage=storage,
        parser=InlabsXmlParser(),
        repo=repo,
        extraction_service=extractor_svc,
        queue_service=queue_svc,  # type: ignore[arg-type]
    )
    ing1 = svc.ingest_date(date(2026, 12, 11), GazetteSection.DO2, correlation_id="corr-1")
    assert ing1.published is True
    assert ing1.newly_persisted_edition is True
    assert len(ing1.act_ids_pending_extraction) == 1
    act_id = ing1.act_ids_pending_extraction[0]

    # 3. Transient LLM error records retryable_failure and re-raises
    llm.fail = True
    with pytest.raises(SourceUnavailableError):
        svc.extract_act(act_id, correlation_id="corr-1")
    last_status = str(repo.runs[-1].get("status"))
    assert last_status == "retryable_failure"

    # 4. Retry succeeds -> auto-approved + idempotent checkpoint skips duplicate call
    llm.fail = False
    ext_res = svc.extract_act(act_id, correlation_id="corr-1")
    assert ext_res.already_completed is False
    assert ext_res.extraction_status == ExtractionStatus.COMPLETED
    assert ext_res.quality_decision == QualityDecision.AUTO_APPROVED
    assert llm.calls == 2

    replay_ext = svc.extract_act(act_id, correlation_id="corr-1")
    assert replay_ext.already_completed is True
    assert llm.calls == 2

    # 5. Apply approved act -> queue updated + run completed
    app_res = svc.apply_approved_act(act_id, correlation_id="corr-1")
    assert app_res.track_id == "track-1"
    assert queue_svc.applied_ids == [act_id]


def test_celery_app_config_and_zero_pii_eager_task_orchestration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = create_celery_app(broker_url="memory://", result_backend="cache+memory://")
    assert app.conf.task_serializer == "json"
    assert list(app.conf.accept_content) == ["json"]
    assert app.conf.result_serializer == "json"
    assert app.conf.task_acks_late is True
    assert app.conf.timezone == "America/Sao_Paulo"
    assert "ingest-dou-do2-morning" in app.conf.beat_schedule
    assert "ingest-dou-do2-afternoon" in app.conf.beat_schedule

    monkeypatch.setitem(default_celery_app.conf, "task_always_eager", True)
    monkeypatch.setitem(default_celery_app.conf, "task_store_eager_result", False)
    calls: list[str] = []

    class _FakeRuntime:
        def ingest_date(
            self, publication_date: date, section: GazetteSection, *, correlation_id: str
        ) -> EditionIngestStageResult:
            del publication_date, section, correlation_id
            calls.append("ingest")
            return EditionIngestStageResult(
                source_key="dou_inlabs",
                section=GazetteSection.DO2,
                publication_date=date(2026, 12, 11),
                published=True,
                edition_id="ed-1",
                act_ids_pending_extraction=["act-auto", "act-review"],
            )

        def extract_act(self, act_id: str, *, correlation_id: str) -> ExtractActStageResult:
            del correlation_id
            calls.append(f"extract:{act_id}")
            decision = (
                QualityDecision.AUTO_APPROVED
                if act_id == "act-auto"
                else QualityDecision.PENDING_REVIEW
            )
            return ExtractActStageResult(
                act_id=act_id,
                extraction_status=ExtractionStatus.COMPLETED,
                quality_decision=decision,
            )

        def apply_approved_act(self, act_id: str, *, correlation_id: str) -> ApplyActResult:
            del correlation_id
            calls.append(f"apply:{act_id}")
            return ApplyActResult(
                act_id=act_id, track_id="t-1", track_ids=["t-1"], movements_written=1
            )

    with (
        patch.object(worker_tasks, "celery_app", app),
        patch.object(worker_tasks, "build_pipeline_service_from_env", return_value=_FakeRuntime()),
    ):
        result = worker_tasks.ingest_daily_edition.apply(
            kwargs={"publication_date": "2026-12-11", "section": "DO2", "correlation_id": "corr-x"}
        ).get()

    assert result["acts_enqueued"] == 2
    assert calls == ["ingest", "extract:act-auto", "apply:act-auto", "extract:act-review"]
    # Zero candidate names in result payload
    assert "nome" not in str(result).lower()
    assert CandidateActHint.NOMEACAO.value not in str(calls)


def test_extract_act_preserves_layout_flags_terminal_decisions_schema_invalid_and_db_audit(
    tmp_path: Path,
) -> None:
    repo = _FakePipelineRepo()
    storage = LocalObjectStorage(tmp_path / "storage")

    observed_models: list[str] = []

    class _ModelRecordingLlm:
        def __init__(self) -> None:
            self.return_none = False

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
            del act_text, system_prompt
            observed_models.append(model_key)
            if self.return_none:
                return LlmInvocationResult(
                    model_key=model_key,
                    prompt_version=prompt_version,
                    schema_version=schema_version,
                    error="schema error",
                )
            return LlmInvocationResult(
                model_key=model_key,
                prompt_version=prompt_version,
                schema_version=schema_version,
                extraction=ActExtraction(
                    tipo_ato=ActType.NOMEACAO,
                    orgao="Orgao Table",
                    concurso_ref="Edital 01/2026",
                    cargo="Analista - DF",
                    pessoas=[
                        PersonExtraction(
                            nome="CANDIDATO TABELA", classificacao=1, tipo_vaga=VacancyType.AMPLA
                        )
                    ],
                    data_publicacao=publication_date,
                    trecho_fonte="Resolve nomear CANDIDATO TABELA (1) em tabela.",
                    confianca={
                        "tipo_ato": 0.99,
                        "orgao": 0.99,
                        "concurso_ref": 0.99,
                        "cargo": 0.99,
                        "pessoas": 0.99,
                    },
                ),
            )

    llm = _ModelRecordingLlm()
    svc = DailyPipelineService(
        source=None,
        storage=storage,
        parser=InlabsXmlParser(),
        repo=repo,
        extraction_service=TieredExtractionService(
            extractor=llm,
            cache=InMemoryExtractionCache(),
            small_model="gemini-3.5-flash-lite",
            large_model="gemini-4-hydrogen",
        ),
    )

    # 1. Complex layout_flags routes nomeacao directly to large_model
    repo.acts_by_id["act-table"] = PersistedActForExtraction(
        act_id="act-table",
        edition_id="ed-1",
        section=GazetteSection.DO2,
        publication_date=date(2026, 12, 11),
        official_url="https://www.in.gov.br/web/dou/-/1",
        normalized_text="Resolve nomear CANDIDATO TABELA (1) em tabela.",
        act_hint=CandidateActHint.NOMEACAO,
        layout_flags=["contains_html_table"],
        extraction_status=ExtractionStatus.NOT_STARTED,
        quality_decision=QualityDecision.PENDING_REVIEW,
        stable_key="st-table-0000000000000001",
    )
    res_table = svc.extract_act("act-table", correlation_id="c-table")
    assert observed_models == ["gemini-4-hydrogen"]
    assert res_table.quality_decision == QualityDecision.AUTO_APPROVED

    # 2. Human-REJECTED act even with extraction_status=SCHEMA_INVALID is NOT re-run/overwritten
    repo.acts_by_id["act-rejected"] = PersistedActForExtraction(
        act_id="act-rejected",
        edition_id="ed-1",
        section=GazetteSection.DO2,
        publication_date=date(2026, 12, 11),
        official_url="https://www.in.gov.br/web/dou/-/2",
        normalized_text="Resolve nomear CANDIDATO REJEITADO.",
        act_hint=CandidateActHint.NOMEACAO,
        layout_flags=[],
        extraction_status=ExtractionStatus.SCHEMA_INVALID,
        quality_decision=QualityDecision.REJECTED,
        stable_key="st-rej-000000000000000002",
    )
    res_rej = svc.extract_act("act-rejected", correlation_id="c-rej")
    assert res_rej.already_completed is True
    assert observed_models == ["gemini-4-hydrogen"]

    # 3. SCHEMA_INVALID extraction sets pending_review and is re-tried on next call
    llm.return_none = True
    repo.acts_by_id["act-schema"] = PersistedActForExtraction(
        act_id="act-schema",
        edition_id="ed-1",
        section=GazetteSection.DO2,
        publication_date=date(2026, 12, 11),
        official_url="https://www.in.gov.br/web/dou/-/3",
        normalized_text="Texto ambiguo.",
        act_hint=CandidateActHint.NOMEACAO,
        layout_flags=[],
        extraction_status=ExtractionStatus.NOT_STARTED,
        quality_decision=QualityDecision.PENDING_REVIEW,
        stable_key="st-schema-0000000000000003",
    )
    res_schema = svc.extract_act("act-schema", correlation_id="c-schema")
    assert res_schema.extraction_status == ExtractionStatus.SCHEMA_INVALID
    assert res_schema.quality_decision == QualityDecision.PENDING_REVIEW

    # 4. DB failure inside record_extraction_and_update_act finishes pipeline_run as terminal_failure
    def fail_db(**kwargs: object) -> None:
        del kwargs
        raise RuntimeError("db write lost")

    repo.record_extraction_and_update_act = fail_db  # type: ignore[method-assign]
    with pytest.raises(RuntimeError, match="db write lost"):
        svc.extract_act("act-schema", correlation_id="c-err")
    assert repo.runs[-1]["status"] == "terminal_failure"

    # 5. ingest_artifact audits corrupt ZIP parse failure in pipeline_runs & finish preserves keys
    bad_zip = b"not-a-zip"
    with pytest.raises(SourceFormatError):
        svc.ingest_artifact(
            RawEditionArtifact(
                source_key="dou_inlabs",
                section=GazetteSection.DO2,
                publication_date=date(2026, 12, 11),
                official_url="https://www.in.gov.br/web/dou/-/bad",
                filename="2026-12-11-DO2.zip",
                content_type="application/zip",
                content_hash=compute_sha256(bad_zip),
                raw_bytes=bad_zip,
            ),
            correlation_id="c-badzip",
        )
    assert repo.runs[-1]["stage"] == "ingest_artifact"
    assert repo.runs[-1]["status"] == "terminal_failure"
    meta = repo.runs[-1]["metadata"]
    assert isinstance(meta, dict) and meta.get("section") == "DO2"


def test_runtime_wiring_celery_prod_guards_task_retries_and_cli_runner(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    # 1. Engine pooling reuse + clean disposal
    f1 = get_cached_session_factory("postgresql://u:p@localhost:5432/db1")
    f2 = get_cached_session_factory("postgresql+psycopg://u:p@localhost:5432/db1")
    assert f1 is f2
    clear_runtime_engine_cache()

    # 2. Missing DATABASE_URL fails closed
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(RuntimeError, match="DATABASE_URL"):
        build_pipeline_service_from_env()

    # 3. build_storage_from_env: partial creds fail closed; prod without R2 fails closed; full R2 selects R2
    monkeypatch.setenv("OBJECT_STORAGE_ENDPOINT", "http://localhost:9000")
    monkeypatch.setenv("OBJECT_STORAGE_BUCKET", "valid-bucket")
    monkeypatch.setenv("OBJECT_STORAGE_ACCESS_KEY", "real-key")
    monkeypatch.setenv("OBJECT_STORAGE_SECRET_KEY", "replace_with_r2_secret_key")
    with pytest.raises(SourceAuthError):
        build_storage_from_env(local_root=tmp_path)

    monkeypatch.setenv("OBJECT_STORAGE_SECRET_KEY", "real-secret")
    assert isinstance(build_storage_from_env(local_root=tmp_path), R2ObjectStorage)

    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("OBJECT_STORAGE_ACCESS_KEY", "replace_with_r2_access_key")
    monkeypatch.setenv("OBJECT_STORAGE_SECRET_KEY", "replace_with_r2_secret_key")
    with pytest.raises(SourceAuthError):
        build_storage_from_env(local_root=tmp_path)

    # 4. Production Celery app requires explicit TLS Redis URL
    with pytest.raises(RuntimeError, match="rediss://"):
        create_celery_app(
            broker_url="redis://redis.internal:6379/0",
            result_backend="rediss://redis.internal:6379/1",
        )
    with pytest.raises(RuntimeError, match="CELERY_BROKER_URL"):
        create_celery_app()

    # 5. Task retry policy: SourceUnavailableError retries with exponential backoff; terminal errors propagate
    class _RetryRecorder:
        def retry(self, *, exc: Exception, countdown: int) -> None:
            raise RuntimeError(f"retried:{type(exc).__name__}:{countdown}")

    class _ErrRuntime:
        def __init__(self, exc: Exception) -> None:
            self.exc = exc

        def ingest_date(self, *args: object, **kwargs: object) -> None:
            del args, kwargs
            raise self.exc

        def extract_act(self, *args: object, **kwargs: object) -> None:
            del args, kwargs
            raise self.exc

    for terminal_exc in (
        SourceAuthError("bad"),
        BudgetExceededError("cap"),
        StorageIntegrityError("tamper"),
    ):
        with (
            patch.object(
                worker_tasks,
                "build_pipeline_service_from_env",
                return_value=_ErrRuntime(terminal_exc),
            ),
            pytest.raises(type(terminal_exc)),
        ):
            worker_tasks.extract_persisted_act.run(act_id="a1", correlation_id="c1")

    with (
        patch.object(
            worker_tasks,
            "build_pipeline_service_from_env",
            return_value=_ErrRuntime(SourceUnavailableError("503")),
        ),
        patch.object(
            worker_tasks.extract_persisted_act, "retry", side_effect=_RetryRecorder().retry
        ),
        pytest.raises(RuntimeError, match="retried:SourceUnavailableError:60"),
    ):
        worker_tasks.extract_persisted_act.run(act_id="a1", correlation_id="c1")

    # 6. CLI _run_local_pipeline: fail-fast checks, double-prefix clean, empty dir
    with pytest.raises(RuntimeError, match="DATABASE_URL"):
        _run_local_pipeline(
            raw_dir=tmp_path,
            database_url=None,
            storage_dir=tmp_path / "store",
            skip_llm=True,
        )

    monkeypatch.setenv("LLM_API_KEY", "replace_with_gemini_api_key")
    with pytest.raises(RuntimeError, match="LLM_API_KEY"):
        _run_local_pipeline(
            raw_dir=tmp_path,
            database_url="postgresql://u:p@localhost:5432/db",
            storage_dir=tmp_path / "store",
            skip_llm=False,
        )

    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.delenv("OBJECT_STORAGE_ENDPOINT", raising=False)
    empty_dir = tmp_path / "empty_zips"
    empty_dir.mkdir()
    prefixed_dir = tmp_path / "prefixed"
    prefixed_dir.mkdir()
    (prefixed_dir / f"{'a' * 16}_{'b' * 16}_2026-12-11-DO2.zip").write_bytes(_sample_zip_bytes())

    fake_repo = _FakePipelineRepo()
    mock_svc = DailyPipelineService(
        source=None,
        storage=LocalObjectStorage(tmp_path / "cli_store"),
        parser=InlabsXmlParser(),
        repo=fake_repo,
    )
    with patch("minhavez.cli.build_pipeline_service_from_env", return_value=mock_svc):
        res_empty = _run_local_pipeline(
            raw_dir=empty_dir,
            database_url="postgresql://u:p@localhost:5432/db",
            storage_dir=tmp_path / "cli_store",
            skip_llm=True,
        )
        assert res_empty["zips_processed"] == 0

        res_prefixed = _run_local_pipeline(
            raw_dir=prefixed_dir,
            database_url="postgresql://u:p@localhost:5432/db",
            storage_dir=tmp_path / "cli_store",
            skip_llm=True,
        )
        assert res_prefixed["zips_processed"] == 1
        assert res_prefixed["editions_created"] == 1
