"""Stratified sampler building an M1 Golden Set annotation batch from archived acts."""

from __future__ import annotations

import math

from minhavez.domain.models import CandidateActHint, SegmentedAct, TriageDisposition

_HARD_FLAGS = {"contains_html_table", "long_candidate_list", "multi_track_headers"}

# Stratified target shares so hard acts are oversampled without starving standard nomeacao/convocacao.
_BUCKET_SHARES: tuple[tuple[int, float], ...] = (
    (0, 0.35),  # retificacao / tornar_sem_efeito
    (1, 0.10),  # desistencia
    (2, 0.20),  # layout-hard acts (HTML tables, long lists, multi-track headers)
    (3, 0.25),  # standard RELEVANT nomeacao / convocacao
    (4, 0.10),  # NEEDS_LLM_TRIAGE borderline acts
)


def _priority_bucket(act: SegmentedAct) -> int:
    """Assign each act to a stratification bucket."""
    if act.act_hint in {CandidateActHint.RETIFICACAO, CandidateActHint.TORNAR_SEM_EFEITO}:
        return 0
    if act.act_hint == CandidateActHint.DESISTENCIA:
        return 1
    if _HARD_FLAGS & set(act.layout_flags):
        return 2
    if act.disposition == TriageDisposition.RELEVANT:
        return 3
    if act.disposition == TriageDisposition.NEEDS_LLM_TRIAGE:
        return 4
    return 5


def sample_stratified_candidates(
    acts: list[SegmentedAct],
    *,
    target_count: int = 100,
) -> list[SegmentedAct]:
    """Deterministically sample up to `target_count` acts, oversampling hard cases."""
    if target_count < 1:
        raise ValueError("target_count must be >= 1.")

    candidates = [a for a in acts if a.disposition != TriageDisposition.IRRELEVANT]
    deduped: dict[str, SegmentedAct] = {}
    for act in candidates:
        deduped.setdefault(act.stable_key, act)

    buckets: dict[int, list[SegmentedAct]] = {i: [] for i in range(6)}
    for act in deduped.values():
        buckets[_priority_bucket(act)].append(act)
    for bucket_acts in buckets.values():
        bucket_acts.sort(key=lambda a: (a.publication_date.isoformat(), a.stable_key))

    selected: list[SegmentedAct] = []
    seen_keys: set[str] = set()
    for bucket_id, share in _BUCKET_SHARES:
        quota = min(max(1, math.ceil(target_count * share)), target_count - len(selected))
        for act in buckets[bucket_id][:quota]:
            if act.stable_key not in seen_keys:
                selected.append(act)
                seen_keys.add(act.stable_key)

    # Backfill remaining capacity prioritizing standard RELEVANT and hard-layout acts first.
    for bucket_id in (3, 2, 4, 0, 1, 5):
        if len(selected) >= target_count:
            break
        for act in buckets[bucket_id]:
            if len(selected) >= target_count:
                break
            if act.stable_key not in seen_keys:
                selected.append(act)
                seen_keys.add(act.stable_key)

    return selected
