"""Unit tests for the MinhaVez Antigravity harness validator."""

from __future__ import annotations

from pathlib import Path

from scripts.validate_harness import validate_repo

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_repository_harness_is_valid() -> None:
    """All harness assets (AGENTS.md, rules, 27 skills, 6 agents, hooks, .env.example) validate cleanly."""
    errors = validate_repo(REPO_ROOT)
    assert errors == [], f"Unexpected harness validation errors: {errors}"
