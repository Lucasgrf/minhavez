"""Daily autonomous gazette pipeline application service with PostgreSQL checkpoints."""

from __future__ import annotations

from datetime import date

from minhavez.application.extraction import TieredExtractionService
from minhavez.application.queue_pipeline import QueueApplicationService
from minhavez.domain.errors import SourceUnavailableError
from minhavez.domain.extraction import ReviewDecision
from minhavez.domain.models import (
    EditionMetadata,
    GazetteSection,
    RawEditionArtifact,
    SegmentedAct,
    TriageDisposition,
)
from minhavez.domain.ports import (
    ApplyActResult,
    DailyPipelineRepositoryPort,
    EditionIngestStageResult,
    EditionParserPort,
    ExtractActStageResult,
    GazetteSourcePort,
    ObjectStoragePort,
    build_edition_object_key,
)
from minhavez.domain.queue import ExtractionStatus, IngestionStatus, QualityDecision
from minhavez.domain.segmentation import segment_articles

_TERMINAL_QUALITY_DECISIONS = {QualityDecision.REVIEWER_APPROVED, QualityDecision.REJECTED}


class DailyPipelineService:
    """Orchestrates M2 idempotent ingestion, structured extraction, and queue application."""

    def __init__(
        self,
        *,
        source: GazetteSourcePort | None,
        storage: ObjectStoragePort,
        parser: EditionParserPort,
        repo: DailyPipelineRepositoryPort,
        extraction_service: TieredExtractionService | None = None,
        queue_service: QueueApplicationService | None = None,
    ) -> None:
        self._source = source
        self._storage = storage
        self._parser = parser
        self._repo = repo
        self._extraction_service = extraction_service
        self._queue_service = queue_service

    def ingest_date(
        self,
        publication_date: date,
        section: GazetteSection = GazetteSection.DO2,
        *,
        correlation_id: str,
    ) -> EditionIngestStageResult:
        """Fetch one official gazette edition, archive it in storage, and checkpoint acts."""
        if self._source is None:
            raise ValueError("GazetteSourcePort is required for remote daily ingestion.")

        run_id = self._repo.start_pipeline_run(
            edition_id=None,
            correlation_id=correlation_id,
            stage="fetch_edition",
            metadata_json={
                "section": section.value,
                "publication_date": publication_date.isoformat(),
            },
        )
        try:
            artifact = self._source.fetch_edition(publication_date, section)
        except SourceUnavailableError as exc:
            self._repo.finish_pipeline_run(
                run_id, status="retryable_failure", error_message=type(exc).__name__
            )
            raise
        except Exception as exc:
            self._repo.finish_pipeline_run(
                run_id, status="terminal_failure", error_message=type(exc).__name__
            )
            raise

        if artifact is None:
            self._repo.finish_pipeline_run(
                run_id, status="completed", metadata_json={"published": False}
            )
            return EditionIngestStageResult(
                source_key=self._source.adapter_key,
                section=section,
                publication_date=publication_date,
                published=False,
            )

        self._repo.finish_pipeline_run(
            run_id, status="completed", metadata_json={"published": True}
        )
        return self.ingest_artifact(artifact, correlation_id=correlation_id)

    def ingest_artifact(
        self,
        artifact: RawEditionArtifact,
        *,
        correlation_id: str,
    ) -> EditionIngestStageResult:
        """Archive one edition artifact, segment its articles, and persist PostgreSQL checkpoints."""
        run_id = self._repo.start_pipeline_run(
            edition_id=None,
            correlation_id=correlation_id,
            stage="ingest_artifact",
            metadata_json={
                "source_key": artifact.source_key,
                "section": artifact.section.value,
                "publication_date": artifact.publication_date.isoformat(),
            },
        )
        edition_id: str | None = None
        try:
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
            self._storage.put_if_absent(object_key, artifact.raw_bytes, metadata)

            articles = self._parser.parse_zip_bytes(
                artifact.raw_bytes,
                artifact.section,
                artifact.publication_date,
            )
            segmented = segment_articles(articles)

            edition_id, newly_created = self._repo.upsert_source_and_edition(
                adapter_key=artifact.source_key,
                source_name=artifact.source_key.upper(),
                section=artifact.section,
                publication_date=artifact.publication_date,
                official_url=artifact.official_url,
                content_hash=artifact.content_hash,
                object_key=object_key,
                article_count=len(articles),
            )
            pending_act_ids = self._repo.persist_segmented_acts(edition_id, segmented)
            self._repo.mark_edition_ingestion_status(edition_id, IngestionStatus.COMPLETED)
        except SourceUnavailableError as exc:
            if edition_id is not None:
                self._repo.mark_edition_ingestion_status(
                    edition_id, IngestionStatus.RETRYABLE_FAILURE
                )
            self._repo.finish_pipeline_run(
                run_id,
                edition_id=edition_id,
                status="retryable_failure",
                error_message=type(exc).__name__,
            )
            raise
        except Exception as exc:
            if edition_id is not None:
                self._repo.mark_edition_ingestion_status(
                    edition_id, IngestionStatus.TERMINAL_FAILURE
                )
            self._repo.finish_pipeline_run(
                run_id,
                edition_id=edition_id,
                status="terminal_failure",
                error_message=type(exc).__name__,
            )
            raise

        relevant_count = sum(1 for a in segmented if a.disposition == TriageDisposition.RELEVANT)
        triage_count = sum(
            1 for a in segmented if a.disposition == TriageDisposition.NEEDS_LLM_TRIAGE
        )
        self._repo.finish_pipeline_run(
            run_id,
            edition_id=edition_id,
            status="completed",
            metadata_json={
                "total_segmented": len(segmented),
                "relevant_count": relevant_count,
                "needs_llm_triage_count": triage_count,
                "pending_extraction_count": len(pending_act_ids),
            },
        )
        return EditionIngestStageResult(
            source_key=artifact.source_key,
            section=artifact.section,
            publication_date=artifact.publication_date,
            published=True,
            edition_id=edition_id,
            newly_persisted_edition=newly_created,
            act_ids_pending_extraction=pending_act_ids,
            total_segmented=len(segmented),
            relevant_count=relevant_count,
            needs_llm_triage_count=triage_count,
        )

    def extract_act(self, act_id: str, *, correlation_id: str) -> ExtractActStageResult:
        """Run tiered LLM extraction and deterministic review validation for one persisted act."""
        if self._extraction_service is None:
            raise ValueError("TieredExtractionService is required for extraction stage.")

        persisted = self._repo.get_act_for_extraction(act_id)
        if persisted is None:
            raise ValueError(f"Persisted act {act_id!r} not found.")

        if (
            persisted.extraction_status == ExtractionStatus.COMPLETED
            or persisted.quality_decision in _TERMINAL_QUALITY_DECISIONS
        ):
            return ExtractActStageResult(
                act_id=persisted.act_id,
                already_completed=True,
                extraction_status=persisted.extraction_status,
                quality_decision=persisted.quality_decision,
            )

        run_id = self._repo.start_pipeline_run(
            edition_id=persisted.edition_id,
            correlation_id=correlation_id,
            stage="extract_act",
            metadata_json={"act_id": persisted.act_id},
        )
        try:
            seg = SegmentedAct(
                stable_key=persisted.stable_key,
                article_id=persisted.act_id,
                section=persisted.section,
                publication_date=persisted.publication_date,
                edition_number="",
                number_page="",
                art_type="",
                art_category="",
                identifica="",
                official_url=persisted.official_url,
                normalized_text=persisted.normalized_text,
                trecho_fonte=persisted.normalized_text,
                disposition=TriageDisposition.RELEVANT,
                act_hint=persisted.act_hint,
                matched_rules=[],
                layout_flags=list(persisted.layout_flags),
            )
            outcome = self._extraction_service.extract_segmented_act(seg)
            if outcome.invocation.extraction is None:
                ext_status = ExtractionStatus.SCHEMA_INVALID
                quality = QualityDecision.PENDING_REVIEW
            elif (
                outcome.validation is not None
                and outcome.validation.decision == ReviewDecision.AUTO_APPROVED
            ):
                ext_status = ExtractionStatus.COMPLETED
                quality = QualityDecision.AUTO_APPROVED
            else:
                ext_status = ExtractionStatus.COMPLETED
                quality = QualityDecision.PENDING_REVIEW

            self._repo.record_extraction_and_update_act(
                act_id=persisted.act_id,
                cache_key=outcome.cache_key,
                invocation=outcome.invocation,
                validation=outcome.validation,
                extraction_status=ext_status,
                quality_decision=quality,
            )
        except SourceUnavailableError as exc:
            self._repo.finish_pipeline_run(
                run_id, status="retryable_failure", error_message=type(exc).__name__
            )
            raise
        except Exception as exc:
            self._repo.finish_pipeline_run(
                run_id, status="terminal_failure", error_message=type(exc).__name__
            )
            raise

        self._repo.finish_pipeline_run(
            run_id,
            status="completed",
            metadata_json={
                "act_id": persisted.act_id,
                "extraction_status": ext_status.value,
                "quality_decision": quality.value,
                "cost_usd": outcome.total_cost_usd,
            },
        )
        return ExtractActStageResult(
            act_id=persisted.act_id,
            already_completed=False,
            extraction_status=ext_status,
            quality_decision=quality,
            cost_usd=outcome.total_cost_usd,
        )

    def apply_approved_act(self, act_id: str, *, correlation_id: str) -> ApplyActResult:
        """Apply one approved act atomically to isolated queue tracks and outbox."""
        if self._queue_service is None:
            raise ValueError("QueueApplicationService is required for queue application stage.")

        persisted = self._repo.get_act_for_extraction(act_id)
        edition_id = persisted.edition_id if persisted is not None else None
        run_id = self._repo.start_pipeline_run(
            edition_id=edition_id,
            correlation_id=correlation_id,
            stage="apply_approved_act",
            metadata_json={"act_id": act_id},
        )
        try:
            result = self._queue_service.apply_approved_act(act_id)
        except Exception as exc:
            self._repo.finish_pipeline_run(
                run_id, status="terminal_failure", error_message=type(exc).__name__
            )
            raise

        self._repo.finish_pipeline_run(
            run_id,
            status="completed",
            metadata_json={
                "act_id": act_id,
                "already_applied": result.already_applied,
                "movements_written": result.movements_written,
                "outbox_events_written": result.outbox_events_written,
            },
        )
        return result

    def get_persisted_counts(self) -> tuple[int, int]:
        """Return total persisted `(editions_count, acts_count)` in checkpoint storage."""
        return self._repo.count_editions_and_acts()
