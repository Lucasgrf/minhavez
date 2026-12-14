# Interfaces, Dependencies, and Operations

**Status:** Approved logical contracts and deployment topology (`ADR-001`–`ADR-006` Accepted on `2026-12-14`); physical payload schemas will be locked during M0–M3.

## 1. External Interfaces

| Interface | Direction | Data / Function | Architectural Requirement |
| --- | --- | --- | --- |
| DOU / INLABS | Inbound | Editions, metadata, official URLs | Dedicated adapter, timeout/retry, SHA-256 hash, raw original storage |
| LLM Provider | Outbound / Inbound | Relevant excerpt out; structured JSON in | Swappable port, spend cap, timeout, local validation, reviewed retention terms |
| PostgreSQL | Internal | Domain state, tracks, queues, accounts | Transactional source of truth; Alembic migrations & external backups |
| Object Storage | Internal / External | Raw official files & large artifacts | Private access, opaque keys, retention policy, hash integrity |
| Redis / Celery | Internal | Job transport & transient coordination | At-least-once safe; no exclusive business state in Redis |
| Email Provider | Outbound | Alerts & account notices | Protected secrets, traceable delivery, bounded retries, deduplication |
| Langfuse / Sentry | Outbound | LLM traces & runtime errors | Redact PII/secrets; restricted access & retention |
| Next.js | Backend client | SSR/ISR public pages & user UI | Versioned HTTP API; zero direct DB connection |

## 2. Logical API Design

Recommended prefix `/api/v1`, HTTPS, and FastAPI-generated OpenAPI schemas:

| Area | Conceptual Operations | Access Control |
| --- | --- | --- |
| Public queries | List exams/tracks, aggregated queue/history, official act links | Anonymous, allowlist public DTO only |
| Account | Minimal profile, preferences, account deletion | Authenticated owner |
| Subscriptions | List/create/update/cancel rank alert subscriptions | Authenticated owner (anti-IDOR) |
| Review | List pending acts, inspect evidence, confirm/correct/reject | Authorized reviewer role |
| Operations | Health, job statuses, restricted operational metrics | Operator role; zero PII in public health endpoints |

Always build public responses via explicit allowlist DTOs — never serialize ORM entities directly.

### 2.1 Contracts and Behavior

- Standardize pagination, filters, ISO-8601/UTC+BRT timestamps, stable error shapes, and rate limits.
- Enforce optimistic concurrency (version checks) on review edits so concurrent reviewers cannot silently overwrite each other.
- Trigger ISR page revalidation from backend outbox/adapter with a shared secret, never from untrusted browser events.

## 3. Asynchronous Jobs

Conceptual Celery tasks: `fetch_edition`, `segment_edition`, `triage_act`, `extract_act`, `validate_act`, `apply_approved_act`, `dispatch_notification`, `revalidate_public_track`, and `reconcile_delivery`.

Messages carry opaque IDs (`edition_id`, `act_id`, `track_id`, `event_id`), never raw PII payloads. Workers read authoritative state from PostgreSQL and enforce timeouts, exponential backoff retries, max retry limits, and dead-letter/reconciliation handling.

## 4. Planned Dependency Map

```mermaid
flowchart TD
    Sources[DOU Connector]
    Ingestion[Ingestion & Segmentation]
    Extraction[Triage & Extraction]
    Validation[Validation & Review]
    Queue[Queue Domain]
    Accounts[Accounts & Subscriptions]
    Notification[Notifications]
    API[FastAPI]
    Web[Next.js]
    DB[(PostgreSQL)]
    Storage[(Object Storage)]
    Broker[(Redis / Celery)]
    LLM[LLM]
    Mail[Email]
    Obs[Langfuse / Sentry]

    Sources --> Ingestion
    Ingestion --> Extraction
    Extraction --> Validation
    Validation --> Queue
    API --> Accounts
    API --> Queue
    API --> Validation
    Web --> API
    Ingestion --> DB
    Ingestion --> Storage
    Extraction --> DB
    Extraction --> LLM
    Queue --> DB
    Accounts --> DB
    Notification --> DB
    Notification --> Mail
    Broker --> Ingestion
    Broker --> Extraction
    Broker --> Notification
    API -. telemetry .-> Obs
    Extraction -. telemetry .-> Obs
```

External integrations stay behind backend ports/adapters; domain packages never import third-party SDKs.

## 5. Proposed Deployment Topology

### Local Development
- Next.js, FastAPI, and Celery workers run locally alongside Docker Compose (`postgres:16-alpine`, `redis:7-alpine`) using synthetic/anonymized data only.

### Initial Production (`ADR-006`, Accepted 2026-12-14)
- **Next.js on Vercel** (SSR/ISR public pages, `pt-BR` UI).
- **FastAPI, Celery workers, and a single active Celery Beat scheduler + Redis** in Docker Compose on 1 VPS (scalable independently as separate processes).
- **Managed PostgreSQL** (Supabase or Neon) with off-host automated backups and tested restore drills in M5.
- **Cloudflare R2** private object storage for raw gazette originals (5-year archive) with strict `dev`/`staging`/`prod` credential isolation.
- Do **not** introduce Kubernetes, service meshes, or microservices for MVP without measured justification.

## 6. Failure Modes and Recovery

| Failure | Expected System Response |
| --- | --- |
| Source unavailable / missing edition | Bounded retry, keep edition pending, alert ops; distinguish official non-publication day from failure |
| Layout changed / unexpected format | Archive original, halt publishing for affected segment, capture sample for fix/`evals/` |
| LLM unavailable / timeout | Controlled retry; never auto-approve on missing response; keep recoverable checkpoint |
| Invalid / ambiguous extraction | Never mutate queue or send alerts; route to `pending_review` or reject with reason |
| PostgreSQL unavailable | API fails closed; workers do not ACK jobs before DB commit |
| Redis unavailable | Public read API stays healthy; background jobs pause and resume from DB checkpoints |
| Email timeout / unknown outcome | Mark `unknown` for reconciliation; check provider idempotency instead of blind resend |
| Web revalidation failure | Keep outbox event pending and retry; DB source of truth remains intact |
| Host loss | Restore PostgreSQL and object storage from independent backups per tested RPO/RTO |

## 7. Observability

- Propagate `correlation_id` across `edition -> act -> extraction -> review -> queue update -> notification`.
- Emit one Langfuse trace per act (`model_key`, prompt/schema versions, latency, cost, validation results) with minimized/redacted payloads.
- Emit structured logs and pipeline counters without PII labels (`email`/`name` prohibited as metric labels).
- Alert on missing business-day editions, consecutive job failures, queue backlog, rising review rates, and budget threshold breaches.
