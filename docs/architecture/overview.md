# System Overview and Boundaries

**Status:** Approved target architecture (`ADR-001`–`ADR-006` Accepted on `2026-12-14`).

## 1. Architectural Objectives

- Keep ingestion pipeline, API, and domain rules inside a single modular Python backend suited for focused iteration.
- Separate responsibilities by module and push slow/external work out of HTTP request paths.
- Maintain a relational source of truth for queues, subscriptions, and states while preserving raw originals and inferences for auditability.
- Prevent any LLM output from publishing or sending alerts without deterministic validation and, when uncertain, human review.
- Serve indexable public pages without exposing candidate names or account data.
- Support adding new gazette sources without coupling source-specific parsers to shared queue domain rules.

## 2. System Context

```mermaid
flowchart LR
    P[Approved candidate] -->|browses public pages| MV[MinhaVez]
    P -->|creates account & subscription| MV
    R[Authorized reviewer] -->|resolves uncertain extractions| MV
    DOU[DOU / INLABS] -->|editions & official acts| MV
    MV -->|alert email with official link| P
    MV -. future source .-> QD[Querido Diário / DOE]
    MV -. future channel .-> TG[Telegram]
```

**Outside system boundary:** The Official Gazette is the sole authority for official content; MinhaVez structures and summarizes acts and never replaces official publication, administrative rulings, or legal advice. LLM and email providers are external processors, never sources of truth.

## 3. Proposed Containers

```mermaid
flowchart TB
    Browser[Browser]
    Web[Next.js: SSR/ISR public pages & auth UI]
    API[FastAPI: HTTP API & application services]
    Worker[Python/Celery Workers: ingestion, extraction, review, alerts]
    Beat[Celery Beat: scheduler]
    DB[(PostgreSQL: domain state & JSONB audit)]
    Blob[(Durable Private Object Storage)]
    Redis[(Redis: broker & transient coordination)]
    LLM[LLM Provider]
    Email[Email Provider]
    Telemetry[Langfuse / Sentry]

    Browser --> Web
    Web -->|HTTPS / API| API
    API --> DB
    API --> Redis
    Beat --> Redis
    Redis --> Worker
    Worker --> DB
    Worker --> Blob
    Worker --> LLM
    Worker --> Email
    API -. traces/errors .-> Telemetry
    Worker -. traces/errors .-> Telemetry
```

### 3.1 Modular Python Backend

One repository and one backend codebase structured into cohesive domain/application modules and external adapters. FastAPI serves HTTP traffic; Celery workers invoke the same domain services for background work without duplicating validation rules.

Proposed logical modules:
- `sources`: gazette connectors and edition metadata.
- `ingestion`: original archival, hashing, segmentation, and deduplication.
- `extraction`: triage, prompts, LLM client adapter, schemas, and versioning.
- `validation`: deterministic rules and review-routing decisions.
- `queue`: exam/track entities, ranks, applied acts, and append-only history.
- `review`: review queue, manual corrections, and immutable audit trail.
- `accounts`: users, private subscriptions, auth, and LGPD deletion.
- `notifications`: eligibility, outbox deduplication, and channel adapters.
- `public_api` / `admin_api`: zero-PII public DTOs and restricted review endpoints.
- `observability`: Langfuse traces, Sentry breadcrumbs, metrics, and correlation IDs.

## 4. Trust Boundaries

1. **Public source -> ingestion:** downloaded files/text are untrusted regarding encoding, layout, and embedded prompt-injection instructions.
2. **System -> LLM provider:** act excerpts leave the system boundary; provider contracts, region, retention, and training opt-outs must be verified before selection.
3. **User -> API:** subscriptions and account actions are private; require server-side auth and ownership checks.
4. **Reviewer -> admin console:** review actions can mutate published queue state; restrict by role and audit every change.
5. **Backend -> email/observability:** send minimal required payloads; keep secrets out of code and redact PII from traces/logs.
6. **API -> public frontend:** only allowlisted zero-PII projections cross this boundary.

## 5. Architecture Dependency Rule

```mermaid
flowchart LR
    Domain[MinhaVez Domain] --> Application[Use Cases]
    HTTP[FastAPI] --> Application
    Worker[Celery Workers] --> Application
    Application --> Ports[Ports / Interfaces]
    Ports --> PG[PostgreSQL Adapter]
    Ports --> Obj[Object Storage Adapter]
    Ports --> Source[Source Adapters]
    Ports --> Model[LLM Adapter]
    Ports --> Mail[Email Adapter]
    Web[Next.js] -->|versioned HTTP contracts| HTTP
```

**Clean Architecture invariant:** Domain modules never import provider SDKs, FastAPI, Celery, or frontend frameworks. Adapters implement backend-defined ports; Next.js depends only on versioned HTTP contracts.

## 6. Key Trade-Offs

| Proposed Choice | Benefit | Cost / Limit |
| --- | --- | --- |
| Modular Python backend in single deploy | Fewer boundaries, shared models, fits solo/small team | API & workers share release cycle; requires strict module boundaries |
| PostgreSQL as source of truth | ACID transactions for queues/subscriptions + JSONB audit | Requires migrations, backups, and schema discipline on JSONB |
| Async queue for pipeline | Safe retries and long-running work off HTTP threads | Adds Redis/scheduler operations; requires idempotent jobs |
| Review gate on uncertain items | Reduces false alerts and queue corruption | Latency/operator load rises if extractor quality drops |
| Separate Next.js runtime | Strong SSR/ISR SEO and independent UI deploy | Two runtimes and versioned HTTP contracts to maintain |
| Simple initial deploy | Low fixed cost and operational overhead | Single-host limits until traffic warrants scaling |

## 7. Associated Decisions

All 6 foundational architectural decision records in [`decisions/`](./decisions/README.md) were **Accepted on 2026-12-14**.
