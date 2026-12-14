# MinhaVez Evaluations (`evals/`)

This directory holds the evaluation schema, synthetic harness smoke fixtures, and regression-gate runner for Official Gazette structured extraction.

> **Current Phase Notice:** This is the **pre-M1 harness skeleton**.
> - `evals/golden_set/smoke_examples.json` contains **strictly synthetic smoke-test records** (`synthetic: true`) using fictional agencies and synthetic candidate names to verify schema and deterministic gate logic offline.
> - **Do NOT commit real DOU personal data or PII** to this directory before M1 annotation and privacy rules are finalized.
> - **No baseline or numeric quality targets exist yet.** Real precision, recall, classification accuracy, and regression tolerances will be measured and recorded only after the M1 Golden Set (~100 manually annotated acts) is created.

## Running Offline Smoke Validation

```bash
make eval-smoke
# or
uv run --no-sync python -m evals.runner --smoke
```

This command runs 100% locally with **zero network requests, zero LLM provider calls, and zero secrets**.
