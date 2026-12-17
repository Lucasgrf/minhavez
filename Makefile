.PHONY: setup validate-harness lint format-check format typecheck test test-db eval-smoke check migrate docker-up docker-down

UV ?= uv
UV_RUN ?= $(UV) run --no-sync

setup:
	$(UV) sync --dev

validate-harness:
	$(UV_RUN) python scripts/validate_harness.py

lint:
	$(UV_RUN) ruff check .

format-check:
	$(UV_RUN) ruff format --check .

format:
	$(UV_RUN) ruff format .

typecheck:
	$(UV_RUN) mypy

test:
	$(UV_RUN) pytest

test-db:
	DATABASE_URL="$${DATABASE_URL:-postgresql+psycopg://minhavez:minhavez_local_dev_only@localhost:5432/minhavez}" REDIS_URL="$${REDIS_URL:-redis://localhost:6379/0}" $(UV_RUN) pytest tests/test_m2_postgres_integration.py tests/test_m2_redis_postgres_integration.py tests/test_m3_api_postgres_integration.py -v

migrate:
	DATABASE_URL="$${DATABASE_URL:-postgresql+psycopg://minhavez:minhavez_local_dev_only@localhost:5432/minhavez}" $(UV_RUN) alembic upgrade head

eval-smoke:
	$(UV_RUN) python -m evals.runner --smoke

check: validate-harness lint format-check typecheck test eval-smoke

docker-up:
	docker compose up -d

docker-down:
	docker compose down
