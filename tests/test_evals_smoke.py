"""Unit tests for evals extraction schemas and offline synthetic smoke runner."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
from evals.runner import run_smoke_eval
from evals.schema import ActExtraction, ActType, PersonExtraction, SmokeEvalCase, VacancyType
from pydantic import ValidationError


def test_smoke_eval_runner_passes_synthetic_fixtures() -> None:
    report = run_smoke_eval()
    assert report.mode == "synthetic_smoke"
    assert report.baseline_status == "pending_m1"
    assert report.total_cases == 3
    assert report.passed_cases == 3
    assert report.failed_case_ids == []


def test_smoke_eval_runner_handles_non_dict_entries(tmp_path: Path) -> None:
    bad_dataset = tmp_path / "bad_smoke.json"
    bad_dataset.write_text('["not-an-object", 123]', encoding="utf-8")

    report = run_smoke_eval(bad_dataset)
    assert report.total_cases == 2
    assert report.passed_cases == 0
    assert report.failed_case_ids == ["index-0", "index-1"]


def test_retificacao_requires_ato_referenciado() -> None:
    with pytest.raises(ValidationError, match="ato_referenciado"):
        ActExtraction(
            tipo_ato=ActType.RETIFICACAO,
            orgao="Orgao Ficticio",
            concurso_ref="Edital 01/2026",
            cargo="Analista",
            pessoas=[
                PersonExtraction(
                    nome="CANDIDATO SINTETICO",
                    classificacao=1,
                    tipo_vaga=VacancyType.AMPLA,
                )
            ],
            ato_referenciado=None,
            data_publicacao=date(2026, 11, 10),
            trecho_fonte="Onde se le X, leia-se Y para CANDIDATO SINTETICO.",
            confianca={"tipo_ato": 0.95},
        )


def test_nomeacao_and_convocacao_require_non_empty_pessoas() -> None:
    for act_type in (ActType.NOMEACAO, ActType.CONVOCACAO):
        with pytest.raises(ValidationError, match="pessoas must be non-empty"):
            ActExtraction(
                tipo_ato=act_type,
                orgao="Orgao Ficticio",
                cargo="Analista",
                pessoas=[],
                data_publicacao=date(2026, 11, 10),
                trecho_fonte="Resolve nomear ou convocar candidatos aprovados.",
                confianca={"tipo_ato": 0.95},
            )


def test_whitespace_and_confidence_bounds_are_rejected() -> None:
    with pytest.raises(ValidationError):
        ActExtraction(
            tipo_ato=ActType.OUTRO,
            orgao="Orgao Ficticio",
            cargo="Analista",
            pessoas=[],
            data_publicacao=date(2026, 11, 10),
            trecho_fonte="          ",
            confianca={"tipo_ato": 0.95},
        )

    for bad_score in (-0.1, 1.1, float("nan"), float("inf")):
        with pytest.raises(ValidationError, match=r"between 0\.0 and 1\.0"):
            ActExtraction(
                tipo_ato=ActType.OUTRO,
                orgao="Orgao Ficticio",
                cargo="Analista",
                pessoas=[],
                data_publicacao=date(2026, 11, 10),
                trecho_fonte="Aviso administrativo sintetico de teste.",
                confianca={"tipo_ato": bad_score},
            )


def test_smoke_case_rejects_non_synthetic_or_ungrounded_excerpt() -> None:
    valid_expected = ActExtraction(
        tipo_ato=ActType.NOMEACAO,
        orgao="Orgao Ficticio",
        concurso_ref="Edital 01/2026",
        cargo="Analista",
        pessoas=[
            PersonExtraction(
                nome="CANDIDATO SINTETICO",
                classificacao=1,
                tipo_vaga=VacancyType.AMPLA,
            )
        ],
        data_publicacao=date(2026, 11, 10),
        trecho_fonte="Resolve nomear CANDIDATO SINTETICO, classificacao 1.",
        confianca={"tipo_ato": 0.99},
    )

    with pytest.raises(ValidationError, match="synthetic=true"):
        SmokeEvalCase(
            case_id="bad-001",
            synthetic=False,
            description="Should fail non-synthetic check",
            raw_excerpt="Resolve nomear CANDIDATO SINTETICO, classificacao 1.",
            expected=valid_expected,
        )

    with pytest.raises(ValidationError, match="raw_excerpt"):
        SmokeEvalCase(
            case_id="bad-002",
            synthetic=True,
            description="Should fail ungrounded trecho_fonte check",
            raw_excerpt="Texto completamente diferente sem o trecho.",
            expected=valid_expected,
        )
