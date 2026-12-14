"""In-memory and atomic filesystem hash-cache adapters for LLM extractions."""

from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path

from pydantic import ValidationError

from minhavez.domain.ports import LlmInvocationResult

_HEX_KEY_RE = re.compile(r"[a-f0-9]{16,64}")


class InMemoryExtractionCache:
    """Fast in-memory hash cache for unit tests and single-process batch runs."""

    def __init__(self) -> None:
        self._store: dict[str, LlmInvocationResult] = {}

    def get(self, cache_key: str) -> LlmInvocationResult | None:
        return self._store.get(cache_key)

    def put(self, cache_key: str, result: LlmInvocationResult) -> None:
        if result.extraction is not None:
            self._store[cache_key] = result


class JsonFileExtractionCache:
    """Atomic local-disk hash cache persisting valid LLM extraction results."""

    def __init__(self, cache_dir: Path) -> None:
        self._root = cache_dir.resolve()
        self._root.mkdir(parents=True, exist_ok=True)

    def _path_for(self, cache_key: str) -> Path:
        if not _HEX_KEY_RE.fullmatch(cache_key):
            raise ValueError(f"Invalid extraction cache_key: {cache_key!r}")
        return self._root / f"{cache_key}.json"

    def get(self, cache_key: str) -> LlmInvocationResult | None:
        path = self._path_for(cache_key)
        if not path.is_file():
            return None
        try:
            return LlmInvocationResult.model_validate_json(path.read_text(encoding="utf-8"))
        except (ValidationError, ValueError, OSError):
            return None

    def put(self, cache_key: str, result: LlmInvocationResult) -> None:
        if result.extraction is None:
            return
        target = self._path_for(cache_key)
        payload = result.model_dump_json(indent=2).encode("utf-8")
        fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", dir=target.parent)
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_path, target)
        except Exception:
            if tmp_path.exists():
                tmp_path.unlink()
            raise
