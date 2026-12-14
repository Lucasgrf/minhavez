# ADR-004 — Assistive Google Gemini LLM with Deterministic Validation and Conservative Review Gate

- **Status:** Accepted
- **Date:** 2026-12-14
- **Deciders:** Project maintainer

## Context

Official gazette acts vary widely in phrasing and table layout. Extraction errors can corrupt appointment queues and trigger harmful user alerts; valid JSON syntax alone does not prove semantic correctness.

## Decision

Use deterministic rules for pre-filtering and validation, structured outputs via **Google Gemini API** (paid zero-training tier behind a swappable LLM port: **`gemini-3.5-flash-lite`** for triage and simple acts, **`gemini-4-hydrogen`** for hard cases/fallbacks — replacing deprecated `2.5` series), and per-field confidence for routing, bounded by an initial **US$ 15–30/month** spend cap with circuit breaker.

Apply a **conservative mandatory `pending_review` gate**:
- The LLM never writes directly to the public queue or dispatches alerts.
- `retificacao`, `tornar_sem_efeito`, acts missing `concurso_ref`, table/candidate count mismatches, invalid schemas, or any critical field below the M1-calibrated confidence threshold **always** route to `pending_review`.
- Simple `nomeacao` and `convocacao` acts passing 100% of deterministic checks and the M1-calibrated threshold may auto-approve.

## Alternatives

- Regex-only extraction without LLMs.
- Auto-publish any syntactically valid LLM JSON output.
- Require manual review on 100% of gazette acts indefinitely.
- Send entire multi-hundred-page editions to an LLM without pre-filtering.

## Consequences

- Errors and uncertainty become explicit, auditable, and safe.
- Numeric confidence thresholds and CI regression tolerances remain explicitly pending until the M1 Golden Set baseline is measured.
- Swappable LLM port prevents vendor lock-in if benchmarks later favor another provider.
