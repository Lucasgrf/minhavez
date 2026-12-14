"""Unit tests for pure domain models, SHA-256 helpers, and v1 act segmentation."""

from __future__ import annotations

from datetime import date

from minhavez.domain.models import (
    CandidateActHint,
    GazetteSection,
    RawGazetteArticle,
    TriageDisposition,
)
from minhavez.domain.segmentation import (
    classify_and_triage_article,
    compute_sha256,
    normalize_html_body,
    normalize_portuguese_text,
    segment_articles,
)


def _make_article(
    *,
    article_id: str = "art-001",
    art_type: str = "Portaria",
    art_category: str = "Ministério da Gestão",
    identifica: str = "PORTARIA MGI Nº 120, DE 10 DE DEZEMBRO DE 2026",
    texto_html: str = "<p>Texto padrão</p>",
) -> RawGazetteArticle:
    return RawGazetteArticle(
        article_id=article_id,
        section=GazetteSection.DO2,
        publication_date=date(2026, 12, 11),
        edition_number="238",
        number_page="12",
        art_type=art_type,
        art_category=art_category,
        identifica=identifica,
        texto_html=texto_html,
        official_url="https://www.in.gov.br/web/dou/-/portaria-120",
    )


def test_compute_sha256_is_deterministic() -> None:
    digest_a = compute_sha256(b"dou-xml-payload")
    digest_b = compute_sha256(b"dou-xml-payload")
    assert digest_a == digest_b
    assert len(digest_a) == 64


def test_normalize_portuguese_text_removes_accents_and_extra_whitespace() -> None:
    assert normalize_portuguese_text("  Nomeação   de   Candidatos — Edital Nº 01 ") == (
        "nomeacao de candidatos — edital nº 01"
    )


def test_normalize_html_body_formats_tables_and_detects_layout_flags() -> None:
    rows = "".join(
        f"<tr><td>{idx}</td><td>CANDIDATO SINTETICO {idx}</td><td>Ampla</td></tr>"
        for idx in range(1, 28)
    )
    html = (
        "<p>O MINISTRO resolve nomear os candidatos aprovados no concurso público, "
        "Edital nº 01/2025:</p>"
        f"<table><tr><th>Class</th><th>Nome</th><th>Vaga</th></tr>{rows}</table>"
        "<p>Cargo: Analista de Planejamento (Sede/DF) e Cargo: Especialista (RJ).</p>"
    )
    clean_text, flags = normalize_html_body(html)

    assert "Class | Nome | Vaga" in clean_text
    assert "27 | CANDIDATO SINTETICO 27 | Ampla" in clean_text
    assert "contains_html_table" in flags
    assert "long_candidate_list" in flags
    assert "multi_track_headers" in flags


def test_triage_identifies_nomeacao_with_concurso_context_as_relevant() -> None:
    article = _make_article(
        texto_html=(
            "<p>Resolve nomear para o cargo efetivo, em virtude de habilitação em concurso "
            "público (Edital nº 04/2025), o candidato classificado em 12º lugar.</p>"
        )
    )
    act = classify_and_triage_article(article)
    assert act.disposition == TriageDisposition.RELEVANT
    assert act.act_hint == CandidateActHint.NOMEACAO
    assert act.stable_key
    assert act.trecho_fonte in act.normalized_text


def test_triage_identifies_retificacao_and_tornar_sem_efeito_and_desistencia() -> None:
    ret = classify_and_triage_article(
        _make_article(
            article_id="art-ret",
            identifica="RETIFICAÇÃO",
            texto_html=(
                "<p>Na Portaria nº 90, referente ao concurso público Edital 02/2025, "
                "onde se lê: classificação 10, leia-se: classificação 11.</p>"
            ),
        )
    )
    assert ret.disposition == TriageDisposition.RELEVANT
    assert ret.act_hint == CandidateActHint.RETIFICACAO

    tse = classify_and_triage_article(
        _make_article(
            article_id="art-tse",
            texto_html=(
                "<p>Resolve tornar sem efeito a nomeação constante da Portaria nº 80, "
                "referente ao concurso público Edital 02/2025, por não apresentação.</p>"
            ),
        )
    )
    assert tse.disposition == TriageDisposition.RELEVANT
    assert tse.act_hint == CandidateActHint.TORNAR_SEM_EFEITO

    des = classify_and_triage_article(
        _make_article(
            article_id="art-des",
            texto_html=(
                "<p>Declara a desistência expressa da vaga de candidato convocado no "
                "concurso público Edital 02/2025.</p>"
            ),
        )
    )
    assert des.disposition == TriageDisposition.RELEVANT
    assert des.act_hint == CandidateActHint.DESISTENCIA


def test_triage_filters_clearly_unrelated_dou_section2_acts() -> None:
    retirement = classify_and_triage_article(
        _make_article(
            article_id="art-apos",
            texto_html="<p>Resolve conceder aposentadoria voluntária à servidora matrícula 1234.</p>",
        )
    )
    assert retirement.disposition == TriageDisposition.IRRELEVANT
    assert retirement.act_hint == CandidateActHint.OUTRO

    commission = classify_and_triage_article(
        _make_article(
            article_id="art-das",
            texto_html=(
                "<p>Resolve nomear servidor para exercer o cargo em comissão de "
                "Coordenador-Geral, código FCE 1.13, dispensando-o da função anterior.</p>"
            ),
        )
    )
    assert commission.disposition == TriageDisposition.IRRELEVANT
    assert commission.act_hint == CandidateActHint.OUTRO


def test_triage_routes_ambiguous_appointment_to_llm_triage_for_recall() -> None:
    ambiguous = classify_and_triage_article(
        _make_article(
            article_id="art-amb",
            texto_html=(
                "<p>Resolve nomear os candidatos abaixo relacionados para o quadro "
                "permanente da autarquia, conforme processo SEI 12345.</p>"
            ),
        )
    )
    assert ambiguous.disposition == TriageDisposition.NEEDS_LLM_TRIAGE
    assert ambiguous.act_hint == CandidateActHint.NOMEACAO


def test_segment_articles_preserves_stable_keys_across_runs() -> None:
    articles = [
        _make_article(article_id="a1", texto_html="<p>Concurso público Edital 01: nomear.</p>"),
        _make_article(article_id="a2", texto_html="<p>Conceder pensão civil vitalícia.</p>"),
    ]
    run1 = segment_articles(articles)
    run2 = segment_articles(articles)
    assert [a.stable_key for a in run1] == [a.stable_key for a in run2]
    assert len({a.stable_key for a in run1}) == 2


def test_html_cleaner_handles_nested_tags_omitted_closures_and_scripts() -> None:
    html = (
        "<style>.x{color:red}</style><script>alert(1)</script>"
        "<h2>Cargo: Analista</h2><p>Texto &lt;table&gt;literal&lt;/table&gt;</p>"
        "<table><tr><td><p>1</p></td><td><p>Maria</p><p>Silva</p></td></tr>"
        "<tr><td>2<td>Joao<td>Ampla</tr></table>"
    )
    clean_text, flags = normalize_html_body(html)

    assert "alert(1)" not in clean_text
    assert "color:red" not in clean_text
    assert "1 | Maria Silva" in clean_text
    assert "2 | Joao | Ampla" in clean_text
    assert "<table>literal</table>" in clean_text
    assert "contains_html_table" in flags


def test_html_cleaner_does_not_flag_escaped_table_entities_as_html_table() -> None:
    clean_text, flags = normalize_html_body(
        "<p>&lt;table&gt;&lt;tr&gt;&lt;td&gt;X&lt;/td&gt;&lt;/tr&gt;&lt;/table&gt;</p>"
    )
    assert "<table>" in clean_text
    assert "contains_html_table" not in flags


def test_triage_handles_plurals_uppercase_wraps_and_mixed_unrelated_terms() -> None:
    plural_nom = classify_and_triage_article(
        _make_article(
            article_id="art-pl",
            identifica="PORTARIA DE NOMEAÇÕES",
            texto_html="<p>Publica nomeações para vagas reservadas do concurso público Edital 01/2026.</p>",
        )
    )
    assert plural_nom.disposition == TriageDisposition.RELEVANT
    assert plural_nom.act_hint == CandidateActHint.NOMEACAO

    mixed = classify_and_triage_article(
        _make_article(
            article_id="art-mix",
            texto_html="<p>Resolve tornar sem efeito a nomeação de Fulano por motivo de férias.</p>",
        )
    )
    assert mixed.disposition == TriageDisposition.NEEDS_LLM_TRIAGE
    assert mixed.act_hint == CandidateActHint.TORNAR_SEM_EFEITO

    _, wrap_flags = normalize_html_body("<p>ADMINISTRA-\nÇÃO</p>")
    assert "possible_broken_line_wrap" in wrap_flags


def test_clean_architecture_import_boundaries() -> None:
    import ast
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent / "src" / "minhavez"
    domain_forbidden = {
        "httpx",
        "defusedxml",
        "fastapi",
        "celery",
        "sqlalchemy",
        "langfuse",
        "pathlib",
        "os",
        "xml",
        "urllib",
    }
    for py_file in (root / "domain").glob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name.split(".")[0] not in domain_forbidden
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert node.module.split(".")[0] not in domain_forbidden
                assert not node.module.startswith("minhavez.adapters")
                assert not node.module.startswith("minhavez.application")

    app_forbidden = {"httpx", "defusedxml", "fastapi", "celery", "sqlalchemy", "langfuse"}
    for py_file in (root / "application").glob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name.split(".")[0] not in app_forbidden
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert node.module.split(".")[0] not in app_forbidden
                assert not node.module.startswith("minhavez.adapters")
