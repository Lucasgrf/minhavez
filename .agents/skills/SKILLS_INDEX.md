# Skills Index — MinhaVez

This directory contains **27 skills** for **MinhaVez** (25 unmodified third-party skills sourced from `aitmpl.com` / `davila7/claude-code-templates` plus 2 custom domain and observability skills built specifically for this project).

---

## Activation Map by Project Milestone (M0–M8)

### Core Always Active (every engineering task)
| Skill | When to activate |
| --- | --- |
| [`clean-code`](./clean-code/SKILL.md) | Writing and refactoring concise, cohesive, maintainable code |
| [`code-reviewer`](./code-reviewer/SKILL.md) | Reviewing PRs/diffs for bugs, contract breaks, and regressions |
| [`deslop`](./deslop/SKILL.md) | Removing redundant AI boilerplate, obvious comments, and noise |
| [`systematic-debugging`](./systematic-debugging/SKILL.md) | Root-cause diagnosis before proposing any fix |
| [`test-driven-development`](./test-driven-development/SKILL.md) | Red-green-refactor TDD for business rules, queue state, and parsers |
| [`git-commit-helper`](./git-commit-helper/SKILL.md) | Drafting atomic Conventional Commit messages |
| [`brainstorming`](./brainstorming/SKILL.md) | Exploring design trade-offs before building new features |
| [`senior-architect`](./senior-architect/SKILL.md) | Clean Architecture boundaries, module contracts, and ADRs |
| [`skill-creator`](./skill-creator/SKILL.md) | Authoring or evaluating repository skills |

### M0 / M1 — DOU Source Validation (INLABS) + Golden Set v0 + Baseline
- [`dou-acts-domain`](./dou-acts-domain/SKILL.md) — Act taxonomy (`tipo_ato`), mandatory extraction schema, hard cases, and recall priority.
- [`pdf-processing-pro`](./pdf-processing-pro/SKILL.md) — PDF/layout pre-processing for broken tables and multi-column gazettes.
- [`python-pro`](./python-pro/SKILL.md) — Python 3.12+ async collectors (`httpx`), strict typing, Pydantic v2, and segmenters.
- [`senior-prompt-engineer`](./senior-prompt-engineer/SKILL.md) — Structured-output prompt design and prompt-injection isolation.
- [`llm-evaluation`](./llm-evaluation/SKILL.md) — Golden Set (`evals/`) annotation structure, per-field metrics, and initial baseline measurement.
- [`langfuse-llm-observability`](./langfuse-llm-observability/SKILL.md) — Per-act tracing, prompt versioning, and baseline cost/latency measurement.

### M2 — Daily Autonomous Pipeline + PostgreSQL + Core API
- [`dou-acts-domain`](./dou-acts-domain/SKILL.md) — Hash idempotency, track isolation (`track`), homonym/rectification/annulment rules, and review queue.
- [`python-pro`](./python-pro/SKILL.md) — Celery + Redis workers, safe retries, and transactional outbox pattern.
- [`fastapi-pro`](./fastapi-pro/SKILL.md) — Versioned endpoints (`/api/v1`), allowlist public DTOs, and admin review endpoints.
- [`senior-data-engineer`](./senior-data-engineer/SKILL.md) — Daily pipeline orchestration, controlled reprocessing, and checkpoints.
- [`postgresql`](./postgresql/SKILL.md) — Relational + `JSONB` audit schema, indexing, transactions, and track-level concurrency locks.
- [`langfuse-llm-observability`](./langfuse-llm-observability/SKILL.md) — 4-layer cost funnel (regex triage -> hash cache -> model routing -> batching).
- [`senior-security`](./senior-security/SKILL.md) — Secrets hygiene, admin review authorization, IDOR protection, and untrusted input hardening.
- [`pdf-processing-pro`](./pdf-processing-pro/SKILL.md) — Resilient parsing for long candidate lists and multi-page tables.

### M3 — MVP Product (Next.js SSR/ISR + UI/UX + SEO + Email Alerts)
- [`senior-frontend`](./senior-frontend/SKILL.md) — Next.js App Router (SSR/ISR), on-demand track revalidation, and accessibility.
- [`react-best-practices`](./react-best-practices/SKILL.md) — Server/Client Component boundaries, caching, and bundle performance.
- [`frontend-design`](./frontend-design/SKILL.md) — Clean visual direction for public queue pages and human review console (pt-BR UI copy).
- [`ui-ux-pro-max`](./ui-ux-pro-max/SKILL.md) — Design system, typography, contrast, and subscription/alert flows.
- [`seo-optimizer`](./seo-optimizer/SKILL.md) — Programmatic SEO per exam/role, metadata, canonical URLs, and zero-PII structured data.
- [`webapp-testing`](./webapp-testing/SKILL.md) — Playwright E2E tests for public pages, account flows, deletion, and review console.
- [`fastapi-pro`](./fastapi-pro/SKILL.md) — HTTP contracts consumed by Next.js and outbox-driven page revalidation.
- [`senior-security`](./senior-security/SKILL.md) — Zero-PII enforcement across indexable pages and public DTOs.
- [`dou-acts-domain`](./dou-acts-domain/SKILL.md) — Aggregated-only public ranks, official gazette links, and confirmation disclaimers.

### M4 — Quality Gates, CI Evals, Observability & LGPD Audit
- [`llm-evaluation`](./llm-evaluation/SKILL.md) — Golden Set CI regression gate comparing before/after metrics on PRs.
- [`langfuse-llm-observability`](./langfuse-llm-observability/SKILL.md) — CI dataset runs, human-review feedback scores, budget caps, and review-rate alerts.
- [`observability-engineer`](./observability-engineer/SKILL.md) — Correlation IDs, daily pipeline metrics, Sentry error tracking, and collector alerts.
- [`github-actions-creator`](./github-actions-creator/SKILL.md) — CI workflows (`pytest`, `Ruff`, `mypy`, frontend checks, `evals/` gate, PR size guardrail).
- [`senior-security`](./senior-security/SKILL.md) — LGPD compliance audit (account deletion, trace/log redaction, CSRF/rate limits, dependency scan).
- [`dou-acts-domain`](./dou-acts-domain/SKILL.md) — Confidence threshold calibration from baseline data and audit-trail verification.
- [`webapp-testing`](./webapp-testing/SKILL.md) — Automated verification of admin `noindex` and account deletion flows.
- [`test-driven-development`](./test-driven-development/SKILL.md) — Regression test coverage for edge cases surfaced in review and evals.

### M5 — Production Hardening, Staging Validation & Security Readiness
- [`senior-security`](./senior-security/SKILL.md), [`observability-engineer`](./observability-engineer/SKILL.md), [`postgresql`](./postgresql/SKILL.md), [`webapp-testing`](./webapp-testing/SKILL.md), [`github-actions-creator`](./github-actions-creator/SKILL.md) — Backup/restore drills, staging soak testing, load/concurrency verification, TLS/secrets separation, and zero-downtime deployment validation.

### M6 — Production Launch, Real Users & Community (Telegram Bot)
- [`python-pro`](./python-pro/SKILL.md), [`fastapi-pro`](./fastapi-pro/SKILL.md), [`dou-acts-domain`](./dou-acts-domain/SKILL.md), [`senior-security`](./senior-security/SKILL.md), [`seo-optimizer`](./seo-optimizer/SKILL.md) — Live MVP launch, real-user onboarding and monitoring, and opt-in Telegram community bot with strict anti-duplication and official source links.

### M7 — Multi-Source Expansion (DOE & Querido Diário)
- [`dou-acts-domain`](./dou-acts-domain/SKILL.md), [`pdf-processing-pro`](./pdf-processing-pro/SKILL.md), [`senior-data-engineer`](./senior-data-engineer/SKILL.md), [`llm-evaluation`](./llm-evaluation/SKILL.md) — Source-specific adapters (e.g., Paraíba DOE, Querido Diário), per-source Golden Sets, and strict track isolation across sources.

### M8 — Full Production Stability & Portfolio Release
- [`observability-engineer`](./observability-engineer/SKILL.md), [`langfuse-llm-observability`](./langfuse-llm-observability/SKILL.md), [`llm-evaluation`](./llm-evaluation/SKILL.md), [`code-reviewer`](./code-reviewer/SKILL.md), [`seo-optimizer`](./seo-optimizer/SKILL.md) — Sustained real-user SLA verification, end-to-end production audit, reproducible eval benchmarks, and portfolio case study (including a documented eval-caught regression).

---

## Complete Catalog (27 Skills)

| # | Skill | Source | Primary Focus | Milestones |
| --- | --- | --- | --- | --- |
| 1 | [`brainstorming`](./brainstorming/SKILL.md) | `aitmpl.com` | Design exploration before coding | Core |
| 2 | [`clean-code`](./clean-code/SKILL.md) | `aitmpl.com` | Concise, cohesive, maintainable code | Core |
| 3 | [`code-reviewer`](./code-reviewer/SKILL.md) | `aitmpl.com` | Bug hunting and PR quality review | Core |
| 4 | [`deslop`](./deslop/SKILL.md) | `aitmpl.com` | Removing AI boilerplate and noise | Core |
| 5 | [`dou-acts-domain`](./dou-acts-domain/SKILL.md) | Custom | Gazette domain, acts, queue, recall, LGPD | M0–M8 |
| 6 | [`fastapi-pro`](./fastapi-pro/SKILL.md) | `aitmpl.com` | FastAPI REST APIs, Pydantic, async patterns | M2, M3, M6 |
| 7 | [`frontend-design`](./frontend-design/SKILL.md) | `aitmpl.com` | Intentional UI design and polish | M3 |
| 8 | [`git-commit-helper`](./git-commit-helper/SKILL.md) | `aitmpl.com` | Clear Conventional Commit messages | Core |
| 9 | [`github-actions-creator`](./github-actions-creator/SKILL.md) | `aitmpl.com` | GitHub Actions CI/CD pipelines | M4, M5 |
| 10 | [`langfuse-llm-observability`](./langfuse-llm-observability/SKILL.md) | Custom | Langfuse traces, cost controls, and alerts | M0–M8 |
| 11 | [`llm-evaluation`](./llm-evaluation/SKILL.md) | `aitmpl.com` | Golden Sets, metrics, and regression gates | M1, M4, M7, M8 |
| 12 | [`observability-engineer`](./observability-engineer/SKILL.md) | `aitmpl.com` | Logs, metrics, Sentry, and alerting | M4, M5, M8 |
| 13 | [`pdf-processing-pro`](./pdf-processing-pro/SKILL.md) | `aitmpl.com` | PDF parsing, broken tables, OCR | M0–M2, M7 |
| 14 | [`postgresql`](./postgresql/SKILL.md) | `aitmpl.com` | Relational + JSONB schema, indexes, locking | M2, M5 |
| 15 | [`python-pro`](./python-pro/SKILL.md) | `aitmpl.com` | Python 3.12+, async, typing, pytest | M0–M2, M6 |
| 16 | [`react-best-practices`](./react-best-practices/SKILL.md) | `aitmpl.com` | React and Next.js App Router performance | M3 |
| 17 | [`senior-architect`](./senior-architect/SKILL.md) | `aitmpl.com` | Modular architecture and ADRs | Core |
| 18 | [`senior-data-engineer`](./senior-data-engineer/SKILL.md) | `aitmpl.com` | Idempotent pipelines and data modeling | M2, M7 |
| 19 | [`senior-frontend`](./senior-frontend/SKILL.md) | `aitmpl.com` | Next.js SSR/ISR, UI states, accessibility | M3 |
| 20 | [`senior-prompt-engineer`](./senior-prompt-engineer/SKILL.md) | `aitmpl.com` | Structured-output prompts and guardrails | M1 |
| 21 | [`senior-security`](./senior-security/SKILL.md) | `aitmpl.com` | API security, auth, LGPD, secrets | M2–M6 |
| 22 | [`seo-optimizer`](./seo-optimizer/SKILL.md) | `aitmpl.com` | Technical and programmatic SEO | M3, M6, M8 |
| 23 | [`skill-creator`](./skill-creator/SKILL.md) | `aitmpl.com` | Authoring and evaluating skills | Core |
| 24 | [`systematic-debugging`](./systematic-debugging/SKILL.md) | `aitmpl.com` | Root-cause incident debugging | Core |
| 25 | [`test-driven-development`](./test-driven-development/SKILL.md) | `aitmpl.com` | TDD and reliable test suites | Core, M4, M5 |
| 26 | [`ui-ux-pro-max`](./ui-ux-pro-max/SKILL.md) | `aitmpl.com` | Design systems, flows, usability | M3 |
| 27 | [`webapp-testing`](./webapp-testing/SKILL.md) | `aitmpl.com` | Playwright frontend E2E testing | M3–M5 |
