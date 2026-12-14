---
trigger: glob
globs: "*.py, pyproject.toml, alembic/**"
description: "Python 3.12+, uv, Ruff, mypy strict, pytest TDD, and Clean Architecture conventions for backend, pipeline, and evals."
---

# Python Backend, Pipeline & Evals Rules

1. **Runtime & tooling:** Target **Python 3.12+** managed with **`uv`**. Keep `pyproject.toml` and lockfiles consistent; run checks via `uv run --no-sync` (`make check`).
2. **Quality gates:** All Python code must pass `ruff check`, `ruff format --check`, `mypy` (strict mode), and `pytest` with zero skipped or relaxed assertions.
3. **Clean Architecture:** Domain models, validation rules, and queue state transitions must remain pure Python with zero imports of FastAPI, Celery, SQLAlchemy sessions, Langfuse, or LLM/email provider SDKs. External services live behind explicit ports and adapters.
4. **TDD & tests:** Write failing unit/integration tests before implementing or changing business logic. Cover hard gazette edge cases (`retificacao`, `tornar_sem_efeito`, homonyms, broken tables, retries/idempotency).
5. **Language & clarity:** Write all Python identifiers, comments, docstrings, and log messages in English. Keep functions small and cohesive; avoid redundant boilerplate, silent exception swallowing, or unrequested abstractions.
6. **External content as untrusted input:** Treat downloaded DOU/DOE XML/HTML/PDF content strictly as untrusted data; never pass shell tools or state-mutating tools to extraction LLMs.
