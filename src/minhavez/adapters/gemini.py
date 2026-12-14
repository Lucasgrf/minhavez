"""Google Gemini API structured-output adapter (Gemini 3.5 Flash-Lite / Gemini 4 Hydrogen)."""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable
from datetime import date
from typing import Any

import httpx
from pydantic import ValidationError

from minhavez.domain.errors import SourceAuthError, SourceFormatError, SourceUnavailableError
from minhavez.domain.extraction import ActExtraction
from minhavez.domain.ports import LlmInvocationResult
from minhavez.prompts.extraction_v1 import build_extraction_user_message

GEMINI_BASE_URL = "https://generativelanguage.googleapis.com"
_MODEL_KEY_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")

# Approximate USD per 1M tokens for operational spend tracking (configurable override supported).
DEFAULT_MODEL_PRICING_PER_1M: dict[str, tuple[float, float]] = {
    "gemini-3.5-flash-lite": (0.10, 0.40),
    "gemini-3.8-flash": (0.30, 2.50),
    "gemini-4-hydrogen": (1.25, 10.00),
    "gemini-4-neon": (2.50, 15.00),
    "gemini-4-carbon": (5.00, 25.00),
}


class GeminiExtractorAdapter:
    """Structured-output LLM extractor backed by Google Gemini REST API (`generateContent`)."""

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str = GEMINI_BASE_URL,
        timeout_seconds: float = 45.0,
        max_retries: int = 2,
        max_output_tokens: int = 8192,
        max_input_chars: int = 120_000,
        max_response_bytes: int = 2_000_000,
        pricing_per_1m: dict[str, tuple[float, float]] | None = None,
        transport: httpx.BaseTransport | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        cleaned_key = api_key.strip()
        if not cleaned_key or cleaned_key.startswith("replace_with_"):
            raise SourceAuthError("Valid Gemini LLM_API_KEY is required.")
        normalized_base = base_url.rstrip("/")
        if transport is None and not normalized_base.startswith("https://"):
            raise SourceAuthError("Gemini base_url must use https:// over network.")
        self._api_key = cleaned_key
        self._base_url = normalized_base
        self._timeout = timeout_seconds
        self._max_retries = max_retries
        self._max_output_tokens = max_output_tokens
        self._max_input_chars = max_input_chars
        self._max_response_bytes = max_response_bytes
        self._pricing = pricing_per_1m or DEFAULT_MODEL_PRICING_PER_1M
        self._transport = transport
        self._sleep = sleep_fn

    def extract_act(
        self,
        *,
        act_text: str,
        publication_date: date,
        model_key: str,
        system_prompt: str,
        prompt_version: str,
        schema_version: str,
    ) -> LlmInvocationResult:
        """Call Gemini generateContent with strict JSON Schema output and zero tools."""
        if not _MODEL_KEY_RE.fullmatch(model_key):
            raise SourceFormatError(f"Invalid Gemini model_key: {model_key!r}")
        if len(act_text) > self._max_input_chars:
            raise SourceFormatError(
                f"act_text length ({len(act_text)} chars) exceeds limit ({self._max_input_chars})."
            )

        path = f"/v1beta/models/{model_key}:generateContent"
        user_text = build_extraction_user_message(
            act_text=act_text,
            publication_date=publication_date,
        )
        request_body: dict[str, Any] = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_text}]}],
            "generationConfig": {
                "temperature": 0.0,
                "maxOutputTokens": self._max_output_tokens,
                "responseMimeType": "application/json",
                "responseJsonSchema": ActExtraction.model_json_schema(),
            },
        }

        started = time.monotonic()
        with httpx.Client(
            base_url=self._base_url,
            timeout=self._timeout,
            follow_redirects=False,
            transport=self._transport,
            headers={
                "x-goog-api-key": self._api_key,
                "Content-Type": "application/json",
                "User-Agent": "MinhaVez-Gemini-Extractor/0.1",
            },
        ) as client:
            resp = self._post_with_retries(client, path, request_body)
        latency_ms = max(int((time.monotonic() - started) * 1000), 1)
        if len(resp.content) > self._max_response_bytes:
            raise SourceFormatError("Gemini response exceeded maximum allowed byte limit.")

        try:
            payload = resp.json()
        except ValueError as exc:
            return LlmInvocationResult(
                model_key=model_key,
                prompt_version=prompt_version,
                schema_version=schema_version,
                error=f"Invalid JSON envelope from Gemini: {exc}",
                latency_ms=latency_ms,
            )

        if not isinstance(payload, dict):
            return LlmInvocationResult(
                model_key=model_key,
                prompt_version=prompt_version,
                schema_version=schema_version,
                error="Invalid Gemini response envelope: expected JSON object.",
                latency_ms=latency_ms,
            )

        usage_raw = payload.get("usageMetadata")
        usage = usage_raw if isinstance(usage_raw, dict) else {}
        in_tok = int(usage.get("promptTokenCount") or 0)
        out_tok = int(usage.get("candidatesTokenCount") or 0)
        cached_tok = int(usage.get("cachedContentTokenCount") or 0)
        cost_usd = self._estimate_cost_usd(model_key, in_tok, out_tok)

        raw_text = self._extract_candidate_text(payload)
        if not raw_text:
            return LlmInvocationResult(
                model_key=model_key,
                prompt_version=prompt_version,
                schema_version=schema_version,
                error="Gemini response contained no candidate JSON text.",
                input_tokens=in_tok,
                output_tokens=out_tok,
                cached_tokens=cached_tok,
                cost_usd=cost_usd,
                latency_ms=latency_ms,
            )

        try:
            extraction = ActExtraction.model_validate_json(raw_text)
        except ValidationError as exc:
            # Summarize validation error locations without raw input_value to preserve zero-PII logs.
            errs = exc.errors(include_input=False)
            locs = ", ".join(".".join(str(part) for part in e["loc"]) or "root" for e in errs[:5])
            return LlmInvocationResult(
                model_key=model_key,
                prompt_version=prompt_version,
                schema_version=schema_version,
                raw_json_text=raw_text,
                error=f"Schema validation failed ({len(errs)} errors at: {locs})",
                input_tokens=in_tok,
                output_tokens=out_tok,
                cached_tokens=cached_tok,
                cost_usd=cost_usd,
                latency_ms=latency_ms,
            )
        except json.JSONDecodeError as exc:
            return LlmInvocationResult(
                model_key=model_key,
                prompt_version=prompt_version,
                schema_version=schema_version,
                raw_json_text=raw_text,
                error=f"Schema JSON parse failed: {exc.msg} (line {exc.lineno}, col {exc.colno})",
                input_tokens=in_tok,
                output_tokens=out_tok,
                cached_tokens=cached_tok,
                cost_usd=cost_usd,
                latency_ms=latency_ms,
            )

        return LlmInvocationResult(
            model_key=model_key,
            prompt_version=prompt_version,
            schema_version=schema_version,
            extraction=extraction,
            raw_json_text=raw_text,
            input_tokens=in_tok,
            output_tokens=out_tok,
            cached_tokens=cached_tok,
            cost_usd=cost_usd,
            latency_ms=latency_ms,
        )

    def _post_with_retries(
        self,
        client: httpx.Client,
        path: str,
        body: dict[str, Any],
    ) -> httpx.Response:
        last_exc_name = "HTTPError"
        for attempt in range(self._max_retries + 1):
            try:
                resp = client.post(path, json=body)
            except httpx.HTTPError as exc:
                # Break exception chain so x-goog-api-key header in httpx.Request never leaks.
                last_exc_name = type(exc).__name__
                if attempt < self._max_retries:
                    self._sleep(float(attempt + 1))
                    continue
                raise SourceUnavailableError(
                    f"Gemini request failed after retries ({last_exc_name})."
                ) from None

            if resp.status_code in {401, 403}:
                raise SourceAuthError(
                    f"Gemini API authentication rejected (HTTP {resp.status_code})."
                )
            if resp.status_code in {429, 500, 502, 503, 504}:
                if attempt < self._max_retries:
                    self._sleep(float(attempt + 1))
                    continue
                raise SourceUnavailableError(
                    f"Gemini API transient failure (HTTP {resp.status_code})."
                )
            if resp.status_code >= 400:
                raise SourceFormatError(f"Gemini API rejected request (HTTP {resp.status_code}).")
            return resp

        raise SourceUnavailableError(f"Gemini request exhausted retries ({last_exc_name}).")

    def _estimate_cost_usd(self, model_key: str, input_tokens: int, output_tokens: int) -> float:
        in_rate, out_rate = self._pricing.get(model_key, (1.25, 10.00))
        cost = (input_tokens * in_rate + output_tokens * out_rate) / 1_000_000.0
        return round(cost, 8)

    @staticmethod
    def _extract_candidate_text(payload: dict[str, Any]) -> str:
        candidates = payload.get("candidates")
        if (
            not isinstance(candidates, list)
            or not candidates
            or not isinstance(candidates[0], dict)
        ):
            return ""
        content = candidates[0].get("content")
        if not isinstance(content, dict):
            return ""
        parts = content.get("parts")
        if not isinstance(parts, list):
            return ""
        texts = [
            str(part.get("text"))
            for part in parts
            if isinstance(part, dict) and part.get("text") and not part.get("thought")
        ]
        return "".join(texts).strip()
