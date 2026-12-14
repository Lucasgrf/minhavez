---
trigger: always_on
description: "Core MinhaVez domain, LGPD zero-PII privacy, extraction recall priority, human-review gate, and accepted-ADR invariants."
---

# Domain & Privacy Invariants (Always On)

1. **Uncertainty blocks automation:** LLM outputs must pass strict Pydantic schema validation, deterministic domain checks, and M1-calibrated confidence thresholds before mutating any queue or triggering alerts. `retificacao`, `tornar_sem_efeito`, acts missing `concurso_ref`, count mismatches, or low-confidence extractions always route to `pending_review`.
2. **Recall over precision for candidates:** Missing an approved candidate in `pessoas[]` is the worst extraction failure. Require verbatim `trecho_fonte` evidence on every extraction.
3. **Track isolation:** Never merge ranks across distinct `(contest, role/specialty, locality, vacancy_type)` tracks.
4. **Entity resolution:** Match homonyms using `normalized_name + contest + role/track + classificacao` — never by name alone. Link `retificacao` and `tornar_sem_efeito` acts via `ato_referenciado` without erasing audit history.
5. **LGPD & Zero PII:**
   - Public pages and SEO metadata must use explicit allowlist DTOs with **aggregated rank data only** — zero candidate names, user emails, or personal rank links.
   - Logs, Langfuse traces, and Sentry events must never contain secrets, API keys, user emails, or plaintext personal identifiers.
   - Account deletion must immediately revoke subscriptions and suppress future notifications (primary records deleted/anonymized immediately; backups expire within 30 days; zero-PII logs/traces retained 90 days; official gazette archive retained up to 5 years).
6. **Official source truth:** Every user alert must carry the direct official gazette URL and instruct users to verify at the official source.
7. **Idempotency & auditability:** Preserve raw official files with SHA-256 hashes; keep extractions versioned; apply queue updates and notification outbox inserts in the same DB transaction.
8. **Calibrated baselines only:** Never invent numeric eval accuracy targets or regression tolerances before the M1 Golden Set baseline exists. Keep Stage A approved decisions (`ADR-001`–`ADR-006`, accepted `2026-12-14`) consistent across specs and code.
