# MinhaVez — Agent Harness & Engineering Contract

**MinhaVez** tracks Brazilian civil-service appointment queues (*concursos públicos*) from Official Gazettes (starting with **DOU / INLABS**), extracts structured personnel acts using LLMs with strict JSON schemas, routes uncertain or inconsistent cases to review, resolves auditable queue positions, and notifies subscribers when their rank approaches.

> **Current repository phase:** Repository harness and Stage A architecture/specification decisions are complete (`ADR-001` through `ADR-006` **Accepted** on `2026-12-14`). **M0/M1 and product code have NOT started.** Do not invent M1 numeric eval baselines or regression tolerances before M1 measurement.

---

## 1. Runtime & Directory Structure (Antigravity / Hydrogen)

- **Primary runtime:** Antigravity (`agy` CLI / IDE / App) using Hydrogen models (`gemini-4-hydrogen-low`, `gemini-4-hydrogen-medium`, `gemini-4-hydrogen-high`).
- **Native customization paths:**
  - `AGENTS.md` — always-on root instructions (this file).
  - `.agents/rules/*.md` — scoped modular rules (`always_on`, `glob`, `model_decision`).
  - `.agents/skills/<name>/SKILL.md` — 27 skills (25 unmodified third-party + 2 custom domain/observability skills). See `.agents/skills/SKILLS_INDEX.md`.
  - `.agents/agents/<name>.md` — 6 specialized custom subagents (`architect`, `backend-data`, `ai-evals`, `frontend-seo`, `security`, `qa-review`).
  - `.agents/hooks.json` & `.agents/hooks/*.py` — lifecycle safety guards and post-edit validation.
- **Runtime limitation note:** Antigravity custom subagent frontmatter supports `model: inherit | flash | pro` and does not expose a per-subagent `effort` field. Custom subagents use `model: inherit`, and Hydrogen effort (`low` / `medium` / `high`) is selected per session/CLI invocation (`--model` / `--effort`) based on **risk and complexity** (not time alone):
  - **`low`:** small, bounded, single-file or mechanical edits/lookups.
  - **`medium`:** multi-file feature implementation, tests, schemas, or standard refactors.
  - **`high`:** high-risk architecture, security/LGPD boundaries, database migrations, concurrency/outbox logic, or multi-step debugging; break long tasks into checkpointed subtasks.

---

## 2. Planned Stack & Package Management

- **Backend, pipeline, evals:** Python 3.12+, **`uv`**, FastAPI, Pydantic v2, SQLAlchemy 2, Alembic, Celery + Celery Beat + Redis, managed PostgreSQL (Supabase/Neon) + JSONB, Cloudflare R2 (object storage), `httpx`, `pytest`, `Ruff`, `mypy` (strict), Google Gemini API (`gemini-3.5-flash-lite` + `gemini-4-hydrogen`, paid zero-training tier, US\$ 15–30/month cap), Resend (email + Magic Link auth), Langfuse, Sentry.
- **Frontend (M3+):** Next.js (App Router, SSR/ISR on Vercel), TypeScript, Tailwind CSS. **Always detect the existing lockfile/package manager** (`pnpm-lock.yaml`, `package-lock.json`, `yarn.lock`, `bun.lockb`) before choosing or running a JS package manager.
- **Local infra:** Docker Compose (`docker-compose.yml`) with PostgreSQL 16 and Redis 7.

---

## 3. Language Policy

- **English everywhere in the repo:** all code, comments, docstrings, documentation (`docs/`, `README.md`), commit messages, PRs, issues, labels, templates, rules, agent profiles, and custom skills must be written in **English**.
- **Exceptions:**
  1. **Official gazette text & domain enums:** never translate raw DOU/DOE excerpts or canonical enum/field names (`tipo_ato`: `nomeacao`, `convocacao`, `retificacao`, `tornar_sem_efeito`, `desistencia`, `outro`; `tipo_vaga`: `ampla`, `PcD`, `cotas`).
  2. **Third-party skills:** never modify third-party skills under `.agents/skills/`.
  3. **End-user product UI copy:** user-facing pages, emails, and legal notices remain in **Brazilian Portuguese (`pt-BR`)** unless the maintainer records a different decision.

---

## 4. Development Methodology (ADLC, SDD, TDD, Clean Architecture)

Full lifecycle details live in `docs/04-adlc-and-harness.md`. Core rules:

1. **SDD defines WHAT to build; TDD guides HOW to implement.** Read `docs/01-specification.md`, `docs/02-plan.md`, `docs/03-tasks.md`, and relevant ADRs before changing behavior; write a failing test first, make it pass minimally, then refactor.
2. **Clean Code & Clean Architecture:** keep domain logic pure and isolated from FastAPI, Celery, PostgreSQL, LLM, or email SDKs via explicit ports/adapters. Use Design Patterns only when solving a concrete, recognized problem — never introduce patterns by routine.
3. **Delegation:** delegate only independent tasks that benefit from specialized context to `.agents/agents/*` subagents. The primary agent remains responsible for integration, end-to-end verification, and final review.
4. **100% locally functional gate (portfolio quality):** nothing may be pushed or pass review until verified **100% functional locally** (`make check`, E2E/integration checks where applicable, clean diff). Avoid pushing broken code that causes follow-up fix PRs.
5. **Automated + maintainer review:** a specialized review agent (`qa-review` + `security` when sensitive) validates changes and resolves **both blocking and non-blocking findings** before merge; domain human review remains mandatory for uncertain DOU extractions at runtime.

---

## 5. Non-Negotiable Domain & Safety Invariants

- **Human review gate for uncertain extractions:** the LLM never mutates the public queue or dispatches alerts directly. `retificacao`, `tornar_sem_efeito`, acts missing `concurso_ref`, table/count mismatches, schema errors, or any critical field below M1-calibrated thresholds always route to `pending_review`. Simple `nomeacao`/`convocacao` acts passing 100% of deterministic checks and thresholds may auto-approve.
- **Recall priority:** omitting an approved candidate is worse than routing to review. Preserve `trecho_fonte` verbatim for every extracted act.
- **LGPD & Zero PII:** public pages, SEO metadata, URLs, logs, Langfuse traces, and Sentry events must **never** expose candidate names, user emails, or personal subscription data. Public pages display only aggregated rank state via allowlist DTOs.
- **Official source & disclaimer:** every alert includes the direct link to the official gazette act and advises users to confirm at the official source.
- **Idempotency:** edition/act ingestion (`content_hash` + `stable_key`), queue transactions, and transactional outbox alerts must survive retries and reprocessing without duplicating effects or costs.
- **No secrets or real DOU/PII in Git:** never commit `.env`, API keys, private keys, or real gazette dumps/personal data.

---

## 6. Git & GitHub Workflow Summary

Full rules live in `docs/05-git-and-github-workflow.md`:
- **Conventional Commits** (`feat:`, `fix:`, `docs:`, `chore:`, `refactor:`, `test:`, `ci:`), atomic commits.
- **Branching:** `feat/*`, `fix/*`, `docs/*` branch from `develop` and return via PR; `develop` merges into `main` via PR; `hotfix/*` branches from `main`, merges to `main` via PR, then syncs back to `develop` via PR. Never push directly to `main` or `develop`.
- **PR size guardrail:** diffs exceeding **5,000 added + removed lines** (excluding lockfiles and explicit generated files) fail CI unless approved with label `exception:large-pr`. Split features into small, reviewable PRs.

---

## 7. Canonical Local Commands

```bash
uv sync --dev          # Install local Python 3.12+ dev toolchain into .venv
make check             # Run full offline local gate: validate-harness, lint, format-check, typecheck, test, eval-smoke
make validate-harness  # Verify AGENTS.md, rules, 27 skills, 6 agents, hooks.json, and .env.example
make lint              # Run Ruff linter
make format-check      # Verify Ruff formatting
make typecheck         # Run mypy (strict)
make test              # Run pytest suite
make eval-smoke        # Run offline synthetic smoke evals (no LLM calls, no secrets)
make docker-up         # Start local PostgreSQL + Redis via docker compose
```

---

## 8. Key Navigation Pointers

- **Product & Architecture SDD:** `docs/README.md`, `docs/01-specification.md`, `docs/02-plan.md`, `docs/03-tasks.md`, `docs/architecture/README.md`
- **ADLC & Harness Guide:** `docs/04-adlc-and-harness.md`
- **Git, CI & GitHub Project Guide:** `docs/05-git-and-github-workflow.md`
- **Skills Index:** `.agents/skills/SKILLS_INDEX.md`
