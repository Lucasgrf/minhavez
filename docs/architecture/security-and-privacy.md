# Security and Privacy (LGPD)

**Status:** Stage A security, auth, and LGPD retention policy approved (`2026-12-14`); verified before production launch in M5.

## 1. Data Classification

| Category | Examples | Proposed Handling |
| --- | --- | --- |
| Public official data | Edition, act, verbatim excerpt, official gazette URL | SHA-256 integrity; accessible to pipeline/reviewers; publish only non-PII fields |
| Extraction & audit | JSONB payload, confidence, prompt/schema/model versions, reviewer decision | Restricted to operators/reviewers; versioned with defined retention |
| Account & subscription | Email, subscribed track, target rank, alert preferences | Strictly private, minimal necessary; never rendered on public pages |
| Secrets | DB, LLM, email, and observability credentials | Environment/secret store only; never in Git, logs, or prompts |
| Telemetry | Act IDs, latency, cost, error codes, traces | Minimize/redact PII; isolated access and retention |

## 2. Controls by Trust Boundary

### Account & API
- Enforce authentication and server-side ownership checks on every subscription read/write/delete (anti-IDOR).
- Use **Magic Link** authentication (Resend / Supabase Auth) for end-user accounts and separate **RBAC** (`reviewer`/`admin`) for the review console; never rely on unguessable URLs for admin protection.
- Enforce rate limiting, input validation, CSRF protection matching the chosen session mechanism, and secure cookie flags.
- Account deletion immediately revokes subscriptions, removes/anonymizes primary personal records, and suppresses pending outbox deliveries; backups roll off within **30 days**.

### Frontend & Public Data
- Enforce explicit allowlist public DTOs; never serialize ORM models directly.
- Automated tests verify zero candidate names, user emails, subscribed ranks, or tokens appear in public HTML, SEO metadata, analytics, or URLs.
- Mark admin review and private account routes `noindex` and protect them server-side.

### Source & LLM Boundary
- Treat external gazette PDFs/XML/HTML as untrusted data (defend against embedded prompt injection).
- Separate system instructions from quoted gazette text; grant extraction models zero shell, DB, or HTTP mutation tools.
- Validate schemas, enums, bounds, domain cross-checks, and verbatim `trecho_fonte` deterministically in Python.
- LLM never decides access control, publishes directly, resolves person identity alone, or dispatches notifications.
- Send only necessary act segments to LLM providers after reviewing data retention and training opt-out terms.

### Admin Review Console
- Least-privilege role access + immutable audit log of reviewer, timestamp, before/after fields, and reason.
- Corrections never overwrite the original LLM payload; preserve as a new audit decision/version.

## 3. Primary Threats and Mitigations

| Threat | Impact | Proposed Controls |
| --- | --- | --- |
| Subscription exposure via IDOR | Leak of another user's private rank/email | Server-side ownership check on every object + cross-user access tests |
| PII leak on public SEO pages | Long-lived search engine indexing of personal data | Allowlist DTOs, render/metadata automated checks, zero candidate names |
| Prompt injection in gazette text | Manipulated JSON or instruction hijacking | Strict data isolation, tool-less LLM, deterministic validation, review gate |
| Plausible but wrong extraction | False alert or corrupted queue | Golden Set CI gate, conservative thresholds, review queue, official source link |
| Compromised provider API key | Unauthorized spend or data exposure | Minimal keys, rotation, budget caps, zero secrets in logs |
| Abused admin account | Unauthorized queue edit | Separate role, strong auth, immutable audit trail, rollback procedure |
| Telemetry leak (Langfuse/Sentry/logs) | Third-party replication of PII/secrets | Payload minimization/redaction, strict access, defined retention |
| Data loss or corruption | Lost history/subscriptions | Independent DB & object backups, integrity checks, tested restore drills |
| Duplicate or misrouted alert email | User confusion / privacy breach | Consent preferences, idempotency key, verified recipient ownership |

## 4. Data Minimization & Lifecycle

1. Store only `email + track + rank + preferences`; do **not** collect user civil full names.
2. Retention schedule: **5 years** for raw official gazette originals and extraction audit history; **90 days** for zero-PII Langfuse/Sentry telemetry and structured logs; **immediate** primary deletion on account removal with **30-day** backup roll-off.
3. Account deletion immediately revokes subscriptions and suppresses queued outbox deliveries.

## 5. Implementation Security Baseline

- TLS in transit; encryption at rest for DB and object storage.
- Secrets outside Git; strict credential/data separation across `dev`, `staging`, and `prod`.
- Parameterized ORM queries, upload/size validation, pinned dependencies, and CI vulnerability scanning.
- Tested incident-response runbook to unpublish bad pages, rotate keys, issue corrections, and notify affected users.
