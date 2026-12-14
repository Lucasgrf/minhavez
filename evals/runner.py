"""Offline deterministic smoke runner for MinhaVez evals skeleton.

Validates synthetic fixtures against ActExtraction without LLM calls,
network traffic, credentials, or fabricated M1 baseline scores.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from pydantic import ValidationError

from evals.schema import SmokeEvalCase, SmokeEvalReport

DEFAULT_SMOKE_FILE = Path(__file__).resolve().parent / "golden_set" / "smoke_examples.json"


def run_smoke_eval(dataset_path: Path = DEFAULT_SMOKE_FILE) -> SmokeEvalReport:
    """Load synthetic smoke fixtures and validate schema & domain invariants."""
    raw_items = json.loads(dataset_path.read_text(encoding="utf-8"))
    if not isinstance(raw_items, list) or not raw_items:
        raise ValueError(f"Smoke dataset {dataset_path} must be a non-empty JSON list.")

    passed = 0
    failed_ids: list[str] = []

    for idx, item in enumerate(raw_items):
        case_id = (
            str(item.get("case_id", f"index-{idx}")) if isinstance(item, dict) else f"index-{idx}"
        )
        try:
            SmokeEvalCase.model_validate(item)
            passed += 1
        except ValidationError:
            failed_ids.append(case_id)

    return SmokeEvalReport(
        total_cases=len(raw_items),
        passed_cases=passed,
        failed_case_ids=failed_ids,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="MinhaVez offline eval smoke runner.")
    parser.add_argument(
        "--smoke",
        action="store_true",
        help="Run deterministic synthetic smoke checks (no LLM calls).",
    )
    parser.add_argument(
        "--dataset",
        type=Path,
        default=DEFAULT_SMOKE_FILE,
        help="Path to smoke dataset JSON file.",
    )
    args = parser.parse_args(argv)

    if not args.smoke:
        parser.error("Only --smoke mode is available before M1 Golden Set creation.")

    report = run_smoke_eval(args.dataset)
    print(report.model_dump_json(indent=2))
    return 0 if not report.failed_case_ids else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
