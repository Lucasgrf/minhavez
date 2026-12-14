# Data, States, and Processing

**Status:** Proposed conceptual model; not a final production database schema.

## 1. Conceptual Model

```mermaid
erDiagram
    SOURCE ||--o{ EDITION : publishes
    EDITION ||--o{ ACT : contains
    ACT ||--o{ EXTRACTION : has_versions
    ACT ||--o{ REVIEW : may_require
    CONTEST ||--o{ TRACK : defines
    TRACK ||--o{ QUEUE_ENTRY : contains
    ACT ||--o{ QUEUE_ENTRY : supports
    USER ||--o{ SUBSCRIPTION : creates
    TRACK ||--o{ SUBSCRIPTION : monitored_by
    USER ||--o{ NOTIFICATION : receives
    ACT ||--o{ NOTIFICATION : triggers
    SOURCE {
        uuid id
        string name
        string adapter_key
    }
    EDITION {
        uuid id
        uuid source_id
        date publication_date
        string official_url
        string content_hash
        string status
        string original_object_key
    }
    ACT {
        uuid id
        uuid edition_id
        string stable_key
        string type
        string status
        text source_excerpt
    }
    EXTRACTION {
        uuid id
        uuid act_id
        string schema_version
        string prompt_version
        string model_key
        jsonb payload
        jsonb field_confidence
        string trace_id
    }
    REVIEW {
        uuid id
        uuid act_id
        string status
        jsonb correction
        uuid reviewer_id
    }
    CONTEST {
        uuid id
        string organization
        string reference
    }
    TRACK {
        uuid id
        uuid contest_id
        string role
        string specialty
        string locality
        string vacancy_type
    }
    QUEUE_ENTRY {
        uuid id
        uuid track_id
        int rank
        string state
        uuid source_act_id
    }
    USER {
        uuid id
        string email
        string status
    }
    SUBSCRIPTION {
        uuid id
        uuid user_id
        uuid track_id
        int rank
        string status
    }
    NOTIFICATION {
        uuid id
        uuid user_id
        uuid act_id
        string channel
        string status
        datetime sent_at
    }
```

### 1.1 Interpretation

- `track` is the isolated queue formed by `contest + role/specialty + locality + vacancy_type`.
- `queue_entry` records an auditable movement/state tied to evidence (`source_act_id`); current queue position is derived from consistent history rather than destructive overwrites.
- `extraction` is versioned: reprocessing with another prompt/model preserves prior inferences.
- Raw official editions live in durable object storage; PostgreSQL stores metadata, SHA-256 hash, and object key (avoid storing large PDFs as DB BLOBs).
- JSONB stores extraction/audit payloads while integrity and query columns remain strongly typed/normalized.
- Account records need email, track, and rank to alert; do not collect user full names unless an approved requirement demands it.

## 2. Act Lifecycle

```mermaid
stateDiagram-v2
    [*] --> collected
    collected --> segmented
    segmented --> triaged
    triaged --> ignored: out of scope
    triaged --> extracted: relevant
    extracted --> validated
    validated --> pending_review: low confidence / rule failed
    validated --> approved: confidence & rules passed
    pending_review --> approved: reviewer confirms/corrects
    pending_review --> rejected: false candidate / invalid act
    approved --> applied: effect applied to queue
    applied --> published: public projection updated
    published --> superseded: rectification / controlled reprocessing
```

Execution states track operational workflow, not legal validity; business act status and queue effects remain explicitly modeled.

## 3. End-to-End Processing Sequence

```mermaid
sequenceDiagram
    participant S as DOU/INLABS Source
    participant C as Collector
    participant DB as PostgreSQL
    participant Q as Celery/Redis
    participant W as Worker
    participant L as LLM Provider
    participant H as Reviewer
    participant N as Outbox/Notifications
    participant U as User

    C->>S: fetch edition
    C->>DB: store metadata, hash, and status
    C->>Q: enqueue processing if new edition
    Q->>W: run resumable stages
    W->>DB: segment and persist acts/evidence
    W->>L: run triage/extraction when needed
    L-->>W: structured JSON output
    W->>DB: save extraction version & validations
    alt low confidence or rule failure
        W->>DB: mark pending_review
        H->>DB: confirm or correct with audit trail
    else auto-approved
        W->>DB: mark approved
    end
    W->>DB: apply queue mutation in transaction
    W->>DB: insert notification & revalidation outbox events
    N->>U: send deduplicated alert with official link
```

## 4. Consistency, Idempotency, and Concurrency

1. **Idempotent keys:** editions key on `source + date/official_id + content_hash`; acts key on `edition_id + stable_key` (normalized excerpt locator/hash), never on extracted person names alone.
2. **Safe retries:** workers check persisted checkpoints before mutating state.
3. **Transactional queue updates:** validate act, insert history, update projection, and enqueue outbox events in one PostgreSQL transaction while locking/serializing concurrent updates to the same `track`.
4. **Outbox for external side effects:** never send emails or call Next.js revalidation inside an open DB transaction. Persist outbox rows in the transaction and dispatch asynchronously with unique idempotency keys (`user + act + channel + alert_type`).
5. **Unknown delivery timeouts:** record `unknown` status and reconcile via provider IDs/idempotency keys rather than blindly resending.
6. **Controlled reprocessing:** a new extraction version never auto-mutates published positions without repeating validation and approval.
7. **Transient Redis:** broker/locks in Redis are expendable; authoritative workflow state lives in PostgreSQL.

## 5. Separated Status Dimensions

Keep operational concerns decoupled instead of overloading a single `status` column:
- **Ingestion status:** `new`, `processing`, `completed`, `retryable_failure`, `terminal_failure`.
- **Extraction status:** `not_started`, `completed`, `schema_invalid`, `provider_failure`.
- **Quality decision:** `auto_approved`, `pending_review`, `reviewer_approved`, `rejected`.
- **Domain effect:** `not_applied`, `applied`, `reverted_or_superseded`.
- **External delivery:** `pending`, `processed`, `failed`, `needs_reconciliation`.

## 6. Query Strategy

- Public endpoints query zero-PII projections filtered by exam and track.
- Incremental ISR revalidation triggers per track key after approved queue updates.
- Review console loads evidence, JSON payload, and context by act ID with admin authorization.
- Indexes follow actual query patterns (exam reference, track columns, rank, hashes, operational statuses) with strict pagination on admin/history views.

## 7. Decisions Needed Before Initial Physical Migrations

Before generating M2 Alembic migrations, finalize exam/notice cardinalities and orphan-act linking heuristics (see [`01-specification.md`](../01-specification.md#8-stage-a-decisions-resolved--remaining-m0m1-gates)).
