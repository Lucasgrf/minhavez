"""M0 ingestion application service orchestrating source fetch, archival, and v1 segmentation."""

from __future__ import annotations

from collections import Counter
from datetime import date, timedelta

from minhavez.domain.models import (
    EditionIngestionSummary,
    EditionMetadata,
    GazetteSection,
    RawEditionArtifact,
    SegmentedAct,
    TriageDisposition,
)
from minhavez.domain.ports import (
    EditionParserPort,
    GazetteSourcePort,
    ObjectStoragePort,
    build_edition_object_key,
)
from minhavez.domain.segmentation import segment_articles


class M0IngestionService:
    """Coordinates idempotent raw edition archival and deterministic v1 act segmentation."""

    def __init__(
        self,
        *,
        source: GazetteSourcePort | None,
        storage: ObjectStoragePort,
        parser: EditionParserPort,
    ) -> None:
        self._source = source
        self._storage = storage
        self._parser = parser

    def ingest_date(
        self,
        publication_date: date,
        section: GazetteSection = GazetteSection.DO2,
    ) -> EditionIngestionSummary:
        """Fetch one edition from the configured source, archive it, and segment its articles."""
        if self._source is None:
            raise ValueError("A GazetteSourcePort instance is required for remote ingestion.")

        artifact = self._source.fetch_edition(publication_date, section)
        if artifact is None:
            return EditionIngestionSummary(
                source_key=self._source.adapter_key,
                section=section,
                publication_date=publication_date,
                published=False,
            )
        summary, _ = self.process_artifact(artifact)
        return summary

    def ingest_range(
        self,
        start_date: date,
        end_date: date,
        section: GazetteSection = GazetteSection.DO2,
    ) -> list[EditionIngestionSummary]:
        """Ingest every date from `start_date` through `end_date` inclusive."""
        if end_date < start_date:
            raise ValueError("end_date must be >= start_date.")
        summaries: list[EditionIngestionSummary] = []
        current = start_date
        while current <= end_date:
            summaries.append(self.ingest_date(current, section))
            current += timedelta(days=1)
        return summaries

    def process_artifact(
        self,
        artifact: RawEditionArtifact,
    ) -> tuple[EditionIngestionSummary, list[SegmentedAct]]:
        """Archive a RawEditionArtifact idempotently and run v1 deterministic segmentation."""
        object_key = build_edition_object_key(
            artifact.source_key,
            artifact.section,
            artifact.publication_date,
            artifact.content_hash,
            artifact.filename,
        )
        metadata = EditionMetadata(
            source_key=artifact.source_key,
            section=artifact.section,
            publication_date=artifact.publication_date,
            official_url=artifact.official_url,
            object_key=object_key,
            content_hash=artifact.content_hash,
            size_bytes=len(artifact.raw_bytes),
        )
        newly_written = self._storage.put_if_absent(object_key, artifact.raw_bytes, metadata)
        articles = self._parser.parse_zip_bytes(
            artifact.raw_bytes,
            artifact.section,
            artifact.publication_date,
        )
        segmented = segment_articles(articles)

        flag_counter: Counter[str] = Counter()
        relevant = 0
        needs_llm = 0
        irrelevant = 0
        for act in segmented:
            if act.disposition == TriageDisposition.RELEVANT:
                relevant += 1
            elif act.disposition == TriageDisposition.NEEDS_LLM_TRIAGE:
                needs_llm += 1
            else:
                irrelevant += 1
            flag_counter.update(act.layout_flags)

        summary = EditionIngestionSummary(
            source_key=artifact.source_key,
            section=artifact.section,
            publication_date=artifact.publication_date,
            published=True,
            object_key=object_key,
            content_hash=artifact.content_hash,
            already_archived=not newly_written,
            total_articles=len(segmented),
            relevant_count=relevant,
            needs_llm_triage_count=needs_llm,
            irrelevant_count=irrelevant,
            layout_flag_counts=dict(sorted(flag_counter.items())),
        )
        return summary, segmented
