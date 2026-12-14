---
name: langfuse-llm-observability
description: >-
  LLM observability in Langfuse, inference cost controls, pipeline metrics, and
  operational alerting for the MinhaVez project. Use whenever instrumenting LLM calls,
  versioning prompts/schemas, implementing pre-LLM triage, hash caching, or batching,
  connecting Langfuse or Sentry to backend/workers, configuring CI eval dataset runs,
  or defining dashboards, budgets, and operational alerts.
---

# LLM Observability and Cost Controls (MinhaVez)

This skill standardizes tracing in **Langfuse**, inference cost discipline, telemetry separation with **Sentry**, and operational alerting for the Official Gazette pipeline.

---

## 1. Langfuse Trace Contract (1 Trace per Processed Act)

Each processed candidate act emits **exactly one trace** in Langfuse correlated with PostgreSQL (`extractions.trace_id`):

- **Required identifiers and tags:**
  - `trace_id` (persisted in `extractions.trace_id`) and `session_id` = `edition_id` (groups all acts from the same DOU/DOE edition).
  - `metadata`: `edition_id`, `act_id`, `correlation_id`, `source` (e.g., `dou_inlabs`), `environment` (`dev`, `ci`, `staging`, `prod`), `schema_version`, `content_hash`.
  - `tags`: `source`, `tipo_ato` (once classified), `route` (`small_model` | `large_model` | `cache_hit`), `decision` (`approved` | `pending_review` | `rejected`).
- **Span/generation structure inside each trace:**
  1. `triage_rules` (span): deterministic/regex filter outcome and discard/pass reason.
  2. `triage_llm` (generation, optional): executes only when deterministic rules are inconclusive.
  3. `extract_llm` (generation): model key, `prompt_name`, `prompt_version` (linked to Prompt Management or Git SHA), `input` (sanitized segment or reference + `content_hash`), `output` (raw structured JSON), `usage` (`input_tokens`, `output_tokens`, `cached_tokens`), `calculated_cost_usd`, and `latency_ms`.
  4. `deterministic_validation` (span): executed validation rules, `passed: bool`, low-confidence fields, and final routing (`approved` or `pending_review`).
- **Scores and Evals:**
  - When a human reviewer confirms, corrects, or rejects an item in `pending_review`, log a `score` on the Langfuse trace (`human_review_agreement`, `corrected_fields_count`) to feed new candidate cases into the Golden Set.
  - Golden Set runs in GitHub Actions (M1/M4+) log a `dataset_run` in Langfuse tagged with `commit_sha` and `environment=ci` for before/after comparison. (Smoke tests in CI must not make live LLM calls or require real Langfuse secrets.)

---

## 2. Cost-Control Rules (4-Layer Funnel)

Keep monthly inference spend sustainable even across thousands of official gazette pages per day:

1. **Layer 1 — Deterministic pre-LLM triage:**
   - Filter by gazette section, agency, keywords, and personnel-act regexes (`nomear`, `convocar`, `tornar sem efeito`, `retificar`, `concurso público`, `edital`, `classificação`) **before** invoking any paid model.
   - Clearly out-of-scope sections (e.g., procurement notices, contract abstracts) are discarded at zero LLM cost and counted in discard metrics.
2. **Layer 2 — Hash-based extraction cache:**
   - Cache key: `sha256(normalized_act_text) + prompt_version + schema_version + model_key`.
   - Celery retries, idempotent re-runs, or identical republications reuse cached/persisted extractions without re-calling the LLM provider.
3. **Layer 3 — Model routing (small vs. large):**
   - **Small/low-cost model:** ambiguous triage and straightforward single/short-list acts.
   - **Larger/higher-capability model:** reserved for hard cases — long candidate lists, broken tables, `retificacao`, `tornar_sem_efeito`, or fallback when the small model fails schema/confidence validation.
4. **Layer 4 — Batching and Budget Guardrails:**
   - Evaluate provider Batch API for historical backfills or non-urgent batches; keep standard async worker flow for daily editions to meet the same-day alert target.
   - Enforce chunk-appropriate `max_tokens`, explicit timeouts, bounded retries with backoff, and a **daily/monthly budget cap (circuit breaker)** that pauses non-critical extractions before overspending.

**Architectural isolation:** the Langfuse client sits behind a telemetry adapter port. A Langfuse network outage must **never** crash the extraction pipeline (fail-open for telemetry; fail-closed only for domain validation).

---

## 3. Telemetry Privacy and Hygiene (LGPD)

- **No secrets or account PII:** never send API keys, tokens, passwords, user emails, or subscription records to Langfuse traces, Sentry events, or structured logs.
- **Safe metric labels:** never use user/candidate `email` or `name` as a metric tag, label, or plaintext `user_id`.
- **Minimization:** send only the relevant act segment to the LLM provider and Langfuse (never an entire multi-hundred-page edition), enforcing environment-specific retention.

---

## 4. Pipeline Metrics and Operational Alerts

### Mandatory Daily Metrics
- **Ingestion:** expected vs. collected editions, segmented acts per edition.
- **AI funnel:** % discarded by deterministic rules, % `cache_hit`, `small_model` vs. `large_model` split, schema/provider error rate.
- **Quality:** `pending_review` routing rate, human correction rate per field, per-field Golden Set accuracy.
- **Efficiency:** average cost per act and per edition, daily/monthly cumulative spend, end-to-end latency (official publication -> queue/alert).

### Mandatory Operational Alerts
1. **Collector missing new edition on a business day:** fire alert after the expected DOU/INLABS publication window; explicitly distinguish official non-publication days (holidays/recess) from network/parser failures.
2. **Rising human-review rate:** alert when `pending_review` fraction spikes above the recent rolling baseline (signals gazette layout drift or prompt regression).
3. **Budget threshold exceeded:** warning alert (e.g., 80% of daily/monthly cap) and critical alert at 100% engaging LLM throttling/circuit breaker.
4. **Technical health (Sentry + Workers):** consecutive collector/LLM/DB failures, growing Celery backlog without drain, or persistent email/revalidation outbox failures.

---

## 5. Langfuse vs. Sentry Boundary

- **Langfuse:** extraction quality, prompt/schema versions, token usage, cost, LLM latency, Golden Set evals, and human-review scores.
- **Sentry:** application exceptions (FastAPI, Celery workers, Next.js), stack traces, adapter/infra failures, and `correlation_id` breadcrumbs (zero PII).

---

## 6. Checklist for PRs Touching LLM or Telemetry

- [ ] Every LLM call emits 1 Langfuse trace linked to `extractions.trace_id`?
- [ ] `prompt_version`, `schema_version`, and `model_key` persisted in both trace and DB?
- [ ] Deterministic triage and hash cache run before any LLM call?
- [ ] Larger model triggered only by explicit complexity/fallback criteria?
- [ ] Telemetry adapter is fail-open and logs zero user PII or secrets?
- [ ] Budget caps, `max_tokens`, and operational alerts preserved?
