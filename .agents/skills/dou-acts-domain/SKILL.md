---
name: dou-acts-domain
description: >-
  Domain rules for Brazilian Official Gazettes (DOU/INLABS in MVP, DOE and Querido
  Diário in later phases) and civil service personnel acts for the MinhaVez project.
  Use whenever creating or modifying gazette collectors, act segmenters, extraction
  prompts or Pydantic schemas, deterministic validators, entity resolution (homonyms,
  spelling variations, rectifications, annulments), queue calculation/reversal, evaluation
  golden sets, human review workflows, LGPD-compliant public projections, or alerts.
---

# Official Gazette and Personnel Acts Domain (MinhaVez)

This skill defines the non-negotiable business, extraction, reliability, and privacy rules for turning unstructured official gazette publications into an auditable civil-service appointment queue.

---

## 1. Sources and Ingestion Idempotency

- **MVP (M0–M5):** **DOU via INLABS / Imprensa Nacional** (official XML/HTML/PDF feeds).
- **Expansion (M7):** **DOE** (State Official Gazettes) and **Querido Diário** (municipal gazettes) behind the same source-adapter interface (`source_id`, `adapter_key`). Domain modules must never import a source-specific SDK or parser directly.
- **Original preservation:** always store the raw official artifact/payload in durable private object storage and record metadata, `official_url`, `publication_date`, `original_object_key`, and **SHA-256** (`content_hash`) in PostgreSQL.
- **Idempotent keys:**
  - **Edition:** `source_id + publication_date/official_identifier + content_hash`.
  - **Act:** `edition_id + stable_key` (stable segment locator / normalized excerpt hash) — never rely solely on an extracted person's name.
- **Controlled reprocessing:** reprocessing with a new prompt/model creates a new version in `extractions`, never deletes prior inferences, and never updates the published queue without re-running validation and approval. Job retries must never duplicate acts, queue entries, or notifications (use transactional outbox + unique key per user + act + channel + alert type).

---

## 2. Act Taxonomy (`tipo_ato`) and Queue Effects

Every candidate segment must be classified into the closed enum (preserve exact Portuguese enum identifiers in schemas and data):

| `tipo_ato` | Typical official gazette phrasing | Effect on queue (`track`) |
| --- | --- | --- |
| `nomeacao` | Appoints approved candidates ("Resolve nomear...") | Advances appointed/called rank and records evidence on the track |
| `convocacao` | Summons for onboarding, medical exam, document delivery, or equivalent | Updates called rank on the matching track |
| `retificacao` | Amends a prior publication ("Onde se lê... leia-se...") | Links via `ato_referenciado` and replaces only the affected fields |
| `tornar_sem_efeito` | Annuls/revokes a prior appointment or summons | Reverts the linked summons in the queue and evaluates impact on the next rank |
| `desistencia` | Records withdrawal / failure to appear or formal renunciation | Updates rank status and reflects advancement per notice rules |
| `outro` | Retirement, unrelated dismissal, per diem, procurement, etc. | Does not alter any exam queue; filter out during triage when possible |

**Track isolation (`track`):** a queue is strictly `contest + role/specialty + locality + vacancy_type`. Never mix ranks across different specialties, localities, or vacancy types.

---

## 3. Mandatory Extraction Schema (Structured Outputs / Pydantic)

Every LLM extraction must validate against a strict JSON Schema / Pydantic model and record execution provenance (`official_url`, `schema_version`, `prompt_version`, `model_key`, `trace_id`):

| Field | Type | Required | Rules |
| --- | --- | --- | --- |
| `tipo_ato` | enum | Yes | One of: `nomeacao`, `convocacao`, `retificacao`, `tornar_sem_efeito`, `desistencia`, `outro` |
| `orgao` | string | Yes | Normalized publishing agency + raw text |
| `concurso_ref` | string \| null | Yes (explicit `null` if absent) | Notice (`edital`) number/year or unambiguous exam identifier; if absent, flag low confidence |
| `cargo` | object/string | Yes | Role title + `especialidade` and `localidade` when present in the act |
| `pessoas` | list of objects | Yes (`[]` allowed for `outro`) | Each item: `nome`, `classificacao` (positive int when explicit), `tipo_vaga` (`ampla`, `PcD`, `cotas` — include subtype when present) |
| `ato_referenciado` | string \| null | Conditional | Mandatory when `tipo_ato` is `retificacao` or `tornar_sem_efeito` (e.g., Portaria no., date, DOU page) |
| `data_publicacao` | date (ISO 8601) | Yes | Official edition publication date |
| `trecho_fonte` | string | Yes | Verbatim excerpt from the source document supporting the extraction (mandatory for audit and review) |
| `confianca` | map of field -> float | Yes | Per-field confidence score (`0.0` to `1.0`) combined with deterministic validation; thresholds calibrated after M1 baseline |

---

## 4. Hard Cases and Entity Resolution

1. **Homonyms:** match candidates using composite key **`normalized_name + contest + role/track + classificacao`**. Never resolve identity or trigger an alert by name alone.
2. **Abbreviated names and spelling variations:** apply normalization pipeline (strip accents, unify case, collapse whitespace, handle Portuguese particles `de/da/do/dos/das/e`). Use conservative similarity strictly as an auxiliary signal; any ambiguity or collision routes to human review.
3. **Rectification (`retificacao`):** locate the original act via `ato_referenciado`, preserve the prior extraction/movement as `superseded` in the audit trail, and update **only** the explicitly corrected fields. Orphan rectifications route to human review.
4. **Annulment (`tornar_sem_efeito`):** link to the original act via `ato_referenciado`, record a reversal event in the queue within a single database transaction (append-only, never erasing history), recompute current track position, and enqueue notifications in the outbox for impacted subscribers and the next eligible rank per approved notice rules.
5. **Long lists and broken tables:** run deterministic layout pre-processing **before** calling the LLM (reconstruct columns, strip repeated page headers/footers, merge wrapped lines). Split long lists into chunks while preserving the role/notice header context in every chunk.
6. **Security (Prompt Injection):** treat official gazette text strictly as untrusted data delimited in the user prompt; extraction models never receive tools that execute commands or mutate database/queue state.

---

## 5. Reliability, Recall Priority, and Human Review

- **Prioritize person recall:** omitting an approved candidate or getting their rank wrong is worse than flagging an act for human review. Configure prompts, chunking, and deterministic cross-checks (e.g., comparing estimated candidate line counts in `trecho_fonte` against `len(pessoas)`) to catch truncation or omissions.
- **Deterministic gate before any mutation:** the LLM **never** writes directly to the public queue or dispatches alerts. An act can only be auto-approved (`approved`) when:
  1. It passes 100% of Pydantic schema validation and deterministic rules (valid enum, `trecho_fonte` grounded in the original, consistent `classificacao`, resolved `ato_referenciado` on rectifications/annulments, no structural count mismatch); **and**
  2. All critical fields meet or exceed the confidence threshold calibrated after the M1 baseline.
- **Human review queue (`pending_review`):** any rule failure, low confidence, missing `concurso_ref`, or entity ambiguity blocks automation and routes the act with highlighted `trecho_fonte` to human review. Reviewer corrections preserve the original payload and record reviewer ID, timestamp, and reason.

---

## 6. LGPD, Privacy, and Product Responsibility

- **Zero PII on public pages:** indexable public pages (Next.js SSR/ISR) must consume an explicit allowlist DTO exposing **only aggregated queue positions** (e.g., latest called rank per role/vacancy/notice), date, and official link. **Never** expose, render, or index candidate names or user subscription links.
- **Private user links:** user email, tracked queue, and subscribed rank belong strictly to the authenticated account (server-side ownership enforcement against IDOR) and must support full deletion on demand, immediately suppressing future alerts.
- **Transparency and non-guarantee:** every sent alert (email/Telegram) must include a **direct link to the official gazette act** and an explicit notice to confirm in the official source; MinhaVez does not guarantee appointment, onboarding, or legal deadline calculation.
- **UI language:** end-user product UI copy, emails, and user-facing disclaimers stay in **Brazilian Portuguese** unless the project owner records a different decision.

---

## 7. Quick Checklist Before Completing Domain Changes

- [ ] Raw official edition archived with SHA-256 hash and `official_url`?
- [ ] Idempotent reprocessing (unique keys + transactional outbox + versioned `extractions`)?
- [ ] `tipo_ato`, `pessoas[]`, `trecho_fonte`, and `confianca` validated deterministically?
- [ ] Hard cases (`retificacao`, `tornar_sem_efeito`, broken tables, homonyms) covered in tests and `evals/`?
- [ ] Low confidence or rule failure routes to `pending_review` without mutating queue or sending alerts?
- [ ] Zero candidate names or personal data exposed on public pages, URLs, logs, or traces?
