"""Offline unit tests for transactional QueueApplicationService using an in-memory UoW."""

from __future__ import annotations

from datetime import date
from types import TracebackType
from typing import Self

import pytest

from minhavez.application.queue_pipeline import QueueApplicationService, parse_track_identity
from minhavez.domain.extraction import ActExtraction, ActType, PersonExtraction, VacancyType
from minhavez.domain.ports import ApplyActResult, PersistedActRecord, PersistedTrackRecord
from minhavez.domain.queue import (
    DomainEffect,
    OutboxEventSpec,
    QualityDecision,
    QueueEntryState,
    QueueMovement,
    SubscriberTarget,
    TrackAggregate,
    TrackIdentity,
    build_track_identity_key,
    normalize_track_slug,
)


class _FakeUnitOfWork:
    def __init__(
        self,
        acts: dict[str, PersistedActRecord],
        subscribers: dict[str, list[SubscriberTarget]] | None = None,
    ) -> None:
        self.acts = acts
        self.tracks: dict[str, PersistedTrackRecord] = {}
        self.movements: dict[str, list[QueueMovement]] = {}
        self.subscribers = subscribers or {}
        self.outbox: dict[str, OutboxEventSpec] = {}
        self.committed = 0
        self.rolled_back = 0
        self._seq = 0

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        if exc_type is not None:
            self.rollback()

    def get_act_for_application(self, act_id: str) -> PersistedActRecord | None:
        return self.acts.get(act_id)

    def acquire_track_lock(self, identity: TrackIdentity) -> PersistedTrackRecord:
        identity_key = build_track_identity_key(identity)
        if identity_key not in self.tracks:
            track_id = f"track-{len(self.tracks) + 1}"
            slug = normalize_track_slug(
                f"{identity.concurso_ref}-{identity.role}-{identity.vacancy_type.value}"
            )
            self.tracks[identity_key] = PersistedTrackRecord(
                track_id=track_id,
                track_slug=slug,
                identity_key=identity_key,
            )
            self.movements[track_id] = []
        return self.tracks[identity_key]

    def list_track_movements(self, track_id: str) -> list[QueueMovement]:
        return list(self.movements.get(track_id, []))

    def append_queue_movement(self, track_id: str, movement: QueueMovement) -> QueueMovement:
        self._seq += 1
        persisted = movement.model_copy(update={"movement_id": f"mov-{self._seq}"})
        self.movements.setdefault(track_id, []).append(persisted)
        return persisted

    def update_track_aggregate(self, track_id: str, aggregate: TrackAggregate) -> None:
        for key, rec in self.tracks.items():
            if rec.track_id == track_id:
                self.tracks[key] = rec.model_copy(
                    update={
                        "last_called_rank": aggregate.last_called_rank,
                        "total_appointed": aggregate.total_appointed,
                        "total_summoned": aggregate.total_summoned,
                    }
                )

    def list_active_subscribers(self, track_id: str) -> list[SubscriberTarget]:
        return [s for s in self.subscribers.get(track_id, []) if s.is_active]

    def enqueue_outbox_events(self, events: list[OutboxEventSpec]) -> int:
        inserted = 0
        for event in events:
            if event.idempotency_key not in self.outbox:
                self.outbox[event.idempotency_key] = event
                inserted += 1
        return inserted

    def mark_act_domain_effect(self, act_id: str, effect: DomainEffect) -> None:
        self.acts[act_id] = self.acts[act_id].model_copy(update={"domain_effect": effect})

    def commit(self) -> None:
        self.committed += 1

    def rollback(self) -> None:
        self.rolled_back += 1


def _nomeacao_extraction(*, people: list[PersonExtraction] | None = None) -> ActExtraction:
    return ActExtraction(
        tipo_ato=ActType.NOMEACAO,
        orgao="Orgao Ficticio Alpha",
        concurso_ref="Edital 01/2026",
        cargo="Analista - DF",
        pessoas=people
        or [
            PersonExtraction(nome="CANDIDATO UM", classificacao=1, tipo_vaga=VacancyType.AMPLA),
            PersonExtraction(nome="CANDIDATO DOIS", classificacao=2, tipo_vaga=VacancyType.AMPLA),
            PersonExtraction(nome="CANDIDATO PCD UM", classificacao=1, tipo_vaga=VacancyType.PCD),
        ],
        data_publicacao=date(2026, 12, 11),
        trecho_fonte="Resolve nomear os candidatos aprovados no Edital 01/2026.",
        confianca={
            "tipo_ato": 0.99,
            "orgao": 0.98,
            "concurso_ref": 0.98,
            "cargo": 0.97,
            "pessoas": 0.98,
        },
    )


def test_apply_approved_act_fails_closed_on_pending_review_or_rejected() -> None:
    for t in (QualityDecision.PENDING_REVIEW, QualityDecision.REJECTED):
        act = PersistedActRecord(
            act_id=f"act-{t.value}",
            edition_id="ed-1",
            publication_date=date(2026, 12, 11),
            official_url="https://www.in.gov.br/web/dou/-/1",
            quality_decision=t,
            domain_effect=DomainEffect.NOT_APPLIED,
            extraction=_nomeacao_extraction(),
        )
        uow = _FakeUnitOfWork({act.act_id: act})

        def _factory(bound_uow: _FakeUnitOfWork = uow) -> _FakeUnitOfWork:
            return bound_uow

        svc = QueueApplicationService(_factory)
        with pytest.raises(ValueError, match="approved"):
            svc.apply_approved_act(act.act_id)
        assert uow.committed == 0
        assert uow.rolled_back == 1
        assert uow.outbox == {}
        assert uow.tracks == {}

    superseded_act = PersistedActRecord(
        act_id="act-superseded",
        edition_id="ed-1",
        publication_date=date(2026, 12, 11),
        official_url="https://www.in.gov.br/web/dou/-/1",
        quality_decision=QualityDecision.AUTO_APPROVED,
        domain_effect=DomainEffect.REVERTED_OR_SUPERSEDED,
        extraction=_nomeacao_extraction(),
    )
    uow_sup = _FakeUnitOfWork({"act-superseded": superseded_act})
    with pytest.raises(ValueError, match="cannot be applied"):
        QueueApplicationService(lambda: uow_sup).apply_approved_act("act-superseded")
    assert uow_sup.committed == 0


def test_apply_approved_act_isolates_tracks_emits_outbox_and_is_idempotent() -> None:
    extraction = _nomeacao_extraction()
    ampla_identity = parse_track_identity(extraction, VacancyType.AMPLA)
    ampla_key = build_track_identity_key(ampla_identity)

    act = PersistedActRecord(
        act_id="act-1",
        edition_id="ed-1",
        publication_date=date(2026, 12, 11),
        official_url="https://www.in.gov.br/web/dou/-/1",
        quality_decision=QualityDecision.AUTO_APPROVED,
        domain_effect=DomainEffect.NOT_APPLIED,
        extraction=extraction,
    )
    uow = _FakeUnitOfWork(
        {"act-1": act},
        subscribers={
            "track-ampla": [
                SubscriberTarget(
                    user_id="user-rank2", track_id="track-ampla", rank=2, approaching_threshold=3
                ),
                SubscriberTarget(
                    user_id="user-rank4", track_id="track-ampla", rank=4, approaching_threshold=3
                ),
            ]
        },
    )
    uow.tracks[ampla_key] = PersistedTrackRecord(
        track_id="track-ampla",
        track_slug="edital-01-2026-analista-ampla",
        identity_key=ampla_key,
    )
    uow.movements["track-ampla"] = []

    svc = QueueApplicationService(lambda: uow)

    res: ApplyActResult = svc.apply_approved_act("act-1")
    assert res.already_applied is False
    assert res.movements_written == 3
    # 2 isolated tracks created/used (ampla vs PcD)
    assert len(uow.tracks) == 2
    assert len(res.track_ids) == 2
    assert uow.acts["act-1"].domain_effect == DomainEffect.APPLIED
    assert "isr:track-ampla:act-1" in uow.outbox
    assert "alert:user-rank2:act-1:email:rank_reached" in uow.outbox
    assert "alert:user-rank4:act-1:email:rank_approaching" in uow.outbox

    # Verify zero plaintext candidate names stored in queue movements
    all_movs = [m for movs in uow.movements.values() for m in movs]
    assert all("CANDIDATO" not in m.candidate_entity_key for m in all_movs)

    # Idempotent replay performs no duplicate writes
    replay = svc.apply_approved_act("act-1")
    assert replay.already_applied is True
    assert replay.movements_written == 0
    assert replay.outbox_events_written == 0


def test_apply_reviewer_approved_tornar_sem_efeito_reverts_rank_without_erasing_history() -> None:
    act1 = PersistedActRecord(
        act_id="act-1",
        edition_id="ed-1",
        publication_date=date(2026, 12, 11),
        official_url="https://www.in.gov.br/web/dou/-/1",
        quality_decision=QualityDecision.AUTO_APPROVED,
        domain_effect=DomainEffect.NOT_APPLIED,
        extraction=_nomeacao_extraction(
            people=[
                PersonExtraction(nome="CANDIDATO UM", classificacao=1, tipo_vaga=VacancyType.AMPLA),
                PersonExtraction(
                    nome="CANDIDATO DOIS", classificacao=2, tipo_vaga=VacancyType.AMPLA
                ),
            ]
        ),
    )
    act2 = PersistedActRecord(
        act_id="act-2",
        edition_id="ed-2",
        publication_date=date(2026, 12, 12),
        official_url="https://www.in.gov.br/web/dou/-/2",
        quality_decision=QualityDecision.REVIEWER_APPROVED,
        domain_effect=DomainEffect.NOT_APPLIED,
        extraction=ActExtraction(
            tipo_ato=ActType.TORNAR_SEM_EFEITO,
            orgao="Orgao Ficticio Alpha",
            concurso_ref="Edital 01/2026",
            cargo="Analista - DF",
            pessoas=[
                PersonExtraction(
                    nome="CANDIDATO DOIS", classificacao=2, tipo_vaga=VacancyType.AMPLA
                )
            ],
            ato_referenciado="Portaria anterior",
            data_publicacao=date(2026, 12, 12),
            trecho_fonte="Torna sem efeito a nomeacao de CANDIDATO DOIS.",
            confianca={"tipo_ato": 0.99},
        ),
    )
    uow = _FakeUnitOfWork({"act-1": act1, "act-2": act2})
    svc = QueueApplicationService(lambda: uow)

    svc.apply_approved_act("act-1")
    res2 = svc.apply_approved_act("act-2")
    assert res2.movements_written == 1
    assert res2.last_called_rank == 1
    movs = uow.movements["track-1"]
    assert len(movs) == 3
    assert movs[-1].state == QueueEntryState.REVERTED
    assert movs[-1].reverses_entry_id == movs[1].movement_id


def test_apply_handles_outro_noop_unranked_reversal_homonym_fail_and_retificacao() -> None:
    # 1. ActType.OUTRO never mutates tracks or emits outbox events even with people present
    outro_act = PersistedActRecord(
        act_id="act-outro",
        edition_id="ed-1",
        publication_date=date(2026, 12, 11),
        official_url="https://www.in.gov.br/web/dou/-/outro",
        quality_decision=QualityDecision.REVIEWER_APPROVED,
        domain_effect=DomainEffect.NOT_APPLIED,
        extraction=ActExtraction(
            tipo_ato=ActType.OUTRO,
            orgao="Orgao Ficticio Alpha",
            concurso_ref="Edital 01/2026",
            cargo="Analista - DF",
            pessoas=[
                PersonExtraction(nome="CANDIDATO UM", classificacao=1, tipo_vaga=VacancyType.AMPLA)
            ],
            data_publicacao=date(2026, 12, 11),
            trecho_fonte="Ato meramente ordinatorio sem impacto na fila.",
            confianca={"tipo_ato": 0.99},
        ),
    )
    uow_outro = _FakeUnitOfWork({"act-outro": outro_act})
    res_outro = QueueApplicationService(lambda: uow_outro).apply_approved_act("act-outro")
    assert res_outro.track_id is None
    assert res_outro.movements_written == 0
    assert res_outro.outbox_events_written == 0
    assert uow_outro.tracks == {}
    assert uow_outro.outbox == {}
    assert uow_outro.acts["act-outro"].domain_effect == DomainEffect.APPLIED

    # 2. Unranked reviewer_approved tornar_sem_efeito resolves unique active candidate
    #    AND fails closed when two homonyms make resolution ambiguous
    act_nom = PersistedActRecord(
        act_id="act-nom",
        edition_id="ed-1",
        publication_date=date(2026, 12, 11),
        official_url="https://www.in.gov.br/web/dou/-/nom",
        quality_decision=QualityDecision.AUTO_APPROVED,
        domain_effect=DomainEffect.NOT_APPLIED,
        extraction=_nomeacao_extraction(
            people=[
                PersonExtraction(
                    nome="CANDIDATO UNICO", classificacao=1, tipo_vaga=VacancyType.AMPLA
                ),
                PersonExtraction(nome="JOSE SILVA", classificacao=4, tipo_vaga=VacancyType.AMPLA),
                PersonExtraction(nome="JOSE SILVA", classificacao=19, tipo_vaga=VacancyType.AMPLA),
            ]
        ),
    )
    act_unranked_ok = PersistedActRecord(
        act_id="act-rev-ok",
        edition_id="ed-2",
        publication_date=date(2026, 12, 12),
        official_url="https://www.in.gov.br/web/dou/-/rev1",
        quality_decision=QualityDecision.REVIEWER_APPROVED,
        domain_effect=DomainEffect.NOT_APPLIED,
        extraction=ActExtraction(
            tipo_ato=ActType.TORNAR_SEM_EFEITO,
            orgao="Orgao Ficticio Alpha",
            concurso_ref="Edital 01/2026",
            cargo="Analista - DF",
            pessoas=[
                PersonExtraction(
                    nome="CANDIDATO UNICO", classificacao=None, tipo_vaga=VacancyType.AMPLA
                )
            ],
            ato_referenciado="Portaria anterior",
            data_publicacao=date(2026, 12, 12),
            trecho_fonte="Torna sem efeito nomeacao de CANDIDATO UNICO.",
            confianca={"tipo_ato": 0.99},
        ),
    )
    act_homonym_ambiguous = PersistedActRecord(
        act_id="act-rev-amb",
        edition_id="ed-3",
        publication_date=date(2026, 12, 13),
        official_url="https://www.in.gov.br/web/dou/-/rev2",
        quality_decision=QualityDecision.REVIEWER_APPROVED,
        domain_effect=DomainEffect.NOT_APPLIED,
        extraction=ActExtraction(
            tipo_ato=ActType.TORNAR_SEM_EFEITO,
            orgao="Orgao Ficticio Alpha",
            concurso_ref="Edital 01/2026",
            cargo="Analista - DF",
            pessoas=[
                PersonExtraction(nome="JOSE SILVA", classificacao=None, tipo_vaga=VacancyType.AMPLA)
            ],
            ato_referenciado="Portaria anterior",
            data_publicacao=date(2026, 12, 13),
            trecho_fonte="Torna sem efeito nomeacao de JOSE SILVA.",
            confianca={"tipo_ato": 0.99},
        ),
    )
    act_rect = PersistedActRecord(
        act_id="act-rect",
        edition_id="ed-4",
        publication_date=date(2026, 12, 14),
        official_url="https://www.in.gov.br/web/dou/-/rect",
        quality_decision=QualityDecision.REVIEWER_APPROVED,
        domain_effect=DomainEffect.NOT_APPLIED,
        extraction=ActExtraction(
            tipo_ato=ActType.RETIFICACAO,
            orgao="Orgao Ficticio Alpha",
            concurso_ref="Edital 01/2026",
            cargo="Analista - DF",
            pessoas=[
                PersonExtraction(
                    nome="CANDIDATO UNICO", classificacao=25, tipo_vaga=VacancyType.AMPLA
                )
            ],
            ato_referenciado="Portaria anterior",
            data_publicacao=date(2026, 12, 14),
            trecho_fonte="Retifica classificacao de CANDIDATO UNICO para 25.",
            confianca={"tipo_ato": 0.99},
        ),
    )
    act_des = PersistedActRecord(
        act_id="act-des",
        edition_id="ed-5",
        publication_date=date(2026, 12, 15),
        official_url="https://www.in.gov.br/web/dou/-/des",
        quality_decision=QualityDecision.AUTO_APPROVED,
        domain_effect=DomainEffect.NOT_APPLIED,
        extraction=ActExtraction(
            tipo_ato=ActType.DESISTENCIA,
            orgao="Orgao Ficticio Alpha",
            concurso_ref="Edital 01/2026",
            cargo="Analista - DF",
            pessoas=[
                PersonExtraction(nome="JOSE SILVA", classificacao=19, tipo_vaga=VacancyType.AMPLA)
            ],
            data_publicacao=date(2026, 12, 15),
            trecho_fonte="Declara desistencia de JOSE SILVA (19).",
            confianca={
                "tipo_ato": 0.99,
                "orgao": 0.99,
                "concurso_ref": 0.99,
                "cargo": 0.99,
                "pessoas": 0.99,
            },
        ),
    )

    uow = _FakeUnitOfWork(
        {
            "act-nom": act_nom,
            "act-rev-ok": act_unranked_ok,
            "act-rev-amb": act_homonym_ambiguous,
            "act-rect": act_rect,
            "act-des": act_des,
        }
    )
    svc = QueueApplicationService(lambda: uow)
    svc.apply_approved_act("act-nom")

    # Unranked tornar_sem_efeito succeeds for unique candidate
    svc.apply_approved_act("act-rev-ok")
    # Ambiguous homonym unranked tornar_sem_efeito fails closed
    with pytest.raises(ValueError, match="Cannot resolve unique prior movement"):
        svc.apply_approved_act("act-rev-amb")
    assert uow.acts["act-rev-amb"].domain_effect == DomainEffect.NOT_APPLIED

    # Retificacao updates rank cleanly (25 > 19) without failing on unique reverted/active history
    res_rect = svc.apply_approved_act("act-rect")
    assert res_rect.last_called_rank == 25

    # Desistencia appends withdrawn movement cleanly
    res_des = svc.apply_approved_act("act-des")
    assert res_des.movements_written == 1
    assert uow.movements["track-1"][-1].state == QueueEntryState.WITHDRAWN
