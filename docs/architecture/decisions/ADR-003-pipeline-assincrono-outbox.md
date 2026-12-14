# ADR-003 — Asynchronous Pipeline with Persisted Checkpoints and Transactional Outbox

- **Status:** Accepted
- **Date:** 2026-12-14
- **Deciders:** Project maintainer

## Context

Gazette downloads, PDF/XML parsing, LLM extraction, human review, email delivery, and ISR revalidation can be slow, transient-failure-prone, or retried. A PostgreSQL transaction cannot span external email APIs or frontend revalidation calls.

## Decision

Use **Celery + Redis** for scheduling and async execution while persisting workflow checkpoints in PostgreSQL. Keep every job idempotent. Insert eligible notification (**Resend**) and page-revalidation (**Next.js ISR**) events into a transactional outbox table within the same DB transaction that commits an approved queue mutation; workers dispatch and reconcile externally afterwards.

## Alternatives

- Run the entire pipeline synchronously inside cron/HTTP handlers.
- Rely solely on Redis broker state without DB checkpoints.
- Send emails or revalidation webhooks inside an open DB transaction.
- Adopt a heavier workflow orchestrator upfront.

## Consequences

- Failures and retries recover cleanly without blocking API requests.
- Requires operating Redis and a **single active** Celery Beat scheduler.
- Transactional outbox prevents lost/duplicate dispatches, though unknown email provider timeouts still require reconciliation.
- Re-evaluate workflow engines later only if measured scale demands it.
