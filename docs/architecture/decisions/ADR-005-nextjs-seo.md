# ADR-005 — Next.js App Router for Zero-PII Indexable Public Pages

- **Status:** Accepted
- **Date:** 2026-12-14
- **Deciders:** Project maintainer

## Context

Organic discovery relies on public exam/track pages indexed by search engines and shared in candidate groups, alongside private user subscription flows and an internal review console.

## Decision

Use **Next.js App Router** (TypeScript, Tailwind CSS) on **Vercel** for SSR/ISR public pages with on-demand revalidation after approved queue changes. Next.js consumes FastAPI over versioned HTTP contracts (`/api/v1`); end-user UI copy, alerts, and legal notices use **Brazilian Portuguese (`pt-BR`)**. Private account flows use **Magic Link** authentication (Resend / Supabase Auth) and admin review uses separate **RBAC** (`reviewer`/`admin`) enforced server-side in the backend.

## Alternatives

- Client-only SPA without SSR.
- Render all public HTML directly from FastAPI templates.
- Static-only builds without incremental revalidation.

## Consequences

- Strong SEO indexability and fast incremental updates per track.
- Two runtimes and a versioned HTTP contract to maintain.
- Public DTOs must exclude PII by construction; admin/account routes must remain `noindex`.
