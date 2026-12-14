"""Clean Architecture ports and pure object-key helper for gazette sources and storage."""

from __future__ import annotations

import re
from datetime import date
from typing import Protocol

from minhavez.domain.models import (
    EditionMetadata,
    GazetteSection,
    RawEditionArtifact,
    RawGazetteArticle,
)

_SAFE_KEY_CHARS_RE = re.compile(r"[^A-Za-z0-9._-]+")


def build_edition_object_key(
    source_key: str,
    section: GazetteSection,
    publication_date: date,
    content_hash: str,
    filename: str,
) -> str:
    """Build a deterministic, traversal-safe object key for a raw edition artifact."""
    safe_source = _SAFE_KEY_CHARS_RE.sub("_", source_key).strip(".") or "source"
    leaf_name = filename.replace("\\", "/").rsplit("/", maxsplit=1)[-1]
    safe_file = _SAFE_KEY_CHARS_RE.sub("_", leaf_name).lstrip(".") or "edition.zip"
    return (
        f"{safe_source}/{publication_date.year:04d}/{publication_date.month:02d}/"
        f"{publication_date.day:02d}/{section.value}/{content_hash[:16]}_{safe_file}"
    )


class GazetteSourcePort(Protocol):
    """Port implemented by Official Gazette source collectors (INLABS, future DOE/QD)."""

    @property
    def adapter_key(self) -> str:
        """Stable identifier for the source adapter (e.g. 'dou_inlabs')."""
        ...

    def fetch_edition(
        self,
        publication_date: date,
        section: GazetteSection = GazetteSection.DO2,
    ) -> RawEditionArtifact | None:
        """Fetch raw edition bundle, returning None when no edition was published that day."""
        ...


class EditionParserPort(Protocol):
    """Port implemented by raw edition bundle parsers (e.g. INLABS XML ZIP parser)."""

    def parse_zip_bytes(
        self,
        zip_bytes: bytes,
        section: GazetteSection,
        publication_date: date,
    ) -> list[RawGazetteArticle]:
        """Extract RawGazetteArticle records from a raw edition bundle."""
        ...


class ObjectStoragePort(Protocol):
    """Port implemented by private durable storage for raw gazette originals."""

    def put_if_absent(
        self,
        object_key: str,
        data: bytes,
        metadata: EditionMetadata,
    ) -> bool:
        """Persist raw bytes idempotently. Returns True if newly written, False if already present."""
        ...

    def get_bytes(self, object_key: str) -> bytes:
        """Retrieve raw bytes for an archived artifact."""
        ...

    def exists(self, object_key: str) -> bool:
        """Return True if an artifact already exists at object_key."""
        ...
