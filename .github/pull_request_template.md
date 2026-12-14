## Summary
- **Related Issue / Epic:** `#`
- **Milestone:** (e.g., `M0`, `M1`, `M2`, ...)
- **SDD Spec / Plan Reference:** `docs/...`

## Changes Made
- Describe what changed and why.

## Local Functional Verification (100% Required Before Push/PR)
- [ ] `make check` passed locally after the final edit (`validate-harness`, `lint`, `format-check`, `typecheck`, `test`, `eval-smoke`)
- [ ] Integration / E2E / Docker Compose checks run locally where applicable (attach commands & observed output below)
- [ ] No broken intermediate state, dead code, or AI slop left behind

## Agent Review & Quality Checklist
- [ ] Reviewed by `qa-review` agent (all blocking **and** non-blocking findings resolved)
- [ ] Reviewed by `security` agent when touching auth, API DTOs, LGPD, prompts, or secrets
- [ ] Clean Architecture dependency rule preserved (domain free of framework/SDK imports)
- [ ] TDD followed (tests added/updated before or alongside behavior changes)

## Domain, LGPD & AI Invariants
- [ ] Zero PII exposed on public pages, SEO metadata, URLs, logs, Langfuse traces, or Sentry events
- [ ] Uncertain or invalid extractions route to `pending_review` (never auto-publish/alert)
- [ ] Every alert includes the official gazette URL and confirmation disclaimer (UI copy in `pt-BR`)
- [ ] No real DOU dumps, real PII, or secrets committed

## PR Size Guardrail
- [ ] Net diff (excluding lockfiles and generated files) is `<= 5,000` added + removed lines, **or** `exception:large-pr` is approved and justified below.
