.PHONY: setup validate-harness lint format-check format typecheck test eval-smoke check docker-up docker-down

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

eval-smoke:
	$(UV_RUN) python -m evals.runner --smoke

check: validate-harness lint format-check typecheck test eval-smoke

docker-up:
	docker compose up -d

docker-down:
	docker compose down
