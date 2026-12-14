# Quality Attributes and Pending Targets

**Status:** Approved qualitative priorities (`2026-12-14`); numeric eval tolerances and production SLOs remain pending M1 baseline and M5 soak testing.

## 1. Priority Order

1. **Correctness & alert safety:** false alerts erode trust and risk real candidate harm. Uncertainty must block automation.
2. **Auditability:** trace every published queue rank back to edition, verbatim `trecho_fonte`, extraction version, and validation/review decisions.
3. **Privacy (LGPD):** zero personal account or candidate PII on public pages, open traces, logs, or metric labels.
4. **Reprocessability:** upgrade parsers/prompts/models without losing originals or overwriting audit history.
5. **Cost efficiency:** deterministic pre-LLM filtering, model routing, hash caching, and spend tracking per act.
6. **Timeliness:** collect and process daily editions on the same business day.
7. **Operational simplicity:** single modular Python backend and minimal MVP infrastructure.

## 2. Verifiable Scenarios

| Attribute | Scenario | Architectural Criterion |
| --- | --- | --- |
| Correctness | Extraction fails validation or confidence threshold | Zero public queue changes or alerts; routed to review with evidence |
| Auditability | User/reviewer questions a published rank | Retrieve official act, `trecho_fonte`, schema/prompt versions, and review record |
| Idempotency | Worker retries a timed-out job | Zero duplicate acts, queue entries, or notifications |
| Recovery | Redis or worker restarts mid-edition | Resume cleanly from PostgreSQL checkpoints with original preserved |
| Privacy | Anonymous user requests public page | Response contains zero candidate names, emails, or personal rank links |
| Cost control | Identical edition/segment is reprocessed | SHA-256 hash cache avoids duplicate LLM spend; cost logged |
| Timeliness | Edition publishes on a business day | Pipeline targets same-day collection and alerting |
| Extensibility | New gazette source added in M7 | New adapter implements source port without duplicating queue/review logic |
| LLM security | Gazette text embeds prompt injection | Treated strictly as untrusted data; extraction model has zero state-mutating tools |

## 3. Targets Still Pending Calibration

Do **not** fabricate SLOs or accuracy numbers before measuring in M1/M5:
- Monthly API & public-page availability target.
- P95/P99 latency for public pages and review console.
- Daily collection window and same-day alert SLA.
- PostgreSQL & object-storage RPO/RTO targets.
- Expected daily edition/act volume and retention windows.
- Monthly LLM, storage, observability, and email budgets.
- Per-field precision/recall targets and CI regression tolerances (post-M1 baseline).
- Acceptable manual-review fraction and spike alert thresholds.

## 4. Evolution Strategy

- Measure the critical path before optimizing (`collect -> triage -> extract -> review -> apply -> notify`).
- Scale Celery workers horizontally if backlog grows while respecting provider rate limits and daily budget caps.
- Keep FastAPI stateless for horizontal scaling.
- Tune PostgreSQL indexes from real production query plans; use on-demand ISR caching for public pages.
- Split services/databases only when measured bottlenecks or security boundaries justify operational overhead.

## 5. Design Risks

- **Uncalibrated confidence scores:** raw model scores are not reliable probabilities; calibrate against M1 Golden Set error rates.
- **Varying exam rules:** quota alternation and withdrawal rules vary by notice (*edital*); avoid hardcoding one federal-only rule.
- **Provider lock-in:** isolate LLM, email, and observability behind ports and version every output.
- **Sensitive telemetry leaks:** minimize/redact payloads before sending to Langfuse, Sentry, or logs.
- **Uncertain delivery timeouts:** outbox + idempotency keys + reconciliation mitigate DB-vs-email split-brain.
