"""TDD tests for pure M2 queue state machine, track identity, and zero-PII outbox specs."""

from __future__ import annotations

from datetime import date

from minhavez.domain.extraction import ActType, VacancyType
from minhavez.domain.queue import (
    AlertType,
    OutboxEventType,
    QueueEntryState,
    QueueMovement,
    SubscriberTarget,
    TrackIdentity,
    build_track_identity_key,
    compute_outbox_events_for_act,
    compute_track_aggregate,
    normalize_track_slug,
)


def test_track_identity_key_isolates_roles_localities_and_vacancy_types() -> None:
    assert normalize_track_slug("Técnico Judiciário - Área Administrativa (São Paulo)") == (
        "tecnico-judiciario-area-administrativa-sao-paulo"
    )
    ampla = TrackIdentity(
        organization="Tribunal Regional Federal 1a Regiao",
        concurso_ref="Edital 01/2026",
        role="Analista Judiciario",
        specialty="TI",
        locality="DF",
        vacancy_type=VacancyType.AMPLA,
    )
    pcd = ampla.model_copy(update={"vacancy_type": VacancyType.PCD})
    sp = ampla.model_copy(update={"locality": "SP"})

    k_ampla = build_track_identity_key(ampla)
    k_pcd = build_track_identity_key(pcd)
    k_sp = build_track_identity_key(sp)

    assert len({k_ampla, k_pcd, k_sp}) == 3
    assert k_ampla.endswith("|ampla")
    assert k_pcd.endswith("|PcD")


def test_compute_track_aggregate_handles_appointments_and_reversals_without_erasing_history() -> (
    None
):
    movements = [
        QueueMovement(
            movement_id="m1",
            source_act_id="act-1",
            candidate_entity_key="hash-1",
            rank=1,
            state=QueueEntryState.APPOINTED,
        ),
        QueueMovement(
            movement_id="m2",
            source_act_id="act-1",
            candidate_entity_key="hash-2",
            rank=2,
            state=QueueEntryState.APPOINTED,
        ),
        QueueMovement(
            movement_id="m3",
            source_act_id="act-2",
            candidate_entity_key="hash-3",
            rank=3,
            state=QueueEntryState.SUMMONED,
        ),
    ]
    agg = compute_track_aggregate(movements)
    assert agg.last_called_rank == 3
    assert agg.total_appointed == 2
    assert agg.total_summoned == 1
    assert agg.active_entry_ids == ("m1", "m2", "m3")

    # Reverting m3 (rank 3) drops last_called_rank back to 2 without removing m1/m2
    with_reversal = [
        *movements,
        QueueMovement(
            movement_id="m4",
            source_act_id="act-3",
            candidate_entity_key="hash-3",
            rank=3,
            state=QueueEntryState.REVERTED,
            reverses_entry_id="m3",
        ),
    ]
    reverted_agg = compute_track_aggregate(with_reversal)
    assert reverted_agg.last_called_rank == 2
    assert reverted_agg.total_appointed == 2
    assert reverted_agg.total_summoned == 0
    assert reverted_agg.active_entry_ids == ("m1", "m2")

    # Reverting all appointments/summons leaves last_called_rank as None
    only_reverted = [
        movements[0],
        QueueMovement(
            movement_id="m_rev",
            source_act_id="act-4",
            candidate_entity_key="hash-1",
            rank=1,
            state=QueueEntryState.REVERTED,
            reverses_entry_id="m1",
        ),
    ]
    empty_agg = compute_track_aggregate(only_reverted)
    assert empty_agg.last_called_rank is None
    assert empty_agg.total_appointed == 0

    # Rectification supersedes referenced movement and updates rank cleanly
    rectified_agg = compute_track_aggregate(
        [
            movements[0],
            movements[1],
            QueueMovement(
                movement_id="m_rect",
                source_act_id="act-5",
                candidate_entity_key="hash-2",
                rank=5,
                state=QueueEntryState.RECTIFIED,
                reverses_entry_id="m2",
            ),
        ]
    )
    assert rectified_agg.last_called_rank == 5
    assert rectified_agg.total_appointed == 2
    assert rectified_agg.active_entry_ids == ("m1", "m_rect")

    # Withdrawal preserves prior appointments without advancing rank itself
    withdrawn_agg = compute_track_aggregate(
        [
            movements[0],
            QueueMovement(
                movement_id="m_wd",
                source_act_id="act-6",
                candidate_entity_key="hash-2",
                rank=2,
                state=QueueEntryState.WITHDRAWN,
            ),
        ]
    )
    assert withdrawn_agg.last_called_rank == 1
    assert withdrawn_agg.total_appointed == 1


def test_compute_outbox_events_emits_zero_pii_isr_and_targeted_alerts() -> None:
    subs = [
        SubscriberTarget(user_id="user-1", track_id="track-1", rank=2, approaching_threshold=3),
        SubscriberTarget(user_id="user-2", track_id="track-1", rank=4, approaching_threshold=3),
        SubscriberTarget(user_id="user-3", track_id="track-1", rank=15, approaching_threshold=3),
        SubscriberTarget(
            user_id="user-inactive",
            track_id="track-1",
            rank=2,
            approaching_threshold=3,
            is_active=False,
        ),
        SubscriberTarget(user_id="user-other-track", track_id="track-2", rank=2),
    ]

    events = compute_outbox_events_for_act(
        track_id="track-1",
        track_slug="analista-df-ampla",
        act_id="act-10",
        act_type=ActType.NOMEACAO,
        publication_date=date(2026, 12, 11),
        official_url="https://www.in.gov.br/web/dou/-/portaria-10",
        affected_ranks={2},
        last_called_rank=2,
        subscribers=subs,
    )

    by_key = {e.idempotency_key: e for e in events}
    assert "isr:track-1:act-10" in by_key
    assert by_key["isr:track-1:act-10"].event_type == OutboxEventType.ISR_REVALIDATION

    assert "alert:user-1:act-10:email:rank_reached" in by_key
    assert by_key["alert:user-1:act-10:email:rank_reached"].alert_type == AlertType.RANK_REACHED

    assert "alert:user-2:act-10:email:rank_approaching" in by_key
    assert (
        by_key["alert:user-2:act-10:email:rank_approaching"].alert_type
        == AlertType.RANK_APPROACHING
    )

    # Rank 15 far away, inactive subscriber, and subscriber on track-2 receive nothing
    assert len(events) == 3

    # Verify zero PII in every outbox payload
    for event in events:
        serialized = str(event.payload).lower()
        assert "@" not in serialized
        assert not ({"nome", "email", "candidate_name", "cpf"} & set(event.payload.keys()))
        assert "official_url" in event.payload

    # Reversal notifies affected & nearby next candidates so they know the queue shifted
    rev_events = compute_outbox_events_for_act(
        track_id="track-1",
        track_slug="analista-df-ampla",
        act_id="act-11",
        act_type=ActType.TORNAR_SEM_EFEITO,
        publication_date=date(2026, 12, 12),
        official_url="https://www.in.gov.br/web/dou/-/portaria-11",
        affected_ranks={2},
        last_called_rank=1,
        subscribers=subs,
    )
    rev_keys = {e.idempotency_key for e in rev_events}
    assert "alert:user-1:act-11:email:reversal" in rev_keys
    assert "alert:user-2:act-11:email:reversal" in rev_keys
    assert "isr:track-1:act-11" in rev_keys
