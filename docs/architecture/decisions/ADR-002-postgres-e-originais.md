# ADR-002 — Managed PostgreSQL and Cloudflare R2 Object Storage

- **Status:** Accepted
- **Date:** 2026-12-14
- **Deciders:** Project maintainer

## Context

The system requires ACID transactions for queue mutations and user subscriptions, relational filtering per track, and versioned JSON extraction records plus raw official gazette files for auditability and reprocessing.

## Decision

Use **managed PostgreSQL** (Supabase or Neon) as the domain source of truth; reserve `JSONB` strictly for versioned extraction/audit payloads while keeping integrity and query fields in typed relational columns. Store raw official editions in private **Cloudflare R2** (S3-compatible) object storage, referenced by object key and SHA-256 hash in PostgreSQL, with a **5-year retention window** for official originals and extraction audit history.

## Alternatives

- Store raw PDFs directly in PostgreSQL BLOBs.
- Use a document/NoSQL-only store.
- Store only remote URLs and re-download on reprocess.

## Consequences

- Strong transactional guarantees for queue mutations and outbox delivery, plus provider-managed PostgreSQL backups.
- Database and Cloudflare R2 retention/backups stay coordinated and isolated across `dev`, `staging`, and `prod`.
- `JSONB` must not become an unvalidated substitute for core relational constraints.
