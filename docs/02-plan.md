# Architecture and Delivery Plan — MinhaVez

**Status:** Approved Architecture & Delivery Plan (`ADR-001`–`ADR-006` Accepted on `2026-12-14`; ready for M0)  
**SDD Goal:** Describe how specification requirements are satisfied and sequence delivery from M0 to full production launch (**M0–M8**). Numeric eval thresholds remain pending M1 baseline measurement.

## 1. Proposed Architecture

### 1.1 Component Overview

```mermaid
flowchart LR
    SRC[DOU / INLABS] --> COL[Collector & Original Archiver]
    COL --> SEG[Segmenter: Rules & Regex]
    SEG --> TRI[Triage: Rules + Small Model]
    TRI --> EXT[LLM Extractor: Structured Outputs]
    EXT --> VAL[Validator: Schema & Domain Rules]
    VAL -->|High confidence| DB[(PostgreSQL + JSONB)]
    VAL -->|Uncertain / inconsistent| REV[Review Queue]
    REV --> DB
    DB --> API[FastAPI]
    API --> WEB[Next.js: SSR/ISR]
    DB --> NOTIF[Notification Worker]
    EVAL[Golden Set & Evals] -. CI Gate .-> EXT
    EXT -. Traces .-> OBS[Langfuse / Sentry]
```

### 1.2 Components and Responsibilities

| Component | Responsibility | Proposed Technology |
| --- | --- | --- |
| Collectors | Download editions, archive raw originals and metadata | Python; scheduled via Celery Beat |
| Segmenter | Split edition into acts and filter personnel acts | Python, rules, and regex |
| Triage | Identify relevant acts / initial type at low cost | Deterministic rules + small LLM |
| Extractor | Produce structured schema fields, confidence, and evidence | LLM API with structured outputs + Pydantic v2 |
| Validator | Validate ranks, roles, dates, references, and confidence | Pure Python domain rules |
| Evaluation | Compare Golden Set candidate vs. baseline | `pytest` + CI eval runner |
| Orchestration | Schedule, chain, retry tasks, and recover checkpoints | Celery + Celery Beat + Redis |
| API | Accounts, subscriptions, public queries, and review actions | FastAPI, SQLAlchemy 2, Alembic |
| Frontend | Public SEO pages, private user area, and review UI (`pt-BR`) | Next.js App Router, SSR/ISR, Tailwind |
| Persistence | Transactional domain state and JSONB extraction audits | PostgreSQL + JSONB |
| Notifications | Transactional email in MVP; community messaging later | Resend or SES; Telegram bot later |
| Observability | Per-act LLM traces, application errors, and metrics | Langfuse and Sentry |

## 2. Processing Flow

1. Collector fetches daily edition, archives raw original, and computes SHA-256 hash.
2. Segmenter splits acts and discards clearly out-of-scope sections.
3. Triage classifies act type; only relevant candidates proceed to extraction.
4. Extractor generates schema-compliant JSON with per-field confidence and verbatim `trecho_fonte`.
5. Validator enforces deterministic rules, references, consistency, and confidence thresholds.
6. Uncertain/inconsistent items enter `pending_review`; approved items persist and mutate the queue.
7. Queue updates run inside a single DB transaction preserving full audit history.
8. Outbox worker dispatches deduplicated alerts and triggers Next.js page revalidation.
9. Traces and daily metrics record outcomes; failures trigger operational alerts.

### 2.1 Operational Guarantees

- Every stage is idempotent using `content_hash` and `stable_key`.
- Celery retries never duplicate queue entries or notifications.
- Partial failures checkpoint state in PostgreSQL so jobs resume cleanly.
- Raw original, `trecho_fonte`, `official_url`, extracted payload, and review decisions remain linked.
- Rectifications and annulments preserve an append-only audit trail.

## 3. Conceptual Data Model

| Entity | Core Fields / Relations | Purpose |
| --- | --- | --- |
| `sources` / `editions` | source, date, URL, hash, ingestion status | Edition provenance and reprocessing control |
| `acts` | `edition_id`, text, type, status, `trecho_fonte` | Unit of work and evidence |
| `extractions` | `act_id`, prompt version, model, JSONB payload, confidence, cost, `trace_id` | Versioned inference history |
| `contests` / `tracks` | exam, agency, role/specialty, locality, vacancy type | Isolated queue tracks |
| `queue_entries` | track, rank, state, `source_act_id` | Derived position and movement history |
| `users` / `subscriptions` | user, track, subscribed rank, channels | Private alert preferences |
| `notifications` | user, act, channel, status, sent_at | Delivery idempotency and audit |

This is a conceptual model; physical keys, indexes, retention, and constraints will be finalized prior to initial migrations.

## 4. Accepted Stack and Pending Calibration

### 4.1 Accepted Stack (`ADR-001`–`ADR-006`)

| Area | Accepted Choice | Rationale |
| --- | --- | --- |
| Backend, pipeline & AI | Python 3.12+, `uv`, FastAPI, Pydantic v2, SQLAlchemy 2 | Shared schemas/rules across API, pipeline, and workers |
| Migrations & queues | Alembic, Celery, Celery Beat, Redis | Controlled schema evolution and scheduled/async tasks |
| Persistence & storage | Managed PostgreSQL (Supabase/Neon + JSONB) + Cloudflare R2 | Transactional integrity, managed backups, 5-year raw original archive |
| Frontend & auth | Next.js App Router (Vercel), TypeScript, Tailwind, Magic Link + RBAC | SSR/ISR zero-PII SEO (`pt-BR` UI) with minimal private auth |
| Models & budget | Google Gemini API (`gemini-3.5-flash-lite` + `gemini-4-hydrogen`, zero-training tier, US\$ 15–30/mo cap) | Cost-controlled extraction behind a swappable LLM port |
| Evals & tests | `pytest`, `Ruff`, `mypy`, Golden Set runner | Reproducible per-field regression gating |
| Observability | Langfuse, Sentry (90-day zero-PII retention) | LLM cost/quality traces and application errors |
| Email | Resend | Transactional alerts and Magic Link auth |
| CI/CD | GitHub Actions (`make check`, `evals`, PR guardrail) | Automated quality gates before merge |
| Deploy | Vercel (Next.js) + 1 VPS Docker Compose (FastAPI/Celery/Redis) | ~US\$ 10–25/mo target with managed Postgres backups |

### 4.2 Items Pending M0/M1 Execution

- **DOU/INLABS registration & terms validation:** Executed as M0 Task #1 (with `in.gov.br` fallback behind the source port).
- **Numeric confidence thresholds & CI eval tolerances:** Calibrated strictly after measuring the M1 Golden Set baseline.

## 5. Roadmap and Gates (M0–M8 to Full Production)

The roadmap extends through **M8** so the project reaches a **100% live, bug-free, real-user-validated production release** rather than stopping at an unhardened prototype:

| Milestone | Deliverable | Exit Gate | Dependencies |
| --- | --- | --- | --- |
| **M0 — Source Validation** | DOU/INLABS collector archiving raw editions and splitting personnel acts | Process 1 full week of real editions; access terms & layout edge cases documented | Stage A DOU access sign-off |
| **M1 — Golden Set v0 & Baseline** | ~100 manually annotated real acts + baseline extractor | Reproducible baseline metrics table published in `README.md`; CI tolerances calibrated | M0 samples & finalized schema |
| **M2 — Daily Autonomous Pipeline** | Scheduled collection, triage, extraction, validation, and PostgreSQL persistence | 7 consecutive days running autonomously; uncertain items route cleanly to `pending_review` | M0, M1, DB & Celery/Redis |
| **M3 — MVP Product** | Zero-PII Next.js SSR/ISR pages, private accounts, email alerts, review console | First end-to-end alert validated locally & in dev; E2E Playwright tests green | M2, FastAPI contracts, privacy sign-off |
| **M4 — Quality Gates & Observability** | CI Golden Set regression gate, Langfuse per-act tracing, Sentry, budget caps, ops alerts | Demo regression PR blocked automatically by CI; cost/error dashboards operational | M1–M3 |
| **M5 — Production Hardening & Staging** | Staging environment soak test, PostgreSQL/object backup & restore drill, load/concurrency tests, LGPD audit | Full staging dry-run with zero critical defects; verified restore drill & security checklist | M3, M4, deploy ADR accepted |
| **M6 — Public Launch & Community** | Production deployment, real candidate onboarding, operational monitoring, opt-in Telegram community bot | Live production serving real users with verified alerts, active monitoring, and zero Sev-1/2 bugs | M5 |
| **M7 — Multi-Source Expansion** | State Gazette adapter (e.g., Paraíba DOE) + Querido Diário municipal integration + per-source evals | Second official source evaluated, isolated by track, and live in production | M6 & source governance |
| **M8 — Full Production Stability & Portfolio Release** | Sustained real-user SLA verification, post-launch reliability polish, and reproducible portfolio case study | Multi-week stable production operation with real users, zero open regressions, and documented eval-caught case study | M6, M7 |

## 6. Quality and Operations Strategy

### 6.1 Evals

- Version examples and annotations alongside code in `evals/`, oversampling hard cases.
- Report `tipo_ato` accuracy, person precision/recall, rank accuracy, cancellation linking, cost, and latency.
- Run CI evals whenever prompts, schemas, models, or validation rules change.

### 6.2 Observability

- Emit one Langfuse trace per act (`trace_id` persisted in `extractions`).
- Track daily pipeline funnel metrics and alert on missing business-day editions, rising review rates, or budget threshold breaches.

### 6.3 Inference Efficiency

1. Deterministic rules/regex filter irrelevant sections before any LLM call.
2. Small model handles ambiguous triage/simple acts; larger model handles complex extractions/fallbacks.
3. Content-hash caching avoids paying twice for retries or unchanged segments.
4. Batch API evaluated when compatible with same-day SLA.

## 7. Portfolio and Growth

- Zero-PII public pages per exam/role act as shareable organic landing pages.
- Document product metrics, M1 baseline, eval progression, ADRs, and at least one real regression caught by CI evals before reaching users.

## 8. Readiness to Start Implementation

Stage A architecture, privacy, provider, and queue-semantic decisions were approved on **2026-12-14**. The repository is ready to begin **M0 (DOU/INLABS source validation)** once the harness PR is merged.

## 9. Detailed Architecture Package

- [System Overview & Boundaries](./architecture/overview.md)
- [Data, States & Processing](./architecture/data-and-processing.md)
- [Interfaces, Dependencies & Operations](./architecture/interfaces-and-operations.md)
- [Quality Attributes & Pending Targets](./architecture/quality-attributes.md)
- [Security & Privacy](./architecture/security-and-privacy.md)
- [Accepted ADRs](./architecture/decisions/README.md)
- [ADLC & Agent Harness Guide](./04-adlc-and-harness.md)
- [Git, CI & GitHub Workflow Guide](./05-git-and-github-workflow.md)
