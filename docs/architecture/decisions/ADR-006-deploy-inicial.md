# ADR-006 — Initial Deployment Topology

- **Status:** Accepted
- **Date:** 2026-12-14
- **Deciders:** Project maintainer

## Context

The project targets low fixed infrastructure cost (~US$ 10–25/month) and simple operations from MVP through early real-user growth, with managed reliability for persistent relational data and object storage.

## Decision

Deploy **Next.js frontend on Vercel**, **FastAPI + Celery workers + single-instance Celery Beat + Redis in Docker Compose on 1 VPS**, **managed PostgreSQL** (Supabase or Neon), and **Cloudflare R2** (S3-compatible private object storage) for raw gazette originals. Enforce TLS in transit, environment-isolated secrets, off-host automated database backups, and tested restore drills before live user traffic (M5).

## Alternatives

- Self-host Next.js + PostgreSQL + backend all on 1 VPS with manual backups.
- PaaS (Railway/Render/Fly.io) for all backend services.
- Kubernetes or multi-service managed cloud from day one.

## Consequences

- Keeps infra cost low (~US$ 10–25/month) while offloading database backups and Next.js SSR/ISR edge caching.
- API and workers scale as separate processes on the VPS without microservice overhead.
- RPO/RTO targets and staging restore drills remain mandatory exit gates in M5 before M6 public launch.
