---
trigger: glob
globs: "*.ts, *.tsx, frontend/**"
description: "Next.js App Router, SSR/ISR, TypeScript, package manager detection, zero-PII public DTOs, and pt-BR product copy rules."
---

# Frontend Next.js, TypeScript & SEO Rules

1. **Package manager detection:** Before installing or running frontend commands, inspect the frontend directory for an existing lockfile (`pnpm-lock.yaml`, `package-lock.json`, `yarn.lock`, `bun.lockb`) and use that exact package manager.
2. **API boundary:** Next.js communicates exclusively with FastAPI over versioned HTTP contracts (`/api/v1/...`). Never connect Next.js directly to PostgreSQL or Redis.
3. **SSR/ISR & SEO without PII:**
   - Public contest/track pages use SSR/ISR and on-demand revalidation triggered by backend outbox events.
   - Public pages, metadata, sitemaps, structured data, and URLs must expose **only aggregated rank data**, official gazette links, and confirmation disclaimers — **zero candidate names or user PII**.
   - Admin review and account pages must be marked `noindex` / non-crawlable and rely on server-side authorization.
4. **UI copy language:** Keep end-user UI copy, labels, and disclaimers in **Brazilian Portuguese (`pt-BR`)** unless the maintainer records a different decision; keep all code, TypeScript types, comments, and tests in **English**.
5. **Design & verification:** Implement all UI states (loading, empty, error, long text), ensure responsive mobile-first layouts and keyboard/screen-reader accessibility, and verify visually + via automated tests locally before pushing.
