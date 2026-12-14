# MinhaVez

> **Civil-service appointment queue tracker powered by structured AI extraction from Brazilian Official Gazettes.**

**MinhaVez** reads Brazilian Official Gazettes daily (starting with **DOU / INLABS**), extracts **appointment (`nomeacao`), summons (`convocacao`), rectification (`retificacao`), and annulment (`tornar_sem_efeito`)** acts using LLMs with *structured outputs*, resolves current queue ranks per exam/role/locality/vacancy type, and notifies subscribers when their turn approaches.

> **Status:** Harness and Stage A specification/ADRs approved (`2026-12-14`); ready to begin **M0 (Source Validation)** and **M1 (Golden Set v0 & Baseline)**.

---

## Why This Project Exists

Approved civil-service candidates — especially those on reserve lists (*cadastro reserva*) — spend months or years manually scanning lengthy Official Gazette PDFs. Generic keyword searches fail to resolve rectifications or answer the core question: **"Up to which rank has this exam already called?"**

MinhaVez turns unstructured official publications into an **auditable queue per exam, role, locality, and vacancy type**, combining data engineering, production AI with explicit uncertainty controls, and zero-PII programmatic SEO.

---

## Planned Architecture

```mermaid
flowchart LR
    DOU["DOU / INLABS\n(and Querido Diário later)"] -->|Daily ingestion| SEG["Segmenter\n(Rules & Regex)"]
    SEG -->|Low-cost triage| EXT["LLM Extractor\n(Structured Outputs + Pydantic)"]
    EXT -->|Confidence score| VAL["Validator & Rules\n(Rank / Role / Hash)"]
    VAL -->|High confidence| DB[(PostgreSQL + JSONB)]
    VAL -->|Low confidence| REV["Review Queue"]
    REV --> DB
    DB --> API["FastAPI + SQLAlchemy 2"]
    DB --> NOTIF["Alerts (Email / Telegram)"]
    API --> WEB["Next.js App Router (SSR / ISR)"]
    EVALS["evals/ Golden Set\n(CI Regression Gate)"] -.->|pytest + Langfuse| EXT
```

---

## Engineering & Production AI Decisions (`ADR-001`–`ADR-006` Accepted)

- **Modular Python Backend (`ADR-001`):** Ingestion/AI pipeline, workers, and REST API live in the same Python 3.12+ repository (`uv`, `FastAPI`, `Pydantic`, `SQLAlchemy 2`, `Celery + Redis`), sharing domain models and managed PostgreSQL.
- **Managed Persistence & R2 Storage (`ADR-002`):** Managed PostgreSQL (Supabase/Neon) as domain source of truth (+ JSONB audit trail) paired with private Cloudflare R2 storage for raw official originals (5-year archive retention).
- **Structured Extraction + Conservative Review Gate (`ADR-004`):** Google Gemini API (`gemini-3.5-flash-lite` + `gemini-4-hydrogen`, paid zero-training tier, US\$ 15–30/month cap) with strict JSON Schema, per-field confidence, and verbatim `trecho_fonte`. `retificacao`, `tornar_sem_efeito`, missing `concurso_ref`, count mismatches, and low-confidence outputs always route to `pending_review`.
- **Golden Set & CI Eval Gate (`evals/`):** Annotated set of real gazette acts measuring per-field accuracy and recall; extraction regressions block merges in GitHub Actions. (Current `evals/` contains offline synthetic smoke tests only; M1 defines the first real baseline.)
- **Observability & Cost Control:** One **Langfuse** trace per act (prompt, model version, latency, cost, validation outcome) + deterministic pre-LLM triage and hash-based caching.
- **LGPD Privacy & Auth (`ADR-005`):** Indexable public pages on Vercel (Next.js SSR/ISR) display only aggregated queue ranks (zero candidate names); private user subscriptions use Magic Link auth + RBAC review separation and support immediate on-demand account deletion.

---

## Planned Stack

| Layer | Technologies |
| :--- | :--- |
| **Ingestion, AI & Evals** | Python 3.12+, `uv`, Pydantic v2, httpx, pytest, Google Gemini API (Structured Outputs), Langfuse |
| **API & Orchestration** | FastAPI, SQLAlchemy 2, Alembic, Celery + Celery Beat + Redis |
| **Frontend & SEO** | Next.js (App Router, SSR/ISR), TypeScript, Tailwind CSS (end-user UI in `pt-BR`) |
| **Database & Storage** | Managed PostgreSQL (Supabase/Neon + JSONB) + Cloudflare R2 (S3-compatible raw originals) |
| **Observability & Alerts** | Langfuse, Sentry, Resend (transactional email & Magic Link), Telegram Bot |
| **CI/CD & Infra** | GitHub Actions (`pytest`, `Ruff`, `mypy`, `evals`), Docker Compose on VPS (backend/workers), Vercel (Next.js) |

---

## Agent Harness & Contribution Guides

- **Root Agent Instructions:** [`AGENTS.md`](./AGENTS.md)
- **ADLC & Harness Guide:** [`docs/04-adlc-and-harness.md`](./docs/04-adlc-and-harness.md)
- **Git, CI & GitHub Project Workflow:** [`docs/05-git-and-github-workflow.md`](./docs/05-git-and-github-workflow.md)
- **Skills Catalog (27 skills):** [`.agents/skills/SKILLS_INDEX.md`](./.agents/skills/SKILLS_INDEX.md)

Run the full offline local harness gate:

```bash
uv sync --dev
make check
```

---

## Roadmap (M0–M8 to Full Live Production)

- [x] **M0 · Source Validation:** Daily DOU (INLABS) collector archiving originals with SHA-256 and splitting personnel acts ([validation report](./docs/m0-source-validation.md)).
- [ ] **M1 · Golden Set v0 & Baseline:** ~100 manually annotated real acts + reproducible baseline metrics published in `README.md`.
- [ ] **M2 · Daily Pipeline:** Autonomous daily collection, triage, extraction, validation, and PostgreSQL persistence.
- [ ] **M3 · MVP Product:** Public Next.js SSR/ISR pages (zero PII), private subscriptions, email alerts, and review console.
- [ ] **M4 · Quality & Observability:** CI eval regression gate, Langfuse per-act tracing, Sentry errors, cost caps, and operational alerts.
- [ ] **M5 · Production Hardening & Staging:** Staging soak tests, backup/restore drills, load/concurrency verification, and LGPD audit.
- [ ] **M6 · Public Launch & Community:** Production launch with real users, feedback loop, and opt-in Telegram community bot.
- [ ] **M7 · Multi-Source Expansion:** State Gazettes (DOE) and municipal gazettes via Querido Diário API.
- [ ] **M8 · Full Production Stability & Portfolio Release:** Sustained real-user SLA verification, end-to-end audit, and documented eval case study.
