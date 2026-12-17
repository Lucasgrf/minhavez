"""Environment-based runtime factory wiring storage, PostgreSQL, Gemini, and pipeline."""

from __future__ import annotations

import os
import threading
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from celery.signals import worker_process_shutdown
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from minhavez.adapters.db import (
    PostgresExtractionCache,
    SqlAlchemyDailyPipelineRepository,
    SqlAlchemyOutboxRepository,
    SqlAlchemyPipelineUnitOfWork,
    create_db_engine,
    create_session_factory,
    normalize_database_url,
)
from minhavez.adapters.gemini import GeminiExtractorAdapter
from minhavez.adapters.inlabs import InlabsDouCollector, InlabsXmlParser
from minhavez.adapters.local_storage import LocalObjectStorage
from minhavez.adapters.notifications import (
    DevNullEmailAdapter,
    NextJsRevalidationAdapter,
    NoopRevalidationAdapter,
    ResendEmailAdapter,
)
from minhavez.adapters.r2_storage import R2ObjectStorage
from minhavez.application.daily_pipeline import DailyPipelineService
from minhavez.application.extraction import TieredExtractionService
from minhavez.application.outbox import OutboxDispatcherService
from minhavez.application.queue_pipeline import QueueApplicationService
from minhavez.domain.errors import SourceAuthError
from minhavez.domain.ports import (
    EmailSenderPort,
    GazetteSourcePort,
    ObjectStoragePort,
    RevalidationPort,
)

_ENGINE_LOCK = threading.Lock()
_ENGINE_CACHE: dict[str, tuple[Engine, sessionmaker[Session]]] = {}
_BRT = ZoneInfo("America/Sao_Paulo")


def _is_configured(val: str) -> bool:
    cleaned = val.strip()
    return bool(cleaned) and not cleaned.startswith("replace_with_")


def get_cached_session_factory(database_url: str) -> sessionmaker[Session]:
    """Reuse one SQLAlchemy Engine/pool per normalized DB URL across worker invocations."""
    normalized = normalize_database_url(database_url)
    with _ENGINE_LOCK:
        cached = _ENGINE_CACHE.get(normalized)
        if cached is None:
            engine = create_db_engine(normalized)
            factory = create_session_factory(engine)
            _ENGINE_CACHE[normalized] = (engine, factory)
            return factory
        return cached[1]


def clear_runtime_engine_cache() -> None:
    """Dispose all pooled engines and clear cache (used by tests or graceful shutdown)."""
    with _ENGINE_LOCK:
        for engine, _ in _ENGINE_CACHE.values():
            engine.dispose()
        _ENGINE_CACHE.clear()


def _dispose_pools_on_worker_shutdown(**kwargs: object) -> None:
    del kwargs
    clear_runtime_engine_cache()


worker_process_shutdown.connect(_dispose_pools_on_worker_shutdown)


def build_storage_from_env(*, local_root: Path = Path("data/raw")) -> ObjectStoragePort:
    """Select private S3/R2 storage when configured; fail closed on partial or prod config."""
    app_env = os.environ.get("APP_ENV", "development").strip().lower()
    is_prod_like = app_env in {"staging", "production", "prod"}

    endpoint = os.environ.get("OBJECT_STORAGE_ENDPOINT", "")
    bucket = os.environ.get("OBJECT_STORAGE_BUCKET", "")
    access_key = os.environ.get("OBJECT_STORAGE_ACCESS_KEY", "")
    secret_key = os.environ.get("OBJECT_STORAGE_SECRET_KEY", "")

    cred_flags = (_is_configured(access_key), _is_configured(secret_key))
    if cred_flags[0] ^ cred_flags[1]:
        raise SourceAuthError(
            "Partial R2 credentials configured: both ACCESS_KEY and SECRET_KEY are required."
        )

    all_set = all(_is_configured(v) for v in (endpoint, bucket, access_key, secret_key))
    if all_set:
        return R2ObjectStorage(
            bucket=bucket,
            endpoint_url=endpoint,
            access_key=access_key,
            secret_key=secret_key,
        )
    if cred_flags[0] or is_prod_like:
        raise SourceAuthError(
            "Complete OBJECT_STORAGE_ENDPOINT, BUCKET, ACCESS_KEY, and SECRET_KEY are required."
        )
    return LocalObjectStorage(local_root)


def build_pipeline_service_from_env(
    *,
    database_url: str | None = None,
    local_storage_root: Path = Path("data/raw"),
    include_source: bool = True,
    include_llm: bool = True,
) -> DailyPipelineService:
    """Wire DailyPipelineService cleanly from environment configuration (fail-closed DB URL)."""
    resolved_db = (database_url or os.environ.get("DATABASE_URL") or "").strip()
    if not resolved_db:
        raise RuntimeError("DATABASE_URL environment variable is required to build the pipeline.")

    session_factory = get_cached_session_factory(resolved_db)
    repo = SqlAlchemyDailyPipelineRepository(session_factory)
    storage = build_storage_from_env(local_root=local_storage_root)
    queue_service = QueueApplicationService(lambda: SqlAlchemyPipelineUnitOfWork(session_factory))

    source: GazetteSourcePort | None = None
    if include_source:
        email = os.environ.get("DOU_INLABS_EMAIL") or os.environ.get("DOU_INLABS_USERNAME", "")
        password = os.environ.get("DOU_INLABS_PASSWORD", "")
        if _is_configured(email) and _is_configured(password):
            source = InlabsDouCollector(email=email, password=password)

    extraction_service: TieredExtractionService | None = None
    if include_llm:
        api_key = os.environ.get("LLM_API_KEY", "")
        if _is_configured(api_key):
            today_spend = repo.get_today_spend_usd(datetime.now(_BRT).date())
            extraction_service = TieredExtractionService(
                extractor=GeminiExtractorAdapter(api_key=api_key),
                cache=PostgresExtractionCache(session_factory),
                small_model=os.environ.get("LLM_SMALL_MODEL", "gemini-3.5-flash-lite"),
                large_model=os.environ.get("LLM_LARGE_MODEL", "gemini-4-hydrogen"),
                daily_budget_usd=float(os.environ.get("LLM_DAILY_BUDGET_USD", "1.00")),
                initial_spend_usd=today_spend,
            )

    return DailyPipelineService(
        source=source,
        storage=storage,
        parser=InlabsXmlParser(),
        repo=repo,
        extraction_service=extraction_service,
        queue_service=queue_service,
    )


def build_email_sender_from_env() -> EmailSenderPort:
    """Build Resend email adapter when configured; fail closed in prod-like environments."""
    app_env = os.environ.get("APP_ENV", "development").strip().lower()
    is_prod_like = app_env in {"staging", "production", "prod"}
    api_key = os.environ.get("RESEND_API_KEY", "")
    from_address = os.environ.get("EMAIL_FROM_ADDRESS", "alertas@example.com")
    if _is_configured(api_key):
        return ResendEmailAdapter(api_key=api_key, from_address=from_address)
    if is_prod_like:
        raise SourceAuthError("Valid RESEND_API_KEY is required in staging/production.")
    return DevNullEmailAdapter()


def build_revalidator_from_env() -> RevalidationPort:
    """Build Next.js ISR revalidation adapter when configured; fail closed in prod-like env."""
    app_env = os.environ.get("APP_ENV", "development").strip().lower()
    is_prod_like = app_env in {"staging", "production", "prod"}
    raw_base_url = os.environ.get("FRONTEND_BASE_URL", "").strip()
    secret = os.environ.get("REVALIDATION_SECRET", "")
    if is_prod_like:
        parsed = urlparse(raw_base_url)
        host = (parsed.hostname or "").lower()
        if (
            not raw_base_url
            or not _is_configured(secret)
            or parsed.scheme != "https"
            or host in {"", "localhost", "127.0.0.1", "::1"}
        ):
            raise SourceAuthError(
                "Valid HTTPS non-localhost FRONTEND_BASE_URL and REVALIDATION_SECRET are required."
            )
        return NextJsRevalidationAdapter(frontend_base_url=raw_base_url, revalidation_secret=secret)

    base_url = raw_base_url or "http://localhost:3000"
    if _is_configured(secret) and _is_configured(base_url):
        return NextJsRevalidationAdapter(frontend_base_url=base_url, revalidation_secret=secret)
    return NoopRevalidationAdapter()


def build_outbox_dispatcher_from_env(*, database_url: str | None = None) -> OutboxDispatcherService:
    """Wire OutboxDispatcherService from environment configuration."""
    resolved_db = (database_url or os.environ.get("DATABASE_URL") or "").strip()
    if not resolved_db:
        raise RuntimeError("DATABASE_URL environment variable is required to build outbox.")
    session_factory = get_cached_session_factory(resolved_db)
    return OutboxDispatcherService(
        repository=SqlAlchemyOutboxRepository(session_factory),
        email_sender=build_email_sender_from_env(),
        revalidator=build_revalidator_from_env(),
    )
