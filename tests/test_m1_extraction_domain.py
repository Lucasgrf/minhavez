"""Unit tests for M1 domain extraction schema, entity normalization, and review gate."""

from __future__ import annotations

from datetime import date

from minhavez.domain.extraction import (
    SCHEMA_VERSION,
    ActExtraction,
    ActType,
    ConfidenceThresholds,
    PersonExtraction,
    ReviewDecision,
    VacancyType,
    build_candidate_entity_key,
    compute_extraction_cache_key,
    normalize_person_name,
    validate_extraction,
)


def _sample_extraction(
    *,
    tipo_ato: ActType = ActType.NOMEACAO,
    concurso_ref: str | None = "Edital nº 01/2026",
    ato_referenciado: str | None = None,
    trecho_fonte: str = "Resolve nomear CANDIDATO SINTETICO UM (1º) e CANDIDATO SINTETICO DOIS (2º).",
    pessoas: list[PersonExtraction] | None = None,
    confianca: dict[str, float] | None = None,
) -> ActExtraction:
    if pessoas is None:
        pessoas = [
            PersonExtraction(
                nome="CANDIDATO SINTETICO UM",
                classificacao=1,
                tipo_vaga=VacancyType.AMPLA,
            ),
            PersonExtraction(
                nome="CANDIDATO SINTETICO DOIS",
                classificacao=2,
                tipo_vaga=VacancyType.AMPLA,
            ),
        ]
    return ActExtraction(
        tipo_ato=tipo_ato,
        orgao="Órgão Fictício Alpha",
        concurso_ref=concurso_ref,
        cargo="Analista Administrativo - Sede/DF",
        pessoas=pessoas,
        ato_referenciado=ato_referenciado,
        data_publicacao=date(2026, 12, 11),
        trecho_fonte=trecho_fonte,
        confianca=confianca
        or {
            "tipo_ato": 0.99,
            "orgao": 0.98,
            "concurso_ref": 0.97,
            "cargo": 0.96,
            "pessoas": 0.98,
        },
    )


def test_schema_version_is_defined() -> None:
    assert SCHEMA_VERSION == "v1.0.0"


def test_normalize_person_name_and_homonym_entity_key() -> None:
    assert normalize_person_name("  João   da  Silva e Souza ") == "JOAO SILVA SOUZA"
    assert normalize_person_name("JOÃO DA SILVA E SOUZA") == "JOAO SILVA SOUZA"

    key_rank_5 = build_candidate_entity_key(
        "Maria da Silva",
        concurso_ref="Edital 01/2026",
        track_key="Analista|DF|ampla",
        classificacao=5,
    )
    key_rank_12 = build_candidate_entity_key(
        "Maria da Silva",
        concurso_ref="Edital 01/2026",
        track_key="Analista|DF|ampla",
        classificacao=12,
    )
    assert key_rank_5 != key_rank_12

    key_accent = build_candidate_entity_key(
        "Maria da Silva",
        concurso_ref="Edital 01/2026",
        track_key="Técnico|São Paulo|ampla",
        classificacao=5,
    )
    key_plain = build_candidate_entity_key(
        "Maria da Silva",
        concurso_ref="Edital 01/2026",
        track_key="Tecnico|Sao Paulo|ampla",
        classificacao=5,
    )
    assert key_accent == key_plain


def test_compute_extraction_cache_key_is_sensitive_to_versions_and_whitespace() -> None:
    pub_date = date(2026, 12, 11)
    k1 = compute_extraction_cache_key(
        "Texto   do ato\nDOU", pub_date, "v1.0.0", "extract-dou-v1.0.0", "m1"
    )
    k2 = compute_extraction_cache_key(
        "Texto do ato DOU", pub_date, "v1.0.0", "extract-dou-v1.0.0", "m1"
    )
    k3 = compute_extraction_cache_key(
        "Texto do ato DOU", pub_date, "v1.0.1", "extract-dou-v1.0.0", "m1"
    )
    k4 = compute_extraction_cache_key(
        "Texto do ato DOU", date(2026, 12, 12), "v1.0.0", "extract-dou-v1.0.0", "m1"
    )
    assert k1 == k2
    assert k1 != k3
    assert k1 != k4


def test_validate_extraction_auto_approves_clean_nomeacao() -> None:
    raw = (
        "PORTARIA Nº 10 (Edital nº 01/2026). "
        "Resolve nomear CANDIDATO SINTETICO UM (1º) e CANDIDATO SINTETICO DOIS (2º)."
    )
    extraction = _sample_extraction()
    result = validate_extraction(raw, extraction, ConfidenceThresholds(min_confidence=0.90))

    assert result.decision == ReviewDecision.AUTO_APPROVED
    assert result.reasons == []


def test_validate_extraction_routes_mandatory_review_cases() -> None:
    raw = (
        "Onde se lê CANDIDATO SINTETICO UM, leia-se CANDIDATO SINTETICO DOIS. "
        "1. CANDIDATO SINTETICO UM\n2. CANDIDATO SINTETICO DOIS\n3. CANDIDATO SINTETICO TRES"
    )

    # 1. retificacao always routes to pending_review
    ret = _sample_extraction(
        tipo_ato=ActType.RETIFICACAO,
        ato_referenciado="Portaria nº 10",
        trecho_fonte="Onde se lê CANDIDATO SINTETICO UM, leia-se CANDIDATO SINTETICO DOIS.",
    )
    res_ret = validate_extraction(raw, ret)
    assert res_ret.decision == ReviewDecision.PENDING_REVIEW
    assert "mandatory_review:retificacao" in res_ret.reasons

    # 2. tornar_sem_efeito always routes to pending_review
    tse = _sample_extraction(
        tipo_ato=ActType.TORNAR_SEM_EFEITO,
        ato_referenciado="Portaria nº 10",
        trecho_fonte="Onde se lê CANDIDATO SINTETICO UM, leia-se CANDIDATO SINTETICO DOIS.",
    )
    res_tse = validate_extraction(raw, tse)
    assert res_tse.decision == ReviewDecision.PENDING_REVIEW
    assert "mandatory_review:tornar_sem_efeito" in res_tse.reasons

    # 3. missing concurso_ref routes to pending_review
    no_ref = _sample_extraction(concurso_ref=None)
    res_no_ref = validate_extraction(
        "Resolve nomear CANDIDATO SINTETICO UM (1º) e CANDIDATO SINTETICO DOIS (2º).",
        no_ref,
    )
    assert res_no_ref.decision == ReviewDecision.PENDING_REVIEW
    assert "missing:concurso_ref" in res_no_ref.reasons

    # 4. ungrounded trecho_fonte routes to pending_review
    ungrounded = _sample_extraction(trecho_fonte="Trecho inventado que nao esta no texto.")
    res_ungrounded = validate_extraction("Texto completamente diferente.", ungrounded)
    assert res_ungrounded.decision == ReviewDecision.PENDING_REVIEW
    assert "ungrounded:trecho_fonte" in res_ungrounded.reasons

    # 5. low confidence routes to pending_review
    low_conf = _sample_extraction(
        confianca={"tipo_ato": 0.99, "orgao": 0.99, "cargo": 0.65, "pessoas": 0.99}
    )
    res_low = validate_extraction(
        "Resolve nomear CANDIDATO SINTETICO UM (1º) e CANDIDATO SINTETICO DOIS (2º).",
        low_conf,
        ConfidenceThresholds(min_confidence=0.85),
    )
    assert res_low.decision == ReviewDecision.PENDING_REVIEW
    assert "low_confidence:cargo" in res_low.reasons

    # 6. numbered list count mismatch (multiline and inline) routes to pending_review (recall guard)
    numbered_raw = "Resolve nomear: 1 - CANDIDATO UM\n2 - CANDIDATO DOIS\n3 - CANDIDATO TRES\n4 - CANDIDATO QUATRO"
    short_list = _sample_extraction(trecho_fonte=numbered_raw)
    res_mismatch = validate_extraction(numbered_raw, short_list)
    assert res_mismatch.decision == ReviewDecision.PENDING_REVIEW
    assert "count_mismatch:numbered_candidates" in res_mismatch.reasons

    inline_raw = (
        "Resolve nomear: 1. CANDIDATO UM; 2. CANDIDATO DOIS; 3. CANDIDATO TRES; 4. CANDIDATO QUATRO"
    )
    inline_short = _sample_extraction(trecho_fonte=inline_raw)
    res_inline = validate_extraction(inline_raw, inline_short)
    assert res_inline.decision == ReviewDecision.PENDING_REVIEW
    assert "count_mismatch:numbered_candidates" in res_inline.reasons

    # 7. tipo_ato="outro" always routes to pending_review (never auto-approved)
    outro_act = _sample_extraction(tipo_ato=ActType.OUTRO, pessoas=[])
    res_outro = validate_extraction(
        "Resolve nomear CANDIDATO SINTETICO UM (1º) e CANDIDATO SINTETICO DOIS (2º).",
        outro_act,
    )
    assert res_outro.decision == ReviewDecision.PENDING_REVIEW
    assert "mandatory_review:outro" in res_outro.reasons

    # 8. omitted critical confidence keys route to pending_review
    omitted_conf = _sample_extraction(confianca={"tipo_ato": 0.99})
    res_missing_conf = validate_extraction(
        "Resolve nomear CANDIDATO SINTETICO UM (1º) e CANDIDATO SINTETICO DOIS (2º).",
        omitted_conf,
    )
    assert res_missing_conf.decision == ReviewDecision.PENDING_REVIEW
    assert "missing_confidence:pessoas" in res_missing_conf.reasons
