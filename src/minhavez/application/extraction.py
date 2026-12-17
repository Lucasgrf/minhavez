"""Tiered extraction application service: hash cache -> small/large model routing -> review gate."""

from __future__ import annotations

import hashlib
import math

from pydantic import BaseModel

from minhavez.domain.errors import BudgetExceededError, SourceFormatError
from minhavez.domain.extraction import (
    SCHEMA_VERSION,
    ConfidenceThresholds,
    ReviewDecision,
    ValidationResult,
    compute_extraction_cache_key,
    validate_extraction,
)
from minhavez.domain.models import CandidateActHint, SegmentedAct
from minhavez.domain.ports import ExtractionCachePort, LlmExtractorPort, LlmInvocationResult
from minhavez.prompts.extraction_v1 import PROMPT_VERSION, SYSTEM_PROMPT_V1

_HARD_LAYOUT_FLAGS = {"contains_html_table", "long_candidate_list", "multi_track_headers"}
_HARD_ACT_HINTS = {CandidateActHint.RETIFICACAO, CandidateActHint.TORNAR_SEM_EFEITO}


class ExtractionOutcome(BaseModel):
    """Combined LLM invocation, validation gate decision, and spend attribution."""

    invocation: LlmInvocationResult
    validation: ValidationResult | None = None
    cache_key: str | None = None
    total_cost_usd: float = 0.0
    total_latency_ms: int = 0


class TieredExtractionService:
    """Orchestrates hash caching, cost-aware model routing, budget caps, and review validation."""

    def __init__(
        self,
        *,
        extractor: LlmExtractorPort,
        cache: ExtractionCachePort,
        small_model: str = "gemini-3.5-flash-lite",
        large_model: str = "gemini-4-hydrogen",
        daily_budget_usd: float = 1.0,
        initial_spend_usd: float = 0.0,
        max_input_chars: int = 120_000,
        thresholds: ConfidenceThresholds | None = None,
        system_prompt: str = SYSTEM_PROMPT_V1,
        prompt_version: str = PROMPT_VERSION,
    ) -> None:
        if not math.isfinite(daily_budget_usd) or daily_budget_usd < 0.0:
            raise ValueError("daily_budget_usd must be a finite non-negative float.")
        if not math.isfinite(initial_spend_usd) or initial_spend_usd < 0.0:
            raise ValueError("initial_spend_usd must be a finite non-negative float.")
        if max_input_chars < 100:
            raise ValueError("max_input_chars must be >= 100.")
        self._extractor = extractor
        self._cache = cache
        self._small_model = small_model
        self._large_model = large_model
        self._daily_budget_usd = daily_budget_usd
        self._max_input_chars = max_input_chars
        self._thresholds = thresholds or ConfidenceThresholds()
        self._system_prompt = system_prompt
        self._prompt_version = prompt_version
        self._prompt_digest = hashlib.sha256(system_prompt.encode("utf-8")).hexdigest()[:16]
        self.total_spend_usd = initial_spend_usd

    def select_initial_model(self, act: SegmentedAct) -> str:
        """Route hard acts directly to the large model; simple acts start on the small model."""
        if act.act_hint in _HARD_ACT_HINTS or (_HARD_LAYOUT_FLAGS & set(act.layout_flags)):
            return self._large_model
        return self._small_model

    def extract_segmented_act(self, act: SegmentedAct) -> ExtractionOutcome:
        """Extract structured data for `act`, enforcing cache, fallback, budget, and review gate."""
        initial_model = self.select_initial_model(act)
        cache_key = compute_extraction_cache_key(
            act.normalized_text,
            act.publication_date,
            SCHEMA_VERSION,
            self._prompt_version,
            initial_model,
            prompt_digest=self._prompt_digest,
        )
        cached = self._cache.get(cache_key)
        if cached is not None and cached.extraction is not None:
            replay = cached.model_copy(update={"cache_hit": True, "cost_usd": 0.0})
            cached_val = validate_extraction(
                act.normalized_text, cached.extraction, self._thresholds
            )
            return ExtractionOutcome(
                invocation=replay,
                validation=cached_val,
                cache_key=cache_key,
                total_cost_usd=0.0,
                total_latency_ms=0,
            )

        if len(act.normalized_text) > self._max_input_chars:
            raise SourceFormatError(
                f"Segmented act length ({len(act.normalized_text)} chars) exceeds limit "
                f"({self._max_input_chars})."
            )

        if self.total_spend_usd >= self._daily_budget_usd:
            raise BudgetExceededError(
                f"Daily LLM spend ${self.total_spend_usd:.4f} reached cap ${self._daily_budget_usd:.4f}."
            )

        res = self._extractor.extract_act(
            act_text=act.normalized_text,
            publication_date=act.publication_date,
            model_key=initial_model,
            system_prompt=self._system_prompt,
            prompt_version=self._prompt_version,
            schema_version=SCHEMA_VERSION,
        )
        self.total_spend_usd += res.cost_usd
        cumulative_cost = res.cost_usd
        cumulative_latency = res.latency_ms

        val: ValidationResult | None = None
        if res.extraction is not None:
            val = validate_extraction(act.normalized_text, res.extraction, self._thresholds)

        needs_fallback = (
            initial_model == self._small_model
            and self._small_model != self._large_model
            and self.total_spend_usd < self._daily_budget_usd
            and (
                res.extraction is None
                or (
                    val is not None
                    and val.decision == ReviewDecision.PENDING_REVIEW
                    and self._should_fallback_for_low_confidence(val)
                )
            )
        )
        if needs_fallback:
            fb, fb_val = self._run_large_fallback(act)
            cumulative_cost += fb.cost_usd
            cumulative_latency += fb.latency_ms
            if fb.extraction is not None or res.extraction is None:
                res, val = fb, fb_val

        stored_key: str | None = None
        if res.extraction is not None:
            self._cache.put(cache_key, res)
            final_key = compute_extraction_cache_key(
                act.normalized_text,
                act.publication_date,
                SCHEMA_VERSION,
                self._prompt_version,
                res.model_key,
                prompt_digest=self._prompt_digest,
            )
            if final_key != cache_key:
                self._cache.put(final_key, res)
            stored_key = final_key

        return ExtractionOutcome(
            invocation=res,
            validation=val,
            cache_key=stored_key,
            total_cost_usd=round(cumulative_cost, 8),
            total_latency_ms=cumulative_latency,
        )

    def _run_large_fallback(
        self, act: SegmentedAct
    ) -> tuple[LlmInvocationResult, ValidationResult | None]:
        fb = self._extractor.extract_act(
            act_text=act.normalized_text,
            publication_date=act.publication_date,
            model_key=self._large_model,
            system_prompt=self._system_prompt,
            prompt_version=self._prompt_version,
            schema_version=SCHEMA_VERSION,
        )
        self.total_spend_usd += fb.cost_usd
        val = (
            validate_extraction(act.normalized_text, fb.extraction, self._thresholds)
            if fb.extraction is not None
            else None
        )
        return fb, val

    @staticmethod
    def _should_fallback_for_low_confidence(validation: ValidationResult) -> bool:
        return any(
            reason.startswith(("low_confidence:", "count_mismatch:"))
            for reason in validation.reasons
        )
