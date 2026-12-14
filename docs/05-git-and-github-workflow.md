# Git, CI, and GitHub Project Workflow — MinhaVez

This guide defines version control, branching, PR size guardrails, GitHub Issues/Project conventions, and Definition of Ready / Done criteria for **MinhaVez**.

---

## 1. Commit Convention (Conventional Commits)

All commit messages and PR titles must be in **English** using Conventional Commits:

```text
<type>(<optional-scope>): <imperative lowercase summary>
```

Allowed types:
- `feat`: new user-facing or pipeline capability
- `fix`: bug fix with regression test
- `docs`: documentation, SDD specs, ADRs, harness guides
- `chore`: repo config, tooling, dependencies, templates
- `refactor`: behavior-preserving code restructuring
- `test`: adding or improving tests or synthetic eval fixtures
- `ci`: GitHub Actions workflows and automated gates

**Atomic commit rule:** each commit represents one logical, locally verified change (never bundle unrelated refactors, formatting sweeps, and feature work in a single commit).

---

## 2. Branching Model and Flow

```text
main         (protected production branch; releases from develop or hotfix/* via PR only)
 └── develop (protected integration branch; receives feat/*, fix/*, docs/* via PR)
      ├── feat/<slug>
      ├── fix/<slug>
      └── docs/<slug>
main ──> hotfix/<slug> ──PR──> main ──PR──> develop
```

1. **`feat/*`, `fix/*`, `docs/*`:** branch from `develop` and merge back into `develop` via Pull Request.
2. **`develop` -> `main`:** merge `develop` into `main` via Pull Request only after 100% local verification, agent review sign-off, and green CI.
3. **`hotfix/*`:** branch from `main` for urgent production fixes, merge into `main` via PR, then **immediately open a sync PR from `main` (or the hotfix merge) back into `develop`** so fixes never diverge.
4. **Prohibited actions:** direct pushes to `main` or `develop`, `--force` pushes, or branch deletions on protected branches.

### Branch Protection Policy
- **`main`:** Protected via GitHub branch protection:
  - Require pull request before merging
  - Require status checks to pass (`harness-and-python-checks`, `pr-size-guardrail`)
  - Block force-pushes (`allow_force_pushes: false`)
  - Block branch deletions (`allow_deletions: false`)
  - Enforce for administrators (`enforce_admins: true`)
- **`develop`:** Apply the identical branch protection rule immediately after pushing the initial `develop` branch from `main`.

---

## 3. PR Size Guardrail (5,000-Line Limit)

Oversized PRs hide bugs and overload review. Automated CI (`pr-size-guardrail` in `.github/workflows/ci.yml`) enforces:

- **Limit:** `additions + deletions <= 5,000` lines per PR.
- **Explicitly excluded from the line count:**
  - Lockfiles: `uv.lock`, `package-lock.json`, `pnpm-lock.yaml`, `yarn.lock`, `bun.lockb`
  - Minified/generated artifacts: `*.min.js`, `*.min.css`, `*.generated.*`, `**/__generated__/**`
- **Exception rule:** Large features must be split into smaller, stacked or milestone-sliced PRs. If a single PR legitimately exceeds 5,000 counted lines (e.g., initial framework scaffold or large vendored skill import), the maintainer must explicitly apply the **`exception:large-pr`** label with a written justification in the PR description.

---

## 4. GitHub Labels Taxonomy

| Category | Labels |
| --- | --- |
| **Type** | `type:epic`, `type:feature`, `type:task`, `type:bug`, `type:docs`, `type:harness` |
| **Area** | `area:backend`, `area:data-pipeline`, `area:ai-evals`, `area:frontend-seo`, `area:infra-ci`, `area:security-lgpd`, `area:docs` |
| **Priority** | `priority:p0-critical`, `priority:p1-high`, `priority:p2-medium`, `priority:p3-low` |
| **Effort** | `effort:xs`, `effort:s`, `effort:m`, `effort:l` |
| **Workflow / Guardrails** | `exception:large-pr`, `status:blocked`, `review:agent-approved` |

---

## 5. Milestones, Epics, Sprints & Backlog Hierarchy

- **Milestones (`M0`–`M8`):** One GitHub Milestone per roadmap stage from `docs/02-plan.md`:
  - `M0: Source Validation`
  - `M1: Golden Set v0 & Baseline`
  - `M2: Daily Autonomous Pipeline`
  - `M3: MVP Product`
  - `M4: Quality Gates & Observability`
  - `M5: Production Hardening & Staging`
  - `M6: Public Launch & Community`
  - `M7: Multi-Source Expansion`
  - `M8: Full Production Stability & Portfolio Release`
- **Epics (`type:epic`):** Represent cohesive milestone deliverables or harness initiatives and link child `type:task` / `type:feature` issues using GitHub sub-issues / task lists.
- **Sprints & Sprint Goal:** Work is organized in time-boxed iterations on the existing GitHub Project board, each carrying an explicit **Sprint Goal** sentence (e.g., Harness Sprint Goal: *"Validate the repository harness and prepare the project to begin M0/M1."*).

---

## 6. Definition of Ready (DoR) & Definition of Done (DoD)

### Definition of Ready (before starting an issue)
- [ ] Clear scope, parent Epic, Milestone, Type, Area, Priority, and Effort labels assigned.
- [ ] Aligned with `docs/01-specification.md` / `docs/02-plan.md` and no unresolved Stage A / ADR blockers.
- [ ] Explicit local verification and acceptance criteria written in the issue body.

### Definition of Done (before closing / merging)
- [ ] All acceptance criteria satisfied with TDD tests covering happy paths and edge cases.
- [ ] **`make check` passes 100% locally** after the final edit (`validate-harness`, `lint`, `format-check`, `typecheck`, `test`, `eval-smoke`) plus relevant integration/E2E tests.
- [ ] `qa-review` agent (and `security` agent when applicable) reviewed the diff and **all blocking and non-blocking findings are resolved**.
- [ ] PR diff passes the 5,000-line guardrail (or has approved `exception:large-pr`) and all GitHub Actions CI jobs are green.
- [ ] Zero PII exposed, zero secrets committed, and relevant `docs/` updated.
