# MinhaVez — SDD & Engineering Documentation

Working documentation derived from the initial proposal `Projeto2_MinhaVez_IA.docx` (v1.1, November 2026) and structured using **Spec-Driven Development (SDD)** plus an **Agent-Driven Development Lifecycle (ADLC)**. Stage A architectural decisions (`ADR-001` through `ADR-006`) were **Accepted on 2026-12-14**.

## Stages & Guides

1. **Specify** — [Product Specification](./01-specification.md): problem, personas, scope, functional requirements, domain rules, quality criteria, and acceptance criteria.
2. **Plan** — [Architecture & Delivery Plan](./02-plan.md): components, data flow, conceptual model, proposed choices, dependencies, and milestones **M0–M8**.
3. **Tasks** — [Implementation Backlog](./03-tasks.md): verifiable slices across Stage A and M0–M8 with dependencies and completion criteria.
4. **ADLC & Harness** — [ADLC, Agents, Skills & Local Verification](./04-adlc-and-harness.md): agent workflow, SDD + TDD + Clean Architecture, custom subagent profiles, Hydrogen effort policy, and local verification gates.
5. **Git & GitHub Workflow** — [Branching, Guardrails & Project Board](./05-git-and-github-workflow.md): Conventional Commits, Git Flow (`develop`/`main`/`hotfix/*`), 5,000-line PR guardrail, labels, milestones, epics, and Sprint Goal conventions.
6. **Implement** — ready to start **M0 (Source Validation)** after closing PR review; no product code has been started yet.

## Architecture Package

Detailed technical design lives in [architecture/](./architecture/README.md): system overview, processing and data model, interfaces and operations, quality attributes, security/privacy, and accepted ADRs.

## How to Review

- Review the product specification first and confirm MVP scope, queue semantics, privacy, and quality criteria.
- Review any future architectural proposals marked **Proposed** or **Pending** in `architecture/decisions/`.
- Adjust task slicing and M0–M8 ordering before starting M0 implementation.
- When accepting an ADR, update its status to `Accepted` and reconcile any affected specs.

## Source Traceability

| Source Document Topic | Primary Destination |
| --- | --- |
| Summary, problem, users, differentiation, organic growth | [Specification: Context & Objectives](./01-specification.md#1-context-and-objectives) |
| Portfolio alignment, scope, and success metrics | [Specification: Objectives & Scope](./01-specification.md#2-objectives-and-scope) |
| Architecture, daily flow, stack, and data model | [Plan: Architecture](./02-plan.md#1-proposed-architecture) |
| Extraction, hard cases, confidence, evals, cost, observability | [Specification: AI & Data Requirements](./01-specification.md#5-ai-and-data-requirements) & [Plan](./02-plan.md#2-processing-flow) |
| LGPD, risks, and liability boundaries | [Specification: Quality, Privacy & Risks](./01-specification.md#7-quality-privacy-and-risks) |
| Milestones M0–M8 and portfolio presentation | [Plan: Roadmap](./02-plan.md#5-roadmap-and-gates-m0m8-to-full-production) |

## Current Status

**Stage A Reviewed & Approved (2026-12-14).** Foundational ADRs (`ADR-001`–`ADR-006`), providers, and privacy/queue rules are signed off. DOU/INLABS access/registration verification runs as M0 Task #1 (with `in.gov.br` fallback behind the source port), and numeric quality targets/tolerances remain pending M1 baseline measurement rather than fabricated upfront.
