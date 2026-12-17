"""Celery application factory with JSON-only serialization and BRT Beat schedule."""

from __future__ import annotations

import os
from datetime import timedelta
from urllib.parse import urlparse

from celery import Celery
from celery.schedules import crontab


def _validate_redis_url(url: str, *, require_tls: bool, role: str) -> str:
    cleaned = url.strip()
    if not cleaned or "replace_with_" in cleaned:
        raise RuntimeError(f"Valid {role} URL is required (got empty/placeholder value).")
    parsed = urlparse(cleaned)
    host = (parsed.hostname or "").lower()
    is_local = host in {"localhost", "127.0.0.1", "::1"}
    if require_tls and not is_local and parsed.scheme != "rediss":
        raise RuntimeError(f"{role} must use rediss:// TLS over non-localhost connections.")
    return cleaned


def create_celery_app(
    *,
    broker_url: str | None = None,
    result_backend: str | None = None,
) -> Celery:
    """Configure a Celery instance following ADR-002 / ADR-006 reliability & security rules."""
    app_env = os.environ.get("APP_ENV", "development").strip().lower()
    is_prod_like = app_env in {"staging", "production", "prod"}

    raw_broker = (
        broker_url
        or os.environ.get("CELERY_BROKER_URL")
        or os.environ.get("REDIS_URL")
        or ("" if is_prod_like else "redis://localhost:6379/0")
    )
    raw_backend = (
        result_backend
        or os.environ.get("CELERY_RESULT_BACKEND")
        or os.environ.get("REDIS_URL")
        or ("" if is_prod_like else "redis://localhost:6379/1")
    )

    resolved_broker = _validate_redis_url(
        raw_broker, require_tls=is_prod_like, role="CELERY_BROKER_URL"
    )
    resolved_backend = _validate_redis_url(
        raw_backend, require_tls=is_prod_like, role="CELERY_RESULT_BACKEND"
    )

    app = Celery(
        "minhavez",
        broker=resolved_broker,
        backend=resolved_backend,
        include=["minhavez.adapters.workers.tasks"],
    )
    app.conf.update(
        task_serializer="json",
        accept_content=["json"],
        result_serializer="json",
        timezone="America/Sao_Paulo",
        enable_utc=True,
        task_acks_late=True,
        task_reject_on_worker_lost=True,
        worker_prefetch_multiplier=1,
        task_soft_time_limit=300,
        task_time_limit=360,
        result_expires=timedelta(hours=24),
        broker_connection_retry_on_startup=True,
        beat_schedule={
            "ingest-dou-do2-morning": {
                "task": "minhavez.ingest_daily_edition",
                "schedule": crontab(minute=30, hour=7, day_of_week="1-5"),
                "kwargs": {"section": "DO2"},
            },
            "ingest-dou-do2-afternoon": {
                "task": "minhavez.ingest_daily_edition",
                "schedule": crontab(minute=0, hour=13, day_of_week="1-5"),
                "kwargs": {"section": "DO2"},
            },
            "dispatch-outbox-every-minute": {
                "task": "minhavez.dispatch_pending_outbox",
                "schedule": timedelta(seconds=60),
                "kwargs": {"limit": 50},
            },
        },
    )
    return app


celery_app = create_celery_app()
