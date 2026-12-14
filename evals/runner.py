"""Offline synthetic smoke runner and live M1+ evaluation CLI for MinhaVez."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from pydantic import ValidationError

from evals.metrics import EvalPredictionItem, evaluate_predictions
from evals.schema import GoldenSetCase, SmokeEvalCase, SmokeEvalReport
from minhavez.adapters.extraction_cache import JsonFileExtractionCache
from minhavez.adapters.gemini import GeminiExtractorAdapter
from minhavez.application.extraction import TieredExtractionService
from minhavez.domain.models import GazetteSection, RawGazetteArticle, SegmentedAct
from minhavez.domain.segmentation import classify_and_triage_article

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


def _load_golden_cases(dataset_path: Path) -> list[GoldenSetCase]:
    text = dataset_path.read_text(encoding="utf-8").strip()
    if not text:
        raise ValueError(f"Evaluation dataset {dataset_path} is empty.")
    if text.startswith("["):
        raw_items = json.loads(text)
    else:
        raw_items = [json.loads(line) for line in text.splitlines() if line.strip()]
    return [GoldenSetCase.model_validate(item) for item in raw_items]


def _build_eval_segment(case: GoldenSetCase) -> SegmentedAct:
    # Run the real deterministic classifier on raw_excerpt so ground-truth labels never leak.
    raw = RawGazetteArticle(
        article_id=case.case_id,
        section=GazetteSection.DO2,
        publication_date=case.expected.data_publicacao,
        edition_number="",
        number_page="",
        art_type="",
        art_category="",
        identifica="",
        official_url="",
        texto_html=case.raw_excerpt,
    )
    seg = classify_and_triage_article(raw)
    return seg.model_copy(update={"normalized_text": case.raw_excerpt})


def run_live_eval(
    dataset_path: Path,
    *,
    cache_dir: Path = Path("data/processed/eval_cache"),
) -> str:
    """Run live Gemini 3.5/4 evaluation against an annotated Golden Set JSON/JSONL file."""
    api_key = os.environ.get("LLM_API_KEY", "")
    small_model = os.environ.get("LLM_SMALL_MODEL", "gemini-3.5-flash-lite")
    large_model = os.environ.get("LLM_LARGE_MODEL", "gemini-4-hydrogen")
    daily_budget = float(os.environ.get("LLM_DAILY_BUDGET_USD", "1.00"))

    cases = _load_golden_cases(dataset_path)

    extractor = GeminiExtractorAdapter(api_key=api_key)
    service = TieredExtractionService(
        extractor=extractor,
        cache=JsonFileExtractionCache(cache_dir),
        small_model=small_model,
        large_model=large_model,
        daily_budget_usd=daily_budget,
    )

    predictions: list[EvalPredictionItem] = []
    for case in cases:
        seg = _build_eval_segment(case)
        outcome = service.extract_segmented_act(seg)
        routed = (
            outcome.validation.decision.value == "pending_review"
            if outcome.validation is not None
            else True
        )
        predictions.append(
            EvalPredictionItem(
                case_id=case.case_id,
                predicted=outcome.invocation.extraction,
                routed_to_review=routed,
                cost_usd=outcome.total_cost_usd,
                latency_ms=outcome.total_latency_ms,
            )
        )

    summary = evaluate_predictions(cases, predictions)
    return summary.model_dump_json(indent=2)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="MinhaVez eval runner.")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--smoke",
        action="store_true",
        help="Run offline deterministic synthetic smoke checks (no LLM calls).",
    )
    mode.add_argument(
        "--evaluate",
        action="store_true",
        help="Run live Gemini evaluation against an annotated Golden Set (requires LLM_API_KEY).",
    )
    parser.add_argument(
        "--dataset",
        type=Path,
        default=DEFAULT_SMOKE_FILE,
        help="Path to dataset JSON file.",
    )
    args = parser.parse_args(argv)

    if args.smoke:
        report = run_smoke_eval(args.dataset)
        print(report.model_dump_json(indent=2))
        return 0 if not report.failed_case_ids else 1

    print(run_live_eval(args.dataset))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
