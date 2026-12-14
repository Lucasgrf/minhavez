"""Local filesystem adapter implementing ObjectStoragePort with SHA-256 idempotency."""

from __future__ import annotations

import os
import tempfile
from datetime import date
from pathlib import Path

from minhavez.domain.errors import StorageIntegrityError
from minhavez.domain.models import EditionMetadata, GazetteSection
from minhavez.domain.ports import build_edition_object_key
from minhavez.domain.segmentation import compute_sha256


class LocalObjectStorage:
    """Durable local disk object storage for raw official gazette bundles."""

    def __init__(self, root_dir: Path) -> None:
        self._root = root_dir.resolve()
        self._root.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def build_object_key(
        source_key: str,
        section: GazetteSection,
        publication_date: date,
        content_hash: str,
        filename: str,
    ) -> str:
        """Build a deterministic, collision-safe object key for an edition artifact."""
        return build_edition_object_key(
            source_key, section, publication_date, content_hash, filename
        )

    def _resolve_key(self, object_key: str) -> Path:
        candidate = (self._root / object_key).resolve()
        if self._root not in candidate.parents:
            raise StorageIntegrityError(f"Invalid object_key escaping storage root: {object_key!r}")
        return candidate

    def exists(self, object_key: str) -> bool:
        """Return True if the raw artifact already exists in storage."""
        return self._resolve_key(object_key).is_file()

    def get_bytes(self, object_key: str) -> bytes:
        """Load archived raw bytes for `object_key`."""
        target = self._resolve_key(object_key)
        if not target.is_file():
            raise FileNotFoundError(f"Object not found at {object_key!r}")
        return target.read_bytes()

    @staticmethod
    def _atomic_write_bytes(target: Path, payload: bytes) -> None:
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

    def put_if_absent(
        self,
        object_key: str,
        data: bytes,
        metadata: EditionMetadata,
    ) -> bool:
        """Persist raw bytes and metadata sidecar atomically, verifying SHA-256 integrity."""
        actual_hash = compute_sha256(data)
        if actual_hash != metadata.content_hash:
            raise StorageIntegrityError(
                f"Payload SHA-256 {actual_hash} does not match metadata {metadata.content_hash}."
            )

        target = self._resolve_key(object_key)
        if target.is_file():
            existing_hash = compute_sha256(target.read_bytes())
            if existing_hash != metadata.content_hash:
                raise StorageIntegrityError(
                    f"Archived object {object_key!r} hash mismatch ({existing_hash} != {metadata.content_hash})."
                )
            return False

        target.parent.mkdir(parents=True, exist_ok=True)
        meta_path = target.with_name(target.name + ".meta.json")
        self._atomic_write_bytes(meta_path, metadata.model_dump_json(indent=2).encode("utf-8"))
        self._atomic_write_bytes(target, data)
        return True
