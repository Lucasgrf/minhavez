"""Unit tests for M1 per-field eval metrics, regression comparator, and sampler."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from unittest.mock import patch

from evals.metrics import (
    EvalMetricsSummary,
    EvalPredictionItem,
    RegressionTolerances,
    compare_metrics_against_baseline,
    evaluate_predictions,
    format_comparison_markdown,
)
from evals.runner import run_live_eval
from evals.schema import (
    ActExtraction,
    ActType,
    GoldenSetCase,
    PersonExtraction,
    SmokeEvalCase,
    VacancyType,
)

from minhavez.application.sampling import sample_stratified_candidates
from minhavez.cli import _sample_archived_editions
from minhavez.domain.models import CandidateActHint, GazetteSection, SegmentedAct, TriageDisposition
from minhavez.domain.ports import LlmInvocationResult


def _case(
    case_id: str,
    *,
    tipo_ato: ActType = ActType.NOMEACAO,
    pessoas: list[PersonExtraction] | None = None,
    ato_referenciado: str | None = None,
) -> SmokeEvalCase:
    p_list = (
        pessoas
        if pessoas is not None
        else [
            PersonExtraction(nome="CANDIDATO UM", classificacao=1, tipo_vaga=VacancyType.AMPLA),
            PersonExtraction(nome="CANDIDATO DOIS", classificacao=2, tipo_vaga=VacancyType.AMPLA),
        ]
    )
    excerpt = "Trecho oficial sintetico de teste para avaliacao."
    return SmokeEvalCase(
        case_id=case_id,
        synthetic=True,
        description="Synthetic eval metric test case.",
        raw_excerpt=excerpt,
        expected=ActExtraction(
            tipo_ato=tipo_ato,
            orgao="Orgao Ficticio",
            concurso_ref="Edital 01/2026",
            cargo="Analista",
            pessoas=p_list,
            ato_referenciado=ato_referenciado,
            data_publicacao=date(2026, 12, 11),
            trecho_fonte=excerpt,
            confianca={"tipo_ato": 0.99},
        ),
    )


def test_evaluate_predictions_penalizes_omitted_person_in_recall() -> None:
    expected_case = _case("case-01")
    # Prediction omits CANDIDATO DOIS -> recall = 0.5, precision = 1.0
    partial_pred = ActExtraction(
        tipo_ato=ActType.NOMEACAO,
        orgao="Orgao Ficticio",
        concurso_ref="Edital 01/2026",
        cargo="Analista",
        pessoas=[
            PersonExtraction(nome="CANDIDATO UM", classificacao=1, tipo_vaga=VacancyType.AMPLA),
        ],
        data_publicacao=date(2026, 12, 11),
        trecho_fonte=expected_case.raw_excerpt,
        confianca={"tipo_ato": 0.95},
    )
    summary = evaluate_predictions(
        [expected_case],
        [
            EvalPredictionItem(
                case_id="case-01",
                predicted=partial_pred,
                routed_to_review=False,
                cost_usd=0.002,
                latency_ms=100,
            )
        ],
    )
    assert summary.tipo_ato_accuracy == 1.0
    assert summary.person_precision == 1.0
    assert summary.person_recall == 0.5
    assert summary.classificacao_accuracy == 0.5
    assert summary.schema_valid_rate == 1.0


def test_compare_metrics_detects_recall_regression_and_formats_markdown() -> None:
    baseline = EvalMetricsSummary(
        total_cases=100,
        schema_valid_rate=1.0,
        tipo_ato_accuracy=0.98,
        person_precision=0.96,
        person_recall=0.99,
        person_f1=0.975,
        classificacao_accuracy=0.99,
        ato_referenciado_accuracy=0.95,
        pending_review_rate=0.20,
        avg_cost_usd=0.002,
        avg_latency_ms=250.0,
    )
    regressed = baseline.model_copy(update={"person_recall": 0.94, "tipo_ato_accuracy": 0.92})
    tolerances = RegressionTolerances(
        max_person_recall_drop=0.01,
        max_tipo_ato_drop=0.02,
        max_classificacao_drop=0.01,
        max_schema_valid_drop=0.01,
    )
    cmp = compare_metrics_against_baseline(regressed, baseline, tolerances)
    assert cmp.passed is False
    assert any("person_recall" in msg for msg in cmp.regressions)
    assert any("tipo_ato_accuracy" in msg for msg in cmp.regressions)

    md = format_comparison_markdown(cmp)
    assert "person_recall" in md
    assert "REGRESSION" in md


def test_sample_stratified_candidates_oversamples_hard_cases() -> None:
    acts: list[SegmentedAct] = []
    for idx in range(50):
        acts.append(
            SegmentedAct(
                stable_key=f"{idx:032d}",
                article_id=f"simple-{idx}",
                section=GazetteSection.DO2,
                publication_date=date(2026, 12, 11),
                edition_number="238",
                number_page="1",
                art_type="Portaria",
                art_category="Orgao",
                identifica=f"PORTARIA {idx}",
                official_url="",
                normalized_text="Resolve nomear",
                trecho_fonte="Resolve nomear",
                disposition=TriageDisposition.RELEVANT,
                act_hint=CandidateActHint.NOMEACAO,
                matched_rules=[],
                layout_flags=[],
            )
        )
    for idx in range(5):
        acts.append(
            SegmentedAct(
                stable_key=f"hard{idx:028d}",
                article_id=f"ret-{idx}",
                section=GazetteSection.DO2,
                publication_date=date(2026, 12, 11),
                edition_number="238",
                number_page="2",
                art_type="Retificação",
                art_category="Orgao",
                identifica=f"RETIFICACAO {idx}",
                official_url="",
                normalized_text="Onde se le",
                trecho_fonte="Onde se le",
                disposition=TriageDisposition.RELEVANT,
                act_hint=CandidateActHint.RETIFICACAO,
                matched_rules=[],
                layout_flags=["contains_html_table"],
            )
        )

    sampled = sample_stratified_candidates(acts, target_count=15)
    assert len(sampled) == 15
    ret_ids = {a.article_id for a in sampled if a.act_hint == CandidateActHint.RETIFICACAO}
    assert len(ret_ids) == 5


def test_sample_stratified_candidates_preserves_nomeacao_when_retificacao_abundant() -> None:
    acts: list[SegmentedAct] = []
    for idx in range(100):
        acts.append(
            SegmentedAct(
                stable_key=f"ret{idx:029d}",
                article_id=f"ret-{idx}",
                section=GazetteSection.DO2,
                publication_date=date(2026, 12, 11),
                edition_number="238",
                number_page="2",
                art_type="Retificação",
                art_category="Orgao",
                identifica=f"RETIFICACAO {idx}",
                official_url="",
                normalized_text="Onde se le",
                trecho_fonte="Onde se le",
                disposition=TriageDisposition.RELEVANT,
                act_hint=CandidateActHint.RETIFICACAO,
                matched_rules=[],
                layout_flags=[],
            )
        )
    for idx in range(50):
        acts.append(
            SegmentedAct(
                stable_key=f"nom{idx:029d}",
                article_id=f"nom-{idx}",
                section=GazetteSection.DO2,
                publication_date=date(2026, 12, 11),
                edition_number="238",
                number_page="1",
                art_type="Portaria",
                art_category="Orgao",
                identifica=f"PORTARIA {idx}",
                official_url="",
                normalized_text="Resolve nomear",
                trecho_fonte="Resolve nomear",
                disposition=TriageDisposition.RELEVANT,
                act_hint=CandidateActHint.NOMEACAO,
                matched_rules=[],
                layout_flags=[],
            )
        )

    sampled = sample_stratified_candidates(acts, target_count=20)
    assert len(sampled) == 20
    ret_count = sum(1 for a in sampled if a.act_hint == CandidateActHint.RETIFICACAO)
    nom_count = sum(1 for a in sampled if a.act_hint == CandidateActHint.NOMEACAO)
    assert ret_count > 0
    assert nom_count > 0
    assert ret_count < 20


def test_evaluate_predictions_preserves_homonym_ranks_and_rejects_generic_ref() -> None:
    excerpt = "Retificacao da Portaria n 101 de 10/11/2026: JOSE SILVA (4), JOSE SILVA (19)."
    case = GoldenSetCase(
        case_id="real-homonym-01",
        synthetic=False,
        description="Homonyms and referenced act accuracy check.",
        raw_excerpt=excerpt,
        expected=ActExtraction(
            tipo_ato=ActType.RETIFICACAO,
            orgao="Orgao Ficticio",
            concurso_ref="Edital 01/2026",
            cargo="Analista",
            pessoas=[
                PersonExtraction(nome="JOSE SILVA", classificacao=4, tipo_vaga=VacancyType.AMPLA),
                PersonExtraction(nome="JOSE SILVA", classificacao=19, tipo_vaga=VacancyType.AMPLA),
            ],
            ato_referenciado="Portaria nº 101 de 10/11/2026",
            data_publicacao=date(2026, 12, 11),
            trecho_fonte=excerpt,
            confianca={"tipo_ato": 0.99},
        ),
    )

    # Prediction omits the second homonym rank (19) and uses punctuation/generic "Portaria"
    pred_partial = case.expected.model_copy(
        update={
            "pessoas": [
                PersonExtraction(nome="JOSE SILVA", classificacao=4, tipo_vaga=VacancyType.AMPLA),
                PersonExtraction(nome="JOSE SILVA", classificacao=99, tipo_vaga=VacancyType.AMPLA),
            ],
            "ato_referenciado": "Portaria",
        }
    )
    summary = evaluate_predictions(
        [case],
        [
            EvalPredictionItem(
                case_id="real-homonym-01", predicted=pred_partial, routed_to_review=True
            )
        ],
    )
    assert summary.person_recall == 0.5
    assert summary.classificacao_accuracy == 0.5
    assert summary.ato_referenciado_accuracy == 0.0

    pred_dash = pred_partial.model_copy(update={"ato_referenciado": "---"})
    summary_dash = evaluate_predictions(
        [case],
        [EvalPredictionItem(case_id="real-homonym-01", predicted=pred_dash, routed_to_review=True)],
    )
    assert summary_dash.ato_referenciado_accuracy == 0.0


def test_run_live_eval_handles_non_synthetic_jsonl_and_cli_skips_bad_zip_names(
    tmp_path: Path,
) -> None:
    excerpt = "PORTARIA N 10 (Edital 01/2026). Resolve nomear MARIA OLIVEIRA (1), ampla."
    case = GoldenSetCase(
        case_id="live-case-01",
        synthetic=False,
        description="Real DOU non-synthetic eval test case.",
        raw_excerpt=excerpt,
        expected=ActExtraction(
            tipo_ato=ActType.NOMEACAO,
            orgao="Orgao X",
            concurso_ref="Edital 01/2026",
            cargo="Analista",
            pessoas=[
                PersonExtraction(
                    nome="MARIA OLIVEIRA", classificacao=1, tipo_vaga=VacancyType.AMPLA
                )
            ],
            data_publicacao=date(2026, 12, 11),
            trecho_fonte=excerpt,
            confianca={
                "tipo_ato": 0.99,
                "orgao": 0.99,
                "concurso_ref": 0.99,
                "cargo": 0.99,
                "pessoas": 0.99,
            },
        ),
    )
    dataset = tmp_path / "golden.jsonl"
    dataset.write_text(case.model_dump_json() + "\n", encoding="utf-8")

    class _MockAdapter:
        def __init__(self, *, api_key: str) -> None:
            assert api_key == "mock-key"

        def extract_act(
            self,
            *,
            act_text: str,
            publication_date: date,
            model_key: str,
            system_prompt: str,
            prompt_version: str,
            schema_version: str,
        ) -> LlmInvocationResult:
            del act_text, publication_date, system_prompt
            return LlmInvocationResult(
                model_key=model_key,
                prompt_version=prompt_version,
                schema_version=schema_version,
                extraction=case.expected,
                raw_json_text="{}",
                cost_usd=0.001,
                latency_ms=50,
            )

    with (
        patch.dict("os.environ", {"LLM_API_KEY": "mock-key"}),
        patch("evals.runner.GeminiExtractorAdapter", _MockAdapter),
    ):
        report_json = run_live_eval(dataset, cache_dir=tmp_path / "eval_cache")
    assert '"person_recall": 1.0' in report_json

    raw_dir = tmp_path / "raw"
    raw_dir.mkdir()
    (raw_dir / "9999-99-99-DO2.zip").write_bytes(b"bad-date")
    (raw_dir / "2026-12-11-DO9.zip").write_bytes(b"bad-section")
    stats = _sample_archived_editions(
        raw_dir=raw_dir, out_path=tmp_path / "out.jsonl", target_count=10
    )
    assert stats["zips_scanned"] == 0
