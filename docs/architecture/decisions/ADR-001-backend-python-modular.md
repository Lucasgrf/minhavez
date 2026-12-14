# ADR-001 — Modular Python Backend

- **Status:** Accepted
- **Date:** 2026-12-14
- **Deciders:** Project maintainer

## Context

Gazette ingestion, AI extraction, REST API, and background workers share schemas and domain rules. The project starts with a lean team and requires shared models without cross-service boilerplate.

## Decision

Keep a single Python 3.12+ backend in one repository managed with `uv`, organized into Clean Architecture domain/application modules and adapter ports. FastAPI serves HTTP traffic (`/api/v1`) and Celery runs background jobs outside request threads. Do not start with microservices.

## Alternatives

- Split API and pipeline into separate languages/repositories.
- Microservices per source, AI extractor, queue, and accounts.
- Unstructured monolith without module boundaries.

## Consequences

- Shared schemas/rules and simpler deployment.
- API and workers share a release cycle; module import boundaries must be enforced.
- Process or service extraction remains straightforward later if measured bottlenecks require it.
