# M0 Source Validation Report — DOU / INLABS

**Date:** 2026-12-14  
**Scope:** Live endpoint reconnaissance, INLABS XML collector, SHA-256 archival adapter, v1 deterministic segmenter, and operator runbook for the 1-week real sample.

---

## 1. Live Portal Findings (Verified `2026-12-14`)

| Portal / Endpoint | Observed HTTP Behavior | Engineering Decision |
| --- | --- | --- |
| `https://inlabs.in.gov.br/` | `302` -> `acessar.php` (Nginx + CloudFront) | Primary automated source for M0–M5 (`InlabsDouCollector`). |
| `https://inlabs.in.gov.br/acessar.php` | Registration form (`registrar.php`) and login form (`POST logar.php` with `email` and `password`) | Free registration required; credentials stored strictly in local `.env` (`DOU_INLABS_EMAIL` — or legacy alias `DOU_INLABS_USERNAME` — and `DOU_INLABS_PASSWORD`), never in Git. |
| `https://inlabs.in.gov.br/index.php?p=YYYY-MM-DD` | Returns day file index (`200` with available ZIP/PDF links; `302` -> `index.php?p=` when no editions exist that day) | Checked by `_edition_is_listed` **before** requesting `dl=`, avoiding F5 WAF `"Request Rejected"` responses on days without `DO2.zip` (e.g., Sunday `2026-12-13` with only `DO1E.zip`). |
| `https://inlabs.in.gov.br/index.php?p=YYYY-MM-DD&dl=YYYY-MM-DD-DO2.zip` | Authenticated daily ZIP bundle (`application/octet-stream`, ~668 KB–1.1 MB) containing per-act XML files (`<article>`, `<Identifica>`, `<Texto>`) | Parsed safely via `InlabsXmlParser` using `defusedxml` (`forbid_dtd=True`). |
| `https://www.in.gov.br/leiturajornal?secao=dou2` | `302` -> `https://www.gov.br/imprensanacional/pt-br` with Azion bot-management cookies (`az_botm`, `az_asm`) | Confirms INLABS XML as the sanctioned automated integration path; never attempt to bypass anti-bot controls. |

---

## 2. Implemented M0 Architecture & Security Controls

1. **Pure Domain Layer (`src/minhavez/domain/`):**
   - `ports.py`: Clean Architecture interfaces `GazetteSourcePort` and `ObjectStoragePort` with zero imports of `httpx`, `defusedxml`, or filesystem I/O.
   - `segmentation.py`: Stdlib `HTMLParser`-based table/layout cleaner (`_TableAwareHtmlCleaner`), accent-insensitive Portuguese normalizer, deterministic SHA-256 `stable_key`, and recall-first pre-LLM triage (`relevant`, `irrelevant`, `needs_llm_triage`).
2. **Hardened INLABS & Storage Adapters (`src/minhavez/adapters/`):**
   - `InlabsXmlParser`: Uses `defusedxml.ElementTree` to block XXE/DTD attacks and rejects zip-slip paths (`..`, absolute paths, backslashes) and oversized ZIP members (`15 MB` per member / `150 MB` total uncompressed).
   - `InlabsDouCollector`: Checks the day index (`index.php?p=YYYY-MM-DD`) first, cleanly returning `None` when no edition or target section is listed (avoiding WAF false-triggers), distinguishes rejected credentials (`SourceAuthError`, never leaking passwords) and transient `5xx`/timeouts (`SourceUnavailableError`).
   - `LocalObjectStorage`: Stores raw bundles under gitignored `data/raw/` with `.meta.json` sidecars, enforcing path-containment and SHA-256 idempotency (`put_if_absent`).
3. **Zero-PII Summaries (`src/minhavez/application/ingestion.py` & `cli.py`):**
   - `EditionIngestionSummary` emits only aggregate article counts, `content_hash`, `object_key`, and `layout_flag_counts` — never candidate names or personal data.

---

## 3. Cataloged DOU Seção 2 Layout Edge Cases (v1 Flags)

The v1 segmenter records deterministic `layout_flags` to prioritize hard cases for the M1 Golden Set and route complex layouts appropriately:

- `contains_html_table`: Acts embedding `<table>` blocks (converted row-by-row into `col1 | col2 | col3` lines).
- `long_candidate_list`: Tables with `>= 20` rows or cleaned bodies with `>= 40` lines (require chunking/recall cross-checks in M1/M2).
- `possible_broken_line_wrap`: Hyphenated word breaks across newlines (`[a-zà-ú]-\n[a-zà-ú]`).
- `multi_track_headers`: Multiple `Cargo:` headers inside a single article (must preserve track isolation in M1/M2).

---

## 4. Live 1-Week Validation Results (`2026-12-07` to `2026-12-13`, Section `DO2`)

Executed locally against `https://inlabs.in.gov.br` (`uv run --no-sync python -m minhavez.cli fetch-week --end-date 2026-12-13 --days 7 --section DO2`). All metrics below are **zero-PII aggregates**:

| Date | Published | Total Articles | `relevant` | `needs_llm_triage` | `irrelevant` (0 LLM cost) | Layout Flags (`table` / `long` / `multi_track`) | SHA-256 Prefix |
| --- | --- | ---: | ---: | ---: | ---: | --- | --- |
| `2026-12-07` (Mon) | Yes | 841 | 27 | 118 | 696 | `20` / `30` / `0` | `1ac3dcaf9270fff7` |
| `2026-12-08` (Tue) | Yes | 511 | 12 | 80 | 419 | `18` / `22` / `2` | `cfcec5ef13b5f2c9` |
| `2026-12-09` (Wed) | Yes | 580 | 35 | 117 | 428 | `25` / `21` / `1` | `04e90cf39cfef4cd` |
| `2026-12-10` (Thu) | Yes | 653 | 29 | 132 | 492 | `15` / `26` / `2` | `96a914c3519d4546` |
| `2026-12-11` (Fri) | Yes | 661 | 44 | 125 | 492 | `35` / `26` / `1` | `e7097de440b2289e` |
| `2026-12-12` (Sat) | No (`302 -> ?p=`) | 0 | 0 | 0 | 0 | — | — |
| `2026-12-13` (Sun) | No (`DO2` absent) | 0 | 0 | 0 | 0 | — | — |
| **Weekly Total** | **5 / 7 days** | **3,246** | **147** | **572** | **2,527 (77.8%)** | **`113` / `125` / `6`** | **Idempotent (`already_archived: true` on re-run)** |

**Key M0 takeaway:** Deterministic v1 triage filters **77.8%** (`2,527 / 3,246`) of Section 2 articles before any LLM call while preserving **147** high-signal acts and **572** recall-guarded borderline acts for M1 Golden Set sampling and LLM extraction.

---

## 5. Operator Runbook — Re-Running Local Collection

1. Register a free account at `https://inlabs.in.gov.br/acessar.php`.
2. Copy `.env.example` to `.env` locally (never commit `.env`) and set `DOU_INLABS_EMAIL` (or `DOU_INLABS_USERNAME`) and `DOU_INLABS_PASSWORD`.
3. Export the env vars in your shell and fetch 7 consecutive days of DOU Section 2 (into gitignored `data/raw/`):

```bash
set -a && source .env && set +a
uv run --no-sync python -m minhavez.cli fetch-week --days 7 --section DO2
```

> **Note:** Real downloaded DOU editions stay under `data/raw/` (gitignored) and must **never** be committed to Git. Use the resulting `layout_flag_counts` and sampled segments to guide M1 Golden Set curation.
