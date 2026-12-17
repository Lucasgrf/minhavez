# M2 Daily Autonomous Pipeline Operations Runbook

## 1. Local Infrastructure (Docker Compose)

Start PostgreSQL 16 and Redis 7 cleanly, run Alembic migrations, and execute both offline and live DB/Redis tests:

```bash
make docker-up
make migrate
make test-db
make check
```

## 2. Reproducible Offline & Multi-Day CLI Execution

Run the archived M0/M2 DOU Section 2 editions (`2026-12-07`–`2026-12-11`) idempotently into local PostgreSQL without making external LLM calls:

```bash
DATABASE_URL="postgresql+psycopg://minhavez:minhavez_local_dev_only@localhost:5432/minhavez" \
  uv run --no-sync python -m minhavez.cli run-local-pipeline --raw-dir data/raw --skip-llm
```

Re-running the command creates `0` duplicate editions, `0` duplicate acts, and persists step-level zero-PII audit rows in `pipeline_runs`.

## 3. Celery Worker & Beat Daily Schedule

- **Serialization:** JSON-only (`task_serializer="json"`, `accept_content=["json"]`) — pickle is disabled.
- **Broker payload hygiene:** tasks accept only opaque UUIDs, ISO-8601 publication dates, section codes, and `correlation_id` (zero PII or raw excerpts on Redis queues).
- **Reliability:** `task_acks_late=True`, `task_reject_on_worker_lost=True`, `worker_prefetch_multiplier=1`, bounded exponential backoff retries on transient `SourceUnavailableError`, fail-closed halt on `SourceAuthError`, `BudgetExceededError` (seeded across tasks from today's `extractions.cost_usd`), or `StorageIntegrityError`.
- **Beat schedule (`America/Sao_Paulo`):**
  - `ingest-dou-do2-morning`: `07:30` BRT, Monday–Friday
  - `ingest-dou-do2-afternoon`: `13:00` BRT, Monday–Friday

Start worker and single active Beat scheduler locally:

```bash
uv run --no-sync celery -A minhavez.adapters.workers.celery_app:celery_app worker --loglevel=INFO --concurrency=2
uv run --no-sync celery -A minhavez.adapters.workers.celery_app:celery_app beat --loglevel=INFO
```

## 4. Object Storage Switching (Local vs Cloudflare R2)

`build_storage_from_env()` selects:
- `R2ObjectStorage` (private S3-compatible bucket, `IfNoneMatch="*"` conditional upload, SHA-256 verification, `retention_days=1825` metadata) when `OBJECT_STORAGE_ENDPOINT`, `OBJECT_STORAGE_BUCKET`, `OBJECT_STORAGE_ACCESS_KEY`, and `OBJECT_STORAGE_SECRET_KEY` are configured with non-placeholder values.
- `LocalObjectStorage` (`data/raw`) otherwise for offline local runs.

## 5. Checkpoint Recovery & 7-Day Staging Soak Readiness

- **Stage recovery:** failed or interrupted editions remain recoverable via `DailyPipelineService.ingest_artifact()` (`ON CONFLICT DO NOTHING` on `editions` and `acts`) and `extract_act()` (`extraction_status == 'completed'` skips already extracted acts).
- **Queue gate:** uncertain, ungrounded, or non-`nomeacao`/`convocacao` extractions stay in `quality_decision = 'pending_review'` and fail closed if passed to `apply_approved_act`.
- **Staging 7-day autonomous soak gate:** once paid zero-training Gemini billing is configured (`ADR-004`), run Worker + Beat against real DOU editions for 7 consecutive days in staging (M5) and confirm daily `pipeline_runs` completion with zero duplicate effects.
