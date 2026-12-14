# M0 Source Validation Report — DOU / INLABS

**Date:** 2026-12-14  
**Scope:** Live endpoint reconnaissance, INLABS XML collector, SHA-256 archival adapter, v1 deterministic segmenter, and operator runbook for the 1-week real sample.

---

## 1. Live Portal Findings (Verified `2026-12-14`)

| Portal / Endpoint | Observed HTTP Behavior | Engineering Decision |
| --- | --- | --- |
| `https://inlabs.in.gov.br/` | `302` -> `acessar.php` (Nginx + CloudFront) | Primary automated source for M0–M5 (`InlabsDouCollector`). |
| `https://inlabs.in.gov.br/acessar.php` | Registration form (`registrar.php`) and login form (`POST logar.php` with `email` and `password`) | Free registration required; credentials stored strictly in local `.env` (`DOU_INLABS_USERNAME` / `DOU_INLABS_PASSWORD`), never in Git. |
| `https://inlabs.in.gov.br/index.php?p=YYYY-MM-DD&dl=YYYY-MM-DD-DO2.zip` | Authenticated daily ZIP bundle containing per-act XML files (`<article>`, `<Identifica>`, `<Texto>`) | Parsed safely via `InlabsXmlParser` using `defusedxml`. |
| `https://www.in.gov.br/leiturajornal?secao=dou2` | `302` -> `https://www.gov.br/imprensanacional/pt-br` with Azion bot-management cookies (`az_botm`, `az_asm`) | Confirms INLABS XML as the sanctioned automated integration path; never attempt to bypass anti-bot controls. |

---

## 2. Implemented M0 Architecture & Security Controls

1. **Pure Domain Layer (`src/minhavez/domain/`):**
   - `ports.py`: Clean Architecture interfaces `GazetteSourcePort` and `ObjectStoragePort` with zero imports of `httpx`, `defusedxml`, or filesystem I/O.
   - `segmentation.py`: Stdlib `HTMLParser`-based table/layout cleaner (`_TableAwareHtmlCleaner`), accent-insensitive Portuguese normalizer, deterministic SHA-256 `stable_key`, and recall-first pre-LLM triage (`relevant`, `irrelevant`, `needs_llm_triage`).
2. **Hardened INLABS & Storage Adapters (`src/minhavez/adapters/`):**
   - `InlabsXmlParser`: Uses `defusedxml.ElementTree` to block XXE/DTD attacks and rejects zip-slip paths (`..`, absolute paths, backslashes) and oversized ZIP members (`15 MB` per member / `150 MB` total uncompressed).
   - `InlabsDouCollector`: Distinguishes official non-publication days (`404` or `"arquivo não encontrado"` -> `None`) from rejected credentials (`SourceAuthError`, never leaking passwords in exceptions) and transient `5xx`/timeouts (`SourceUnavailableError` after bounded retries).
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

## 4. Operator Runbook — Collect 1-Week Real Sample Locally (Final Step Before M1)

1. Register a free account at `https://inlabs.in.gov.br/acessar.php`.
2. Copy `.env.example` to `.env` locally (never commit `.env`) and set `DOU_INLABS_USERNAME` and `DOU_INLABS_PASSWORD`.
3. Export the env vars in your shell and fetch 7 consecutive days of DOU Section 2 (into gitignored `data/raw/`):

```bash
set -a && source .env && set +a
uv run --no-sync python -m minhavez.cli fetch-week --days 7 --section DO2
```

> **Note:** Real downloaded DOU editions stay under `data/raw/` (gitignored) and must **never** be committed to Git. Use the resulting `layout_flag_counts` and sampled segments to guide M1 Golden Set curation.
