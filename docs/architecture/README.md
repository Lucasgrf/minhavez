# MinhaVez Architecture

**Status:** Approved Target Architecture (`ADR-001`–`ADR-006` Accepted on `2026-12-14`).  
**Scope:** Target architecture for the DOU/INLABS MVP and its foreseeable extensions.  
**Method:** Structured around boundaries and responsibilities, data flows, planned dependencies, trade-offs, security, quality attributes, and recorded architectural decisions (`senior-architect`).

## Documents

1. [System Overview and Boundaries](./overview.md) — system context, containers, and trust boundaries.
2. [Data, States, and Processing](./data-and-processing.md) — conceptual entities, lifecycle, transactions, async jobs, and idempotency.
3. [Interfaces, Dependencies, and Operations](./interfaces-and-operations.md) — APIs, integrations, deployment, failure modes, and observability.
4. [Quality Attributes](./quality-attributes.md) — priorities, verifiable scenarios, and pending targets.
5. [Security and Privacy](./security-and-privacy.md) — data classification, boundary controls, threat model, and LGPD posture.
6. [ADRs](./decisions/README.md) — accepted architectural decisions, alternatives, and consequences.

## Conventions

- **Accepted:** Recorded in `decisions/` on `2026-12-14`; any change requires a superseding ADR.
- **Pending calibration:** Post-M1 numeric eval thresholds/tolerances and post-M2/M5 latency/SLA targets.
- Functional requirements live in [`../01-specification.md`](../01-specification.md); the M0–M8 roadmap lives in [`../02-plan.md`](../02-plan.md).
- The architecture favors the simplest system that satisfies the MVP; premature microservices or distributed orchestration are explicit non-goals.

## Current Scope Limit

No product application code or runtime dependency manifests exist yet (only the repository harness and `evals/` smoke skeleton). This package documents **planned** dependencies and must be reconciled once M0–M3 product code is implemented.
