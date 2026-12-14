---
trigger: model_decision
description: "Apply when creating branches, writing commits, opening or reviewing pull requests, managing GitHub issues/milestones, or checking the 5,000-line PR guardrail."
---

# Git, PR & GitHub Delivery Rules

1. **Conventional Commits & atomic changes:** Use `<type>(<scope>): <imperative summary>` in English (`feat`, `fix`, `docs`, `chore`, `refactor`, `test`, `ci`). Keep commits atomic and scoped to one logical change.
2. **Branching workflow:**
   - `feat/*`, `fix/*`, and `docs/*` branch from `develop` and return via PR to `develop`.
   - `develop` merges into `main` via PR after full local and CI verification.
   - `hotfix/*` branches from `main`, merges into `main` via PR, and must be synced back to `develop` via PR.
   - Never push directly to `main` or `develop`, never force-push shared branches, and never leave broken builds on shared branches.
3. **100% locally functional gate:** Do not push or mark a PR ready for merge until `make check` and all relevant local integration/E2E tests pass 100%. Resolve both blocking and non-blocking review findings before merging.
4. **5,000-line PR guardrail:** Keep PRs small and focused. Net diff (`additions + deletions`, excluding lockfiles and explicit generated files) must stay `<= 5,000` lines unless the maintainer explicitly adds the `exception:large-pr` label with justification.
5. **Respect current harness boundaries:** When working on harness setup, do not commit, switch branches, push, accept/reject proposed ADRs, or create product backlog issues prematurely.
