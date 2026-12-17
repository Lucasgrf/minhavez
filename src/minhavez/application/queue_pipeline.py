"""Application service applying approved gazette acts transactionally to isolated tracks."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable

from minhavez.domain.extraction import (
    ActExtraction,
    ActType,
    PersonExtraction,
    VacancyType,
    build_candidate_entity_key,
    build_track_candidate_name_key,
)
from minhavez.domain.ports import (
    ApplyActResult,
    PersistedActRecord,
    PipelineUnitOfWorkPort,
)
from minhavez.domain.queue import (
    DomainEffect,
    QualityDecision,
    QueueEntryState,
    QueueMovement,
    TrackIdentity,
    build_track_identity_key,
    compute_outbox_events_for_act,
    compute_track_aggregate,
)

_ACT_TO_MOVEMENT_STATE: dict[ActType, QueueEntryState] = {
    ActType.NOMEACAO: QueueEntryState.APPOINTED,
    ActType.CONVOCACAO: QueueEntryState.SUMMONED,
    ActType.DESISTENCIA: QueueEntryState.WITHDRAWN,
    ActType.TORNAR_SEM_EFEITO: QueueEntryState.REVERTED,
    ActType.RETIFICACAO: QueueEntryState.RECTIFIED,
}


def parse_track_identity(extraction: ActExtraction, vacancy_type: VacancyType) -> TrackIdentity:
    """Derive canonical TrackIdentity from an extracted official gazette act."""
    cargo_raw = extraction.cargo.strip()
    role = cargo_raw
    specialty = ""
    locality = ""
    if " - " in cargo_raw:
        parts = [p.strip() for p in cargo_raw.split(" - ") if p.strip()]
        if len(parts) == 2:
            role, locality = parts
        elif len(parts) >= 3:
            role = parts[0]
            specialty = " ".join(parts[1:-1])
            locality = parts[-1]
    return TrackIdentity(
        organization=extraction.orgao.strip(),
        concurso_ref=(extraction.concurso_ref or "").strip(),
        role=role,
        specialty=specialty,
        locality=locality,
        vacancy_type=vacancy_type,
    )


def _find_prior_movement_id(
    existing_movements: list[QueueMovement],
    *,
    entity_key: str,
    name_hash: str,
    allow_unique_name_fallback: bool,
) -> str | None:
    superseded_ids = {
        m.reverses_entry_id
        for m in existing_movements
        if m.state in {QueueEntryState.REVERTED, QueueEntryState.RECTIFIED} and m.reverses_entry_id
    }
    active_prior = [
        m
        for m in reversed(existing_movements)
        if m.movement_id not in superseded_ids
        and m.state
        in {QueueEntryState.APPOINTED, QueueEntryState.SUMMONED, QueueEntryState.RECTIFIED}
    ]
    for mov in active_prior:
        if mov.candidate_entity_key == entity_key:
            return mov.movement_id

    # Strictly scoped fallback for reviewer-approved rectifications or unranked annulments:
    # only resolve when a SINGLE unambiguous active candidate exists for this name on this track.
    if allow_unique_name_fallback:
        name_matches = [mov for mov in active_prior if mov.candidate_name_hash == name_hash]
        if len(name_matches) == 1:
            return name_matches[0].movement_id

    return None


class QueueApplicationService:
    """Applies approved acts to isolated queue tracks and transactional outbox atomically."""

    def __init__(self, uow_factory: Callable[[], PipelineUnitOfWorkPort]) -> None:
        self._uow_factory = uow_factory

    def apply_approved_act(self, act_id: str) -> ApplyActResult:
        """Apply one approved act inside a single PostgreSQL transaction with track locks."""
        with self._uow_factory() as uow:
            act = uow.get_act_for_application(act_id)
            if act is None:
                raise ValueError(f"Act {act_id!r} not found.")

            if act.domain_effect == DomainEffect.APPLIED:
                return ApplyActResult(act_id=act.act_id, already_applied=True)
            if act.domain_effect != DomainEffect.NOT_APPLIED:
                raise ValueError(
                    f"Act {act_id!r} cannot be applied from state {act.domain_effect.value!r}."
                )

            if act.quality_decision not in {
                QualityDecision.AUTO_APPROVED,
                QualityDecision.REVIEWER_APPROVED,
            }:
                raise ValueError(
                    f"Act {act_id!r} must be approved before applying "
                    f"(got {act.quality_decision.value!r})."
                )

            if act.extraction is None:
                raise ValueError(f"Act {act_id!r} lacks a valid extraction.")

            extraction = act.extraction
            if extraction.tipo_ato == ActType.OUTRO:
                uow.mark_act_domain_effect(act.act_id, DomainEffect.APPLIED)
                uow.commit()
                return ApplyActResult(act_id=act.act_id)

            if not (extraction.concurso_ref and extraction.concurso_ref.strip()):
                raise ValueError(f"Act {act_id!r} lacks a valid concurso_ref for queue mutation.")

            by_vacancy: dict[VacancyType, list[PersonExtraction]] = defaultdict(list)
            for person in extraction.pessoas:
                by_vacancy[person.tipo_vaga].append(person)
            if not by_vacancy:
                if extraction.tipo_ato == ActType.TORNAR_SEM_EFEITO:
                    raise ValueError(
                        f"Act {act_id!r} (tornar_sem_efeito) must specify candidates to revert."
                    )
                by_vacancy[VacancyType.AMPLA] = []

            # Sort tracks by deterministic identity key before locking to prevent deadlocks.
            track_batches = []
            for vt, people in by_vacancy.items():
                identity = parse_track_identity(extraction, vt)
                track_batches.append((build_track_identity_key(identity), identity, people))
            track_batches.sort(key=lambda item: item[0])

            movement_state = _ACT_TO_MOVEMENT_STATE[extraction.tipo_ato]
            total_movements = 0
            total_outbox = 0
            track_ids: list[str] = []
            primary_last_rank: int | None = None

            for identity_key, identity, people in track_batches:
                track_id, mov_written, outbox_written, last_rank = self._apply_track_batch(
                    uow=uow,
                    act=act,
                    extraction=extraction,
                    identity_key=identity_key,
                    identity=identity,
                    people=people,
                    movement_state=movement_state,
                )
                track_ids.append(track_id)
                total_movements += mov_written
                total_outbox += outbox_written
                if len(track_ids) == 1:
                    primary_last_rank = last_rank

            uow.mark_act_domain_effect(act.act_id, DomainEffect.APPLIED)
            uow.commit()
            return ApplyActResult(
                act_id=act.act_id,
                track_id=track_ids[0] if track_ids else None,
                track_ids=track_ids,
                already_applied=False,
                movements_written=total_movements,
                outbox_events_written=total_outbox,
                last_called_rank=primary_last_rank,
            )

    def _apply_track_batch(
        self,
        *,
        uow: PipelineUnitOfWorkPort,
        act: PersistedActRecord,
        extraction: ActExtraction,
        identity_key: str,
        identity: TrackIdentity,
        people: list[PersonExtraction],
        movement_state: QueueEntryState,
    ) -> tuple[str, int, int, int | None]:
        track = uow.acquire_track_lock(identity)
        existing_movements = uow.list_track_movements(track.track_id)
        affected_ranks: set[int] = set()
        movements_written = 0

        for person in people:
            entity_key = build_candidate_entity_key(
                person.nome,
                concurso_ref=extraction.concurso_ref or "",
                track_key=identity_key,
                classificacao=person.classificacao,
            )
            name_hash = build_track_candidate_name_key(
                person.nome,
                concurso_ref=extraction.concurso_ref or "",
                track_key=identity_key,
            )
            reverses_id: str | None = None
            if movement_state in {
                QueueEntryState.REVERTED,
                QueueEntryState.RECTIFIED,
                QueueEntryState.WITHDRAWN,
            }:
                allow_name_fallback = (
                    act.quality_decision == QualityDecision.REVIEWER_APPROVED
                    and (
                        movement_state == QueueEntryState.RECTIFIED or person.classificacao is None
                    )
                )
                reverses_id = _find_prior_movement_id(
                    existing_movements,
                    entity_key=entity_key,
                    name_hash=name_hash,
                    allow_unique_name_fallback=allow_name_fallback,
                )
                if movement_state == QueueEntryState.REVERTED and reverses_id is None:
                    raise ValueError(
                        f"Cannot resolve unique prior movement to revert on act {act.act_id!r}."
                    )

            pending_movement = QueueMovement(
                movement_id="",
                source_act_id=act.act_id,
                candidate_entity_key=entity_key,
                candidate_name_hash=name_hash,
                rank=person.classificacao,
                state=movement_state,
                reverses_entry_id=reverses_id,
            )
            persisted_mov = uow.append_queue_movement(track.track_id, pending_movement)
            existing_movements.append(persisted_mov)
            movements_written += 1
            if person.classificacao is not None:
                affected_ranks.add(person.classificacao)

        aggregate = compute_track_aggregate(existing_movements)
        uow.update_track_aggregate(track.track_id, aggregate)

        subscribers = uow.list_active_subscribers(track.track_id)
        outbox_events = compute_outbox_events_for_act(
            track_id=track.track_id,
            track_slug=track.track_slug,
            act_id=act.act_id,
            act_type=extraction.tipo_ato,
            publication_date=act.publication_date,
            official_url=act.official_url,
            affected_ranks=affected_ranks,
            last_called_rank=aggregate.last_called_rank,
            subscribers=subscribers,
        )
        outbox_written = uow.enqueue_outbox_events(outbox_events)
        return track.track_id, movements_written, outbox_written, aggregate.last_called_rank
