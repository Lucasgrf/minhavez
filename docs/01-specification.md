# Product Specification — MinhaVez

**Status:** Stage A Reviewed & Approved (`2026-12-14`; ready for M0/M1; numeric eval tolerances pending M1 baseline)  
**Source baseline:** `Projeto2_MinhaVez_IA.docx`, version 1.1 (November 2026)  
**SDD Goal:** Define what the product must do and how to verify correctness before writing implementation code.  
**Language note:** Engineering specs and code are written in English; official Brazilian gazette excerpts/enums (`nomeacao`, `convocacao`, etc.) and end-user product UI copy remain in **Brazilian Portuguese (`pt-BR`)** unless changed by the maintainer.

## 1. Context and Objectives

### 1.1 Vision

MinhaVez monitors Brazilian Official Gazettes, extracts appointment and summons acts, resolves the queue progression per civil-service exam (*concurso*) and role (*cargo*), and helps approved candidates understand their current position and receive alerts when relevant movements happen.

The proposed initial source is Brazil's Federal Official Gazette (**DOU**) via structured data from *Imprensa Nacional* (**INLABS**). The design combines deterministic document pre-processing, LLM structured extraction, explicit validation, human/operator review for uncertain cases, and zero-PII public pages showing aggregated positions.

### 1.2 Problem

Approved candidates — especially those on reserve lists (*cadastro reserva*) — manually scan long, hard-to-search gazette editions. Rectifications, broken tables, annulments (*tornar sem efeito*), and multi-track exams (different roles, specialties, localities, and vacancy types) make it difficult to answer reliably: **up to which rank has this queue already called?**

### 1.3 Users and Needs

| Persona | Need | Expected Outcome |
| --- | --- | --- |
| Reserve-list candidate | Know whether the queue moved and how close their rank is | Latest called rank, private personal rank tracking, and movement history |
| Within-vacancies candidate | Avoid missing onboarding/medical/document deadlines | Timely alert with direct link to the official publication |
| Candidate community group | Track queue progress without relying on manual daily checks | Shareable zero-PII public exam page; community Telegram bot after MVP |

### 1.4 Differentiation and Distribution

*Querido Diário* provides keyword search across municipal gazettes. MinhaVez differentiates by structuring the **actual appointment queue** per exam, role, locality, and vacancy type, including rectifications and annulments. Organic distribution starts via candidate groups, indexable zero-PII public pages, and later a community Telegram bot.

The project also demonstrates production AI engineering capabilities: structured outputs, regression evals, LLM observability, cost control, and uncertainty handling.

## 2. Objectives and Scope

### 2.1 MVP Objectives

1. Fetch daily DOU editions and archive raw originals for auditability and reprocessing.
2. Identify appointment (`nomeacao`), summons (`convocacao`), rectification (`retificacao`), and annulment (`tornar_sem_efeito`) acts.
3. Extract candidates, ranks, and context with verbatim evidence (`trecho_fonte`).
4. Resolve queues independently per exam, role/specialty, locality, and vacancy type.
5. Display aggregated positions on public SEO pages and allow private user email alert subscriptions.
6. Route uncertain or inconsistent extractions to review before publishing or alerting.
7. Measure extraction quality with a Golden Set and surface critical regressions in CI.

### 2.2 Included in MVP

- Initial source: DOU/INLABS (after confirming current access terms).
- Daily collection, raw original archival, segmentation, and act triage.
- Structured extraction of `nomeacao`, `convocacao`, `retificacao`, `tornar_sem_efeito`, and `desistencia`.
- Deterministic validation, deduplication, idempotent reprocessing, and review queue for low confidence.
- Zero-PII public page per exam/role with latest rank and movement history.
- Private accounts, exam/role/rank subscriptions, email alerts, and on-demand account deletion.
- Golden Set, baseline metrics, and CI regression gate on prompt/schema/model/rule changes.

### 2.3 Outside MVP (Covered in M6–M7)

- State Official Gazettes (e.g., Paraíba DOE) and municipal gazettes via Querido Diário API.
- Telegram community bot and potential WhatsApp evaluation.
- Predictive arrival forecasting (estimating when a specific rank will be called).
- Multiple notification channels beyond email.

## 3. Functional Requirements

### RF-01 — Collection and Provenance

- Collect editions from enabled sources on a schedule.
- Store source, edition date, official URL, raw original artifact, SHA-256 hash, and collection status.
- Support idempotent reprocessing of the same edition without duplicating effects or unnecessary LLM cost.
- **Acceptance:** collected editions can be located and reprocessed; hashes and official links stay tied to derived acts.

### RF-02 — Segmentation and Triage

- Split each edition into individual acts and discard clearly non-personnel content.
- Classify act type using deterministic rules first and a small model only when needed.
- **Acceptance:** every segment links to its edition and records an auditable triage status/type.

### RF-03 — Structured Extraction

- Extract all Section 5 schema fields validated against a strict JSON Schema / Pydantic model.
- Record per-field confidence and verbatim `trecho_fonte` evidence.
- Record model key, prompt version, schema version, cost, latency, and `trace_id`.
- **Acceptance:** schema-invalid extractions never advance as approved; provenance and evidence are always stored.

### RF-04 — Validation and Uncertainty Routing

- Validate rank values, role/track metadata, dates, field consistency, references, and confidence thresholds.
- Route any item below threshold or failing deterministic validation to review (`pending_review`).
- Dispatch automated alerts only after validation and approval under the confidence policy.
- **Acceptance:** failing/low-confidence items stay in review; approved items log all check outcomes.

### RF-05 — Queue Resolution

- Maintain isolated queues per `(contest, role/specialty, locality, vacancy_type)`.
- Apply `nomeacao`, `convocacao`, `retificacao`, `desistencia`, and `tornar_sem_efeito` to queue history.
- Link rectifications and annulments to the referenced prior act when identifiable.
- **Acceptance:** every published rank traces back to an official act and changes preserve an append-only audit trail.

### RF-06 — Review Queue

- Display verbatim `trecho_fonte` alongside extracted structured JSON.
- Allow authorized reviewers to confirm or correct extractions in minimal steps.
- Persist reviewer identity, timestamp, before/after diff, and offer corrections as Golden Set candidates (without auto-merging into the Golden Set).
- **Acceptance:** review corrections update state auditably without triggering duplicate notifications.

### RF-07 — Public Consultation (Zero PII)

- Display aggregated queue position per exam/role/track and movement history.
- Include direct links to official gazette acts.
- Render public pages server-side (SSR/ISR) for search indexing.
- **Never** render candidate names or user subscription links on indexable public pages.
- **Acceptance:** public page answers which rank was reached and links to the official source with zero PII exposed.

### RF-08 — Accounts, Subscriptions, and Privacy

- Allow users to register email, exam/track, and target rank for alerts.
- Keep user-to-rank links strictly private.
- Support on-demand account and personal data deletion with clear product purpose disclosure.
- **Acceptance:** individual links never appear on public pages; account deletion removes personal data and stops future alerts immediately.

### RF-09 — Notifications

- Send email alerts when an approved act affects a subscription.
- Include the direct official gazette URL and an explicit instruction (in `pt-BR`) to confirm at the official source.
- Record delivery channel/status and idempotency key to prevent duplicate sends.
- **Acceptance:** job retries never duplicate alerts; every send attempt is auditable.

### RF-10 — Page Revalidation

- Request incremental revalidation of affected public pages after approved queue updates.
- **Acceptance:** approved changes appear on the corresponding track page without rebuilding the entire site.

## 4. Domain Rules and Hard Cases

1. **Homonyms:** match identity by `normalized_name + contest + role/track + classificacao`, never by name alone.
2. **Spelling variations:** normalize accents, case, whitespace, and Portuguese name particles (`de/da/do/dos/das/e`); apply conservative similarity only as an auxiliary signal and route ambiguity to review.
3. **Rectification (`retificacao`):** link to `ato_referenciado`, preserve previous version (`superseded`), and update only corrected fields.
4. **Annulment (`tornar_sem_efeito`):** revert the linked summons effect and recompute the queue; exact notification policy for affected/next candidates pending Stage A sign-off.
5. **Withdrawal (`desistencia`):** record rank status and reflect queue advancement per notice rules.
6. **Broken tables / long lists:** pre-process document layout before calling the LLM; include representative cases in the Golden Set and route low-confidence items to review.
7. **Multi-track exams:** never mix roles, specialties, localities, or vacancy types.
8. **Source of truth:** store `trecho_fonte` and `official_url` on every published act; MinhaVez informs and directs users to confirm in the official gazette without guaranteeing administrative outcomes.

## 5. AI and Data Requirements

### 5.1 Initial Extraction Schema

Keep exact Portuguese field/enum names in the structured schema:

| Field | Type | Rule / Note |
| --- | --- | --- |
| `tipo_ato` | enum | `nomeacao`, `convocacao`, `retificacao`, `tornar_sem_efeito`, `desistencia`, `outro` |
| `orgao` | string | Publishing agency/entity |
| `concurso_ref` | string \| null | Notice (`edital`) number or exam identifier |
| `cargo` | string/object | Role, specialty, and locality when present |
| `pessoas[]` | list of objects | `nome`, `classificacao`, and `tipo_vaga` (`ampla`, `PcD`, `cotas`) |
| `ato_referenciado` | string \| null | Prior act amended/annulled (mandatory for `retificacao` / `tornar_sem_efeito`) |
| `data_publicacao` | date | Official publication date |
| `trecho_fonte` | string | Verbatim evidence excerpt supporting extraction |
| `confianca` | map of field -> float | Combined model/rule confidence; formula and thresholds pending M1 calibration |

Also store `official_url`, `prompt_version`, `schema_version`, `model_key`, validation status, cost, latency, and `trace_id`.

### 5.2 Golden Set and Evals

- Start with ~100 manually annotated real acts in M1 and expand to several hundred.
- Version datasets and annotation guidelines under `evals/` alongside code.
- Oversample hard cases: rectifications, annulments, long lists, broken tables, accents/particles, homonyms, and quota tracks.
- Measure the M1 baseline before fixing numeric targets; publish baseline and progress in `README.md`.

### 5.3 Minimum Metrics

| Metric | Interpretation | Initial Priority |
| --- | --- | --- |
| `tipo_ato` accuracy | Correct act classification | High; errors corrupt downstream logic |
| Person precision & recall | Correct vs. omitted candidates | **Prioritize recall** — missing a person is the worst error |
| Rank (`classificacao`) accuracy | Exact extracted rank integer | Near 100% after deterministic validation |
| Cancellation/rectification linking | Correctly linked `ato_referenciado` | Inspect individually during review |
| Cost per act | Average LLM inference spend | Track against daily/monthly budget |
| Edition latency | Official publication to alert | Qualitative goal: same business day |
| Review rate | Fraction requiring manual review | Track downward trend over time |

### 5.4 Regression Gate

Changes to prompts, schemas, models, or validation rules trigger the Golden Set eval in CI. Regressions on critical metrics beyond agreed tolerances block merging and report before/after diffs. Tolerances and thresholds will be set after the M1 baseline.

## 6. Non-Functional and Operational Requirements

- **Auditability:** raw original, SHA-256 hash, `trecho_fonte`, extraction versions, and review decisions explain every published position.
- **Idempotency:** reprocessing never duplicates acts, queue entries, or notifications.
- **Reliability:** uncertainty blocks automation; publishing and alerts require passing validation.
- **Cost control:** deterministic triage before LLM, hash caching, small model for classification, larger model only when necessary, and optional batching.
- **Observability:** one Langfuse trace per act + daily pipeline metrics (`collected`, `triaged`, `extracted`, `reviewed`, `published`).
- **Operational alerts:** missing business-day edition, rising review rate, budget cap exceeded.
- **SEO:** public pages rendered via SSR/ISR with on-demand revalidation.
- **Security & privacy:** private user links, authenticated/authorized review access, full account deletion.

## 7. Quality, Privacy, and Risks

### 7.1 LGPD and Responsibility

- Public pages display aggregated positions only; zero indexable candidate names.
- User-to-rank links are strictly private and used solely for alerts.
- Provide clear privacy policy and on-demand account deletion.
- Every alert includes the official gazette link and a `pt-BR` notice to confirm at the source.
- MinhaVez does not guarantee appointment, onboarding, deadlines, or legal interpretation.

### 7.2 Product Metrics

- Subscribed users and tracked exams.
- Sent alerts and sampled alert accuracy.
- Publication-to-alert latency.
- Percentage of acts routed to review over time.
- Monthly LLM spend and cost per active user.

### 7.3 Risks and Proposed Mitigations

| Risk | Impact | Proposed Mitigation |
| --- | --- | --- |
| False positive/negative alert | Loss of trust or missed deadline | Conservative thresholds, review gate, official link + disclaimer |
| Source layout/format change | Collection/extraction failure | Archive originals, alert on failure, add failed samples to `evals/` |
| LLM cost growth | Unsustainable operating cost | Pre-LLM regex triage, small/large routing, hash cache, budget caps |
| PII exposure or over-retention | Privacy/reputational harm | Zero public names, private links, deletion flow, strict telemetry redaction |
| UI scope creep | Delayed MVP launch | Keep review console minimal in MVP; prioritize core public pages |

## 8. Stage A Decisions Resolved & Remaining M0/M1 Gates

Resolved on **2026-12-14**:
1. **Initial source (M0):** **DOU / INLABS XML** as primary source (confirm registration/credentials and terms as M0 Task #1), with official **`in.gov.br`** collection fallback behind the same source adapter if blocked.
2. **Missing notice (`concurso_ref`):** Route acts without an identifiable exam/notice reference strictly to `pending_review` (never auto-guess).
3. **Queue & vacancy semantics:** Maintain 100% isolated tracks per `(contest, role/specialty, locality, vacancy_type)` without hardcoding one federal quota-alternation rule; record `desistencia` in history without guessing unannounced summons; in `retificacao` and `tornar_sem_efeito`, notify both directly impacted subscribers and nearby/next eligible ranks on that track with explicit `pt-BR` notice and official gazette URL.
4. **Conservative review gate:** `retificacao`, `tornar_sem_efeito`, missing `concurso_ref`, table/count mismatches, invalid schemas, or any critical field below the M1-calibrated confidence threshold **always** route to `pending_review`. Simple `nomeacao`/`convocacao` acts passing 100% of deterministic checks and thresholds may auto-approve.
5. **Privacy, auth & retention (LGPD):** **Magic Link** authentication (Resend / Supabase Auth) for users + separate **RBAC** (`reviewer`/`admin`) for review console; store minimal user fields (`email + track + rank + preferences`, no civil full name); immediate account/subscription/outbox deletion (backups roll off within 30 days); retain official originals & audit history up to 5 years; retain zero-PII Langfuse/Sentry telemetry for 90 days.
6. **Providers & budget:** **Google Gemini API** (`Flash-Lite`/`Flash` + `Pro`, paid zero-training tier, initial LLM cap **US$ 15–30/month** with circuit breaker); **Resend** for transactional email; **Vercel + 1 VPS (Docker Compose) + Managed PostgreSQL + Cloudflare R2** (~US$ 10–25/month infra target).

Still explicitly pending **M1 baseline measurement** (never fabricated upfront):
- **CI eval regression tolerances & numeric per-field accuracy/recall thresholds** (calibrated once the ~100-act M1 Golden Set is measured).
- **Exact P95/P99 latency and monthly availability SLOs** (refined after M2/M5 soak testing).

## 9. Specification Readiness Gate

**Stage A Sign-Off Complete (2026-12-14).** Ready to start **M0** (INLABS access & 1-week sample validation) followed by **M1** (Golden Set v0 & baseline measurement).
