# SDD Implementation Backlog — MinhaVez

**Status:** **M0 complete**; **M1 engineering/tooling (`M1.1`–`M1.3`) complete** (`M1.4` live ~100-act Golden Set annotation pending zero-training billing key); **M2 pipeline implementation (`M2.1`–`M2.4`) complete locally** (`R2ObjectStorage`, PostgreSQL 16 + Alembic, `DailyPipelineService` + `QueueApplicationService`, Celery + Redis Beat schedule, Docker Compose idempotent replay across 5 archived DOU editions). Staging 7-day live soak remains for M5 once paid Gemini billing is active. Next: **M3 (MVP Product — FastAPI `/api/v1`, Review Console & Next.js SSR/ISR)**.  
M1–M8 check-boxes indicate upcoming implementation work. Ordering follows milestones **M0–M8**.

## Stage A — Finalize Specification and Open Decisions (Completed 2026-12-14)

- [x] Review MVP scope, personas, sources, and explicit non-goals.
- [x] Confirm queue track identity keys (`contest + role/specialty + locality + vacancy_type`) and route acts missing `concurso_ref` to `pending_review`.
- [x] Finalize rules for withdrawals (`desistencia`), rectifications (`retificacao`), annulments (`tornar_sem_efeito`), and queue recomputation (isolated tracks, history logging without predicting future summons).
- [x] Define conservative review policy (`retificacao`, `tornar_sem_efeito`, missing `concurso_ref`, count mismatches, and below-threshold acts always go to `pending_review`; numeric thresholds calibrated after M1 baseline).
- [x] Define alert/re-notification policy for rectifications and reversed summons (notify directly impacted subscribers + nearby/next eligible ranks on that track with `pt-BR` notice and official URL).
- [x] Confirm initial source strategy: DOU/INLABS XML primary (live credential/terms check in M0 Task #1) + `in.gov.br` fallback behind the source port.
- [x] Finalize retained personal fields (`email + track + rank + preferences`, no civil name), Magic Link + RBAC auth, immediate account deletion (30-day backup expiry), 5-year official archive, and 90-day zero-PII telemetry retention.
- [x] Select providers & budgets: Google Gemini API (`Flash-Lite`/`Flash` + `Pro`, zero-training tier, US\$ 15–30/mo cap), Resend email, Vercel + 1 VPS (Docker Compose) + Managed PostgreSQL + Cloudflare R2 (~US\$ 10–25/mo infra target).
- [x] Review [`architecture/`](./architecture/README.md) and the conceptual data model.
- [x] Accept `ADR-001` through `ADR-006` and reconcile affected documents (`2026-12-14`).

**Exit Condition:** Satisfied on `2026-12-14` — ready to start M0 after harness merge.

## M0 — Validate the Source (Completed 2026-12-14)

- [x] Implement proof-of-concept DOU/INLABS fetcher for a single edition (`InlabsDouCollector` + `minhavez.cli fetch-edition`).
- [x] Document feed format, metadata, rate/availability limits, and observed failure modes ([`docs/m0-source-validation.md`](./m0-source-validation.md)).
- [x] Archive raw official original in storage and record SHA-256 hash + metadata (`LocalObjectStorage`).
- [x] Process a 1-week sample of real DOU editions (`2026-12-07` to `2026-12-13`, `3,246` articles segmented, idempotent re-run verified).
- [x] Segment personnel acts and isolate individual acts (v1 deterministic segmenter + recall-first triage).
- [x] Catalog layout/table edge cases impacting segmentation and extraction (`layout_flags` in `m0-source-validation.md`).

**Acceptance:** Satisfied on `2026-12-14` — one full week of real DOU Section 2 editions downloaded, archived with SHA-256, and segmented locally; non-publication days (`302 -> index.php?p=` and missing section index) handled cleanly without triggering WAF.

## M1 — Golden Set v0 and Baseline

- [x] Lock versioned extraction schema aligned with `01-specification.md` (`SCHEMA_VERSION = "v1.0.0"` in `src/minhavez/domain/extraction.py`).
- [x] Write annotation guidelines for `tipo_ato`, `pessoas[]`, `classificacao`, `tipo_vaga`, `ato_referenciado`, and `trecho_fonte` ([`evals/annotation_guide.md`](../evals/annotation_guide.md)).
- [ ] Annotate ~100 real DOU acts with dual review (pending live review of sampled `m1_candidates.jsonl` once `LLM_API_KEY` is configured).
- [x] Oversample rectifications, annulments, long lists, broken tables, accents/particles, homonyms, and quotas (`minhavez.cli sample-m1` stratified sampler verified against 5 archived DOU ZIPs into gitignored `data/processed/m1_candidates.jsonl`).
- [ ] Populate `evals/` dataset versions and reproduction instructions (without committing PII or unrestricted raw dumps if restricted; pending M1.4 annotation completion).
- [x] Implement baseline extractor (`GeminiExtractorAdapter`, `TieredExtractionService`, SHA-256 cache) and deterministic validator (`validate_extraction`).
- [ ] Measure per-field metrics defined in `01-specification.md` (metrics & `--evaluate` runner in `evals/metrics.py` & `evals/runner.py` ready; awaiting `LLM_API_KEY`).
- [ ] Set numeric regression tolerances based on observed M1 baseline (pending M1.4 measurement).
- [ ] Publish baseline metrics table and reproduction steps in `README.md` (pending M1.4 measurement).

**Acceptance:** Versioned Golden Set, reproducible baseline extractor, and data-backed regression tolerances.  
**Dependencies:** M0 samples and Stage A schema sign-off.

## M2 — Daily Autonomous Pipeline

- [x] Implement PostgreSQL schema and Alembic migrations (`sources`, `editions`, `acts`, `extractions`, `reviews`, `contests`, `tracks`, `queue_entries`, `outbox_events`, `pipeline_runs`, `users`, `subscriptions`, `notifications`).
- [x] Implement durable private object storage adapter for raw originals with retention policy (`R2ObjectStorage` + `LocalObjectStorage`).
- [x] Implement scheduled DOU collector (`Celery Beat`) and idempotent reprocessing (`minhavez.adapters.workers`).
- [x] Implement deterministic segmenter preserving exact edition offsets/references.
- [x] Implement cheap pre-LLM regex triage and small-model classification.
- [x] Implement structured-output extractor with per-field confidence and `trecho_fonte`.
- [x] Implement deterministic validators (ranks, roles, dates, references, count cross-checks).
- [x] Implement edition/act deduplication and hash-based extraction caching (`PostgresExtractionCache` + file cache).
- [x] Implement Celery + Redis orchestration with PostgreSQL checkpoints and safe retries (`DailyPipelineService`, `celery_app.py`, `tasks.py`, `docs/m2-pipeline-operations.md`).
- [x] Implement transactional outbox and track-locked queue mutations for notifications and page revalidation events (`QueueApplicationService`, `SqlAlchemyPipelineUnitOfWork`, `outbox_events`).
- [x] Persist step-level execution/error audit logs (`pipeline_runs` instrumentation via `SqlAlchemyDailyPipelineRepository`).
- [ ] Run daily pipeline for 7 consecutive days autonomously (uncertain cases routed cleanly to `pending_review`; local 5-edition DOU replay verified in Docker Compose; live production soak scheduled in M5 staging with paid zero-training Gemini billing).

**Acceptance:** Pipeline ingests, triages, extracts, validates, and persists continuously without duplicate effects on retry.  
**Dependencies:** M0, M1 schema/baseline.

## M3 — MVP Product

### Backend & Domain
- [x] Build FastAPI `/api/v1` endpoints for public exam/track queries and aggregated history (allowlist DTOs).
- [x] Implement transactional queue updates linked to approved acts with append-only history.
- [x] Implement user authentication, private subscriptions, and server-side ownership checks (anti-IDOR).
- [x] Implement role-based authorization for the review console.
- [x] Implement idempotent account/data deletion and immediate alert suppression.
- [x] Enforce strict isolation across public, private account, and admin review scopes.

### Review Console
- [x] Implement review queue API and state transitions (`pending_review` -> `approved` / `rejected`).
- [ ] Build side-by-side UI comparing verbatim `trecho_fonte` with extracted structured JSON (`pt-BR` operator UI).
- [x] Persist reviewer corrections with immutable audit trail.
- [x] Flag human-corrected acts as candidates for future Golden Set curation (never auto-merged).

### Frontend & Notifications
- [ ] Build Next.js App Router SSR/ISR public pages per exam/track with aggregated rank and official link (`pt-BR` UI, zero PII).
- [ ] Add automated tests proving zero candidate names render on indexable pages or SEO metadata.
- [ ] Build user subscription flow (exam, role/track, rank, email alert preferences).
- [x] Implement outbox email alerts with direct official URL and `pt-BR` source confirmation notice.
- [x] Enforce notification deduplication and reconciliation for unknown provider timeouts.
- [x] Trigger on-demand Next.js ISR revalidation after approved queue mutations.

**Acceptance:** First end-to-end subscription receives an accurate alert, public page updates via ISR, and zero PII leaks.  
**Dependencies:** M2 and Stage A privacy/alert decisions.

## M4 — Quality Gates, CI Evals & Observability

- [ ] Integrate CI eval regression gate triggering on prompt, schema, model, or validator changes.
- [ ] Compare candidate PR metrics against M1 baseline and block merges exceeding tolerances.
- [ ] Post before/after metric summaries on PRs.
- [ ] Instrument 1 Langfuse trace per processed act (`extractions.trace_id`) and Sentry error tracking.
- [ ] Expose daily operational metrics (collection, regex discard rate, cache hit rate, review rate, cost/act).
- [ ] Build daily/monthly LLM spend tracking and budget cap circuit-breaker alerts.
- [ ] Configure operational alerts for missing business-day editions and rising human-review rates.
- [ ] Verify end-to-end with a controlled regression test PR blocked by the CI gate before release.

**Acceptance:** CI blocks measured regressions; operators can trace cost, failures, and decisions per act.  
**Dependencies:** M1–M3.

## M5 — Production Hardening & Staging Validation

- [ ] Provision isolated staging environment mirroring production topology (`ADR-006`).
- [ ] Run multi-day staging soak test with automated daily pipeline runs and synthetic user journeys.
- [ ] Execute and verify PostgreSQL + object storage backup and full restore drill (meeting target RPO/RTO).
- [ ] Run concurrency/load tests on track-level locking, Celery retries, and outbox delivery.
- [ ] Conduct full LGPD & security audit (`security` agent + automated scans + Playwright `noindex`/IDOR E2E verification).
- [ ] Verify TLS, secrets separation, rate limiting, CSRF/cookie hardening, and rollback runbooks.

**Acceptance:** Staging passes soak, restore, load, and security/LGPD gates with zero unresolved blocking or non-blocking defects.  
**Dependencies:** M3, M4, accepted deployment/security ADRs.

## M6 — Public Launch & Community

- [ ] Deploy production MVP and verify synthetic end-to-end smoke checks on live infrastructure.
- [ ] Perform initial outreach in targeted approved-candidate groups and onboard first real users.
- [ ] Monitor real-user subscriptions, alert accuracy, publication-to-alert latency, and review workload daily.
- [ ] Design Telegram community bot commands and anti-spam/privacy rules (strictly opt-in, zero PII).
- [ ] Implement and launch Telegram group alert/lookup bot backed by transactional outbox deduplication.
- [ ] Evaluate WhatsApp only after Telegram stability and unit economics are proven.

**Acceptance:** Production serves real users reliably with verified alerts, active community bot, and zero Sev-1/2 bugs.  
**Dependencies:** M5.

## M7 — Multi-Source Expansion

- [ ] Repeat M0 technical and legal/terms validation for each new gazette source.
- [ ] Implement State Gazette adapter (e.g., Paraíba DOE) behind the shared source port.
- [ ] Integrate municipal gazettes via Querido Diário API.
- [ ] Ensure track isolation and common extraction schema across federal, state, and municipal sources.
- [ ] Build source-specific Golden Sets and verify baseline accuracy before enabling public alerts per source.

**Acceptance:** At least one state/municipal source runs evaluated and isolated alongside DOU without regressions.  
**Dependencies:** M6 and source governance.

## M8 — Full Production Stability & Portfolio Release

- [ ] Complete multi-week production stability review with real users (SLA, alert accuracy sampling, cost per active user).
- [ ] Resolve any post-launch usability, SEO, or edge-case issues surfaced by real gazette traffic.
- [ ] Publish complete reproducible benchmark history and architecture retrospective in `README.md`.
- [ ] Document at least one concrete regression caught by `evals/` before impacting users (zero PII).

**Acceptance:** Complete, battle-tested production product serving real users cleanly plus publication-ready portfolio evidence.  
**Dependencies:** M6, M7.

## Cross-Cutting Acceptance Criteria

- [ ] Every public rank traces back to an official gazette act and verbatim `trecho_fonte`.
- [ ] Idempotent reprocessing never duplicates positions, alerts, or avoidable LLM spend.
- [ ] Ambiguity or failed validation blocks automation and routes to review.
- [ ] Public pages expose zero candidate names; personal links remain private.
- [ ] Account deletion and official-source confirmation notices work end-to-end.
- [ ] Quality, cost, and operational metrics are reproducible and auditable.
