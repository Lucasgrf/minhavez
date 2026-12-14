# ADLC and Agent Harness Guide — MinhaVez

This document defines the **Agent-Driven Development Lifecycle (ADLC)**, engineering principles, runtime configuration, specialized subagent profiles, Hydrogen effort policy, and local verification procedures for **MinhaVez**.

---

## 1. ADLC Lifecycle (End-to-End Contribution Flow)

Every code, schema, prompt, or documentation change follows this 9-step lifecycle:

1. **Issue Intake:** Pick an issue from the current milestone/sprint that meets the **Definition of Ready** (`docs/05-git-and-github-workflow.md`). Confirm parent Epic, Sprint Goal, and any blocking dependencies (e.g., future Proposed ADRs).
2. **Context & Skills Loading:** Read `AGENTS.md`, relevant files in `docs/`, and `.agents/skills/SKILLS_INDEX.md`. Activate only the skills matching the task and milestone.
3. **SDD Specification & Plan:** **SDD defines WHAT to build.** Verify alignment with `docs/01-specification.md`, `docs/02-plan.md`, and `docs/03-tasks.md`. For non-trivial changes, draft a concise plan before touching production code.
4. **Specialized Delegation (When Beneficial):** Delegate independent, context-heavy tasks to `.agents/agents/<profile>.md`. The primary agent stays responsible for integration, contract consistency, and final verification.
5. **TDD Implementation:** **TDD guides HOW to implement.** Write a failing test first, watch it fail for the expected reason, write minimal Clean Code following Clean Architecture, and refactor cleanly.
6. **100% Local Functional Verification (Hard Pre-Push Gate):** Run `make check` (`validate-harness`, `lint`, `format-check`, `typecheck`, `test`, `eval-smoke`) plus any relevant Docker Compose integration or Playwright E2E checks **after the final edit**. Nothing may be pushed or marked ready for PR review with failing checks, skipped assertions, or unverified runtime behavior.
7. **Agent Code Review & Security Audit:** Invoke `qa-review` (and `security` for auth, DTO, LGPD, prompt, or secret changes). Because this portfolio project uses automated agent review alongside maintainer oversight, **both blocking and non-blocking findings must be resolved before merge** — avoiding follow-up bug-fix PRs for avoidable defects.
8. **Release & CI Gate:** Open a focused PR (`<= 5,000` net lines) from a feature branch into `develop` (or `develop` -> `main`, or `hotfix/*` -> `main`), pass all GitHub Actions checks, and merge cleanly.
9. **Post-Release Learning & Eval Loop:** Feed production/review anomalies into `evals/` Golden Set candidates (never auto-merged blindly), monitor Langfuse/Sentry metrics, and capture lessons via skills/rules without introducing unverified targets.

> **Product Domain Gate Preserved:** Automated agent review governs *software engineering changes* (code, tests, PRs). Inside the running MinhaVez application, **uncertain or low-confidence Official Gazette extractions still route to `pending_review`** before mutating public queues or sending user alerts (`ADR-004`, Accepted).

---

## 2. Engineering Principles

- **SDD + TDD:** SDD (`docs/`) anchors requirements, boundaries, and acceptance criteria; TDD drives unit/integration design and prevents regressions.
- **Clean Code:** Small single-purpose functions, shallow nesting, descriptive English names, no dead code or redundant AI boilerplate (`deslop`), and comments explaining *why* rather than *what*.
- **Clean Architecture:** Domain entities, queue state transitions, and deterministic act validators remain pure Python with **zero imports** of FastAPI, Celery, SQLAlchemy sessions, Langfuse, Sentry, or LLM/email SDKs. External I/O enters strictly through ports and adapters.
- **Pragmatic Design Patterns:** Apply patterns (Ports/Adapters, Transactional Outbox, Strategy per gazette source) only when solving a concrete, recognized problem. Never add abstractions or patterns by routine.

---

## 3. Antigravity Runtime Layout & Limitations

**Primary runtime:** Google Antigravity (`agy` CLI `1.5.30` / IDE / App) running **Hydrogen** (`gemini-4-hydrogen-*`).

| Asset | Native Workspace Path | Discovery & Loading Rule |
| --- | --- | --- |
| Root instructions | `AGENTS.md` | Always active (`always_on`), no YAML frontmatter, `< 24 KB` |
| Modular rules | `.agents/rules/*.md` | Flat 1-level scan; YAML frontmatter requires `trigger: always_on \| model_decision \| glob \| manual` |
| Skills catalog | `.agents/skills/<name>/SKILL.md` | Progressive disclosure (27 skills; 25 third-party unmodified + 2 custom) |
| Custom subagents | `.agents/agents/<name>.md` | Flat 1-level scan; requires `name`, `description`, `tools`, `subagent: true`, `model` |
| Lifecycle hooks | `.agents/hooks.json` + `.agents/hooks/*.py` | Protojson `stdin`/`stdout` command hooks |

### Documented Runtime Limitation (Verified)
- Antigravity custom subagent frontmatter supports `model: inherit | flash | pro` and does **not** support a per-subagent `effort` key or a pinned `gemini-4-hydrogen-*` string in `.agents/agents/*.md`.
- **Adopted solution:** All 6 custom subagents declare `model: inherit` (never invented unsupported YAML keys) and document recommended Hydrogen effort tiers inside their prompt body. Effort is controlled at the session/CLI level via `agy --model gemini-4-hydrogen-<tier> --effort <level>`.

---

## 4. Specialized Agent Profiles (`.agents/agents/`)

| Profile | Role & Scope | Explicit Non-Goals | Allowed Tools | Core Skills Referenced |
| --- | --- | --- | --- | --- |
| [`architect`](../.agents/agents/architect.md) | Clean Architecture, ports/adapters, SDD specs, ADR drafts | Writing production code, accepting/rejecting ADRs | `read_file`, `write_file`, `edit_file`, `search_web`, `send_message` | `senior-architect`, `brainstorming`, `dou-acts-domain` |
| [`backend-data`](../.agents/agents/backend-data.md) | Python 3.12+, FastAPI, PostgreSQL/Alembic, Celery/Redis, collectors | LLM prompt tuning, Next.js UI, self-approving PRs | `read_file`, `edit_file`, `write_file`, `run_command`, `send_message` | `python-pro`, `fastapi-pro`, `senior-data-engineer`, `postgresql`, `pdf-processing-pro`, `dou-acts-domain`, `test-driven-development`, `clean-code` |
| [`ai-evals`](../.agents/agents/ai-evals.md) | Prompts, structured schemas, `evals/`, cost funnel, Langfuse | Direct queue mutation, inventing M1 baselines, live CI LLM calls | `read_file`, `edit_file`, `write_file`, `run_command`, `send_message` | `senior-prompt-engineer`, `llm-evaluation`, `dou-acts-domain`, `langfuse-llm-observability`, `python-pro`, `test-driven-development` |
| [`frontend-seo`](../.agents/agents/frontend-seo.md) | Next.js App Router SSR/ISR, UI/UX (`pt-BR`), SEO, Playwright | Direct DB/Redis access, public PII, indexable admin pages | `read_file`, `edit_file`, `write_file`, `run_command`, `send_message` | `senior-frontend`, `react-best-practices`, `frontend-design`, `ui-ux-pro-max`, `seo-optimizer`, `webapp-testing`, `dou-acts-domain` |
| [`security`](../.agents/agents/security.md) | Threat modeling, IDOR/auth checks, LGPD zero-PII & secrets audit | Direct production code edits, destructive external tests | `read_file`, `run_command`, `send_message` | `senior-security`, `dou-acts-domain`, `langfuse-llm-observability`, `code-reviewer` |
| [`qa-review`](../.agents/agents/qa-review.md) | Diff review, bug hunting, TDD/Clean Code/`deslop`, 100% local gate | Rubber-stamping unverified work, unrelated refactors | `read_file`, `edit_file`, `write_file`, `run_command`, `send_message` | `code-reviewer`, `test-driven-development`, `webapp-testing`, `systematic-debugging`, `deslop`, `clean-code`, `observability-engineer` |

---

## 5. Hydrogen Effort Selection Matrix

Choose Hydrogen effort by **risk and complexity**, not duration alone. Split long-horizon tasks into checkpointed subtasks with explicit verification gates between checkpoints.

| Effort Tier | `agy` CLI Model / Flag | When to Use |
| --- | --- | --- |
| **Low** | `gemini-4-hydrogen-low` (`--effort low`) | Single-file doc/copy updates, small fixture additions, targeted lookups, trivial lint fixes |
| **Medium** | `gemini-4-hydrogen-medium` (`--effort medium`) | Multi-file feature endpoints, unit/integration test suites, Pydantic schemas, Next.js SSR/ISR routes, standard PR reviews |
| **High** | `gemini-4-hydrogen-high` (`--effort high`) | System architecture boundaries, PostgreSQL migrations & queue concurrency/reversal logic, security/LGPD audits, multi-step root-cause debugging, release readiness gates |

---

## 6. How to Verify Loaded Skills, Rules, Agents, and Hooks Locally

1. **Automated structural & runtime contract check:**
   ```bash
   make validate-harness
   make test
   ```
   `scripts/validate_harness.py` verifies `AGENTS.md` size/format, all 4 `.agents/rules/*.md` triggers, all 27 `.agents/skills/*/SKILL.md` YAML frontmatters, all 6 `.agents/agents/*.md` tool names & skill links, `.agents/hooks.json`, and `.env.example`. `tests/test_hooks.py` executes every hook script via `subprocess` using Antigravity's protojson `stdin`/`stdout` contract.

2. **Verify hooks interactively & via dry-run:**
   ```bash
   echo '{"toolCall":{"name":"run_command","args":{"CommandLine":"git push origin main"}}}' | (cd .agents && python3 ./hooks/pre_tool_guard.py)
   # Expected: {"decision": "deny", "reason": "..."}
   ```

3. **Inspect loaded customizations inside Antigravity:**
   - **Antigravity CLI:** Start an interactive session (`agy`) inside the repo root and open `/agents` to inspect custom subagents and `/skills` / prompt autocomplete to verify discovered skills. (Note: non-interactive `agy agents` outside a session exits `0` with empty stdout in `agy 1.5.30`.)
   - **Antigravity App / IDE:** Open **Customizations -> Installed / Rules / Skills** in the sidebar to verify workspace discovery from `AGENTS.md`, `.agents/rules/`, `.agents/skills/`, and `.agents/agents/`.
