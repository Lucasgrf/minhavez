"""Deterministic v1 HTML/table cleaner, layout flagger, and personnel-act triage.

Pure Python stdlib only — zero framework, network, LLM, or filesystem dependencies.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from html.parser import HTMLParser

from minhavez.domain.models import (
    CandidateActHint,
    RawGazetteArticle,
    SegmentedAct,
    TriageDisposition,
)

_WHITESPACE_RE = re.compile(r"[ \t\r\f\v]+")
_MULTI_NEWLINE_RE = re.compile(r"\n{3,}")
_CONCURSO_CONTEXT_RE = re.compile(
    r"\b(concurso\s+publico|edital|cadastro\s+de?\s*reserva|processo\s+seletivo\s+simplificado|"
    r"homologad[oa]s?|classificad[oa]s?|classificacao|habilitacao\s+em\s+concurso|"
    r"vaga[s]?\s+(?:ampla|pcd|cotas?|reservad[oa]s?))\b"
)
_COMMISSION_ONLY_RE = re.compile(
    r"\b(cargo\s+em\s+comissao|funcao\s+comissionada|funcao\s+gratificada|"
    r"das-\d+|fcpe|fce\s+\d|cce\s+\d|fg-\d|cargo\s+de\s+natureza\s+especial|"
    r"substituto\s+eventual)\b"
)
_UNRELATED_ACT_RE = re.compile(
    r"\b(aposentar|aposentadoria|pensao\s+civil|pensao\s+vitalicia|abono\s+de\s+permanencia|"
    r"afastamento\s+do\s+pais|autorizar\s+o\s+afastamento|diarias?\s+e\s+passagens|"
    r"ferias|licenca\s+para\s+tratar|exonerar\s+a\s+pedido\s+do\s+cargo\s+em\s+comissao)\b"
)
_TORNAR_SEM_EFEITO_RE = re.compile(r"\btornar\s+sem\s+efeito\b")
_RETIFICACAO_RE = re.compile(r"\b(retificac(?:ao|oes)|retificar|onde\s+se\s+le|leia-se)\b")
_DESISTENCIA_RE = re.compile(
    r"\b(desistenc(?:ia|ias)|desistiu|renuncia\s+a\s+vaga|nao\s+comparecimento\s+para\s+posse)\b"
)
_CONVOCACAO_RE = re.compile(
    r"\b(convocac(?:ao|oes)|convocar|fica[m]?\s+convocad[oa]s?|apresentar-se\s+para\s+posse|"
    r"pericia\s+medica|entrega\s+de\s+documentos)\b"
)
_NOMEACAO_RE = re.compile(
    r"\b(nomeac(?:ao|oes)|nomear|fica[m]?\s+nomead[oa]s?|cargo\s+efetivo|quadro\s+permanente)\b"
)
_CARGO_HEADER_RE = re.compile(r"(?:^|\n)[ \t]*cargo[ \t]*:", re.IGNORECASE)
_BROKEN_WRAP_RE = re.compile(r"[a-zà-ú]-\n[a-zà-ú]", re.IGNORECASE)


class _TableAwareHtmlCleaner(HTMLParser):
    """Converts DOU XML HTML body into clean line-oriented text preserving all table rows."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._parts: list[str] = []
        self._in_row = False
        self._row_cells: list[str] = []
        self._cell_parts: list[str] = []
        self._in_cell = False
        self._ignored_tag_depth = 0
        self.table_count = 0
        self.table_row_count = 0

    def _flush_cell(self) -> None:
        if not self._in_cell:
            return
        cell_text = _WHITESPACE_RE.sub(" ", "".join(self._cell_parts)).strip()
        self._row_cells.append(cell_text)
        self._in_cell = False
        self._cell_parts = []

    def _flush_row(self) -> None:
        self._flush_cell()
        if not self._in_row:
            return
        non_empty = [c for c in self._row_cells if c]
        if non_empty:
            self._parts.append(" | ".join(non_empty) + "\n")
        self._in_row = False
        self._row_cells = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        del attrs
        low = tag.lower()
        if low in {"script", "style"}:
            self._ignored_tag_depth += 1
            return
        if self._ignored_tag_depth > 0:
            return
        if low == "table":
            self._flush_row()
            self.table_count += 1
            self._parts.append("\n")
        elif low == "tr":
            self._flush_row()
            self._in_row = True
            self._row_cells = []
            self.table_row_count += 1
        elif low in {"td", "th"}:
            if not self._in_row:
                self._in_row = True
                self._row_cells = []
                self.table_row_count += 1
            self._flush_cell()
            self._in_cell = True
            self._cell_parts = []
        elif low in {"p", "br", "div", "li", "h1", "h2", "h3", "h4"}:
            if self._in_cell:
                self._cell_parts.append(" ")
            else:
                self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        low = tag.lower()
        if low in {"script", "style"}:
            if self._ignored_tag_depth > 0:
                self._ignored_tag_depth -= 1
            return
        if self._ignored_tag_depth > 0:
            return
        if low in {"td", "th"}:
            self._flush_cell()
        elif low == "tr":
            self._flush_row()
        elif low == "table":
            self._flush_row()
            self._parts.append("\n")
        elif low in {"p", "div", "li", "h1", "h2", "h3", "h4"}:
            if self._in_cell:
                self._cell_parts.append(" ")
            else:
                self._parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._ignored_tag_depth > 0:
            return
        if self._in_cell:
            self._cell_parts.append(data)
        else:
            self._parts.append(data)

    def close(self) -> None:
        super().close()
        self._flush_row()

    def get_text(self) -> str:
        raw = "".join(self._parts)
        lines = [_WHITESPACE_RE.sub(" ", line).strip() for line in raw.splitlines()]
        joined = "\n".join(lines)
        return _MULTI_NEWLINE_RE.sub("\n\n", joined).strip()


def compute_sha256(data: bytes) -> str:
    """Compute lowercase hexadecimal SHA-256 digest."""
    return hashlib.sha256(data).hexdigest()


def normalize_portuguese_text(text: str) -> str:
    """Strip diacritics, lowercase, and collapse whitespace for deterministic rule matching."""
    decomposed = unicodedata.normalize("NFD", text)
    without_accents = "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")
    return re.sub(r"\s+", " ", without_accents).strip().lower()


def normalize_html_body(html_text: str) -> tuple[str, list[str]]:
    """Convert DOU HTML body into normalized text and detect layout complexity flags."""
    cleaner = _TableAwareHtmlCleaner()
    cleaner.feed(html_text)
    cleaner.close()
    cleaned = cleaner.get_text()

    flags: list[str] = []
    if cleaner.table_count > 0:
        flags.append("contains_html_table")
    if cleaner.table_row_count >= 20 or len(cleaned.splitlines()) >= 40:
        flags.append("long_candidate_list")
    if _BROKEN_WRAP_RE.search(cleaned):
        flags.append("possible_broken_line_wrap")
    if len(_CARGO_HEADER_RE.findall(cleaned)) >= 2 or cleaned.lower().count("cargo:") >= 2:
        flags.append("multi_track_headers")

    return cleaned, flags


def _compute_stable_key(article: RawGazetteArticle, normalized_body: str) -> str:
    digest_input = "|".join(
        [
            article.section.value,
            article.publication_date.isoformat(),
            article.article_id.strip(),
            normalize_portuguese_text(article.identifica),
            compute_sha256(normalized_body.encode("utf-8")),
        ]
    ).encode("utf-8")
    return compute_sha256(digest_input)[:32]


def _detect_hint(norm: str) -> tuple[CandidateActHint, list[str]]:
    rules: list[str] = []
    if _TORNAR_SEM_EFEITO_RE.search(norm):
        rules.append("hint:tornar_sem_efeito")
        return CandidateActHint.TORNAR_SEM_EFEITO, rules
    if _RETIFICACAO_RE.search(norm):
        rules.append("hint:retificacao")
        return CandidateActHint.RETIFICACAO, rules
    if _DESISTENCIA_RE.search(norm):
        rules.append("hint:desistencia")
        return CandidateActHint.DESISTENCIA, rules
    if _CONVOCACAO_RE.search(norm):
        rules.append("hint:convocacao")
        return CandidateActHint.CONVOCACAO, rules
    if _NOMEACAO_RE.search(norm):
        rules.append("hint:nomeacao")
        return CandidateActHint.NOMEACAO, rules
    return CandidateActHint.OUTRO, rules


def classify_and_triage_article(article: RawGazetteArticle) -> SegmentedAct:
    """Apply deterministic v1 segmentation and recall-first pre-LLM triage."""
    cleaned_body, layout_flags = normalize_html_body(article.texto_html)
    full_text = "\n".join(
        part.strip() for part in (article.identifica, cleaned_body) if part and part.strip()
    )
    norm = normalize_portuguese_text(full_text)
    matched_rules: list[str] = []

    has_concurso_context = bool(_CONCURSO_CONTEXT_RE.search(norm))
    if has_concurso_context:
        matched_rules.append("context:concurso_or_edital")

    has_commission_only = bool(_COMMISSION_ONLY_RE.search(norm)) and not has_concurso_context
    has_unrelated = bool(_UNRELATED_ACT_RE.search(norm)) and not has_concurso_context

    hint, hint_rules = _detect_hint(norm)
    matched_rules.extend(hint_rules)

    if has_unrelated and hint == CandidateActHint.OUTRO:
        matched_rules.append("filter:unrelated_personnel_act")
        disposition = TriageDisposition.IRRELEVANT
    elif has_commission_only and hint in {CandidateActHint.NOMEACAO, CandidateActHint.OUTRO}:
        matched_rules.append("filter:commission_role_without_concurso")
        disposition = TriageDisposition.IRRELEVANT
        hint = CandidateActHint.OUTRO
    elif hint != CandidateActHint.OUTRO and has_concurso_context:
        disposition = TriageDisposition.RELEVANT
    elif hint != CandidateActHint.OUTRO:
        if has_unrelated:
            matched_rules.append("recall_guard:mixed_unrelated_and_act_hint")
        else:
            matched_rules.append("recall_guard:ambiguous_without_edital")
        disposition = TriageDisposition.NEEDS_LLM_TRIAGE
    elif has_concurso_context:
        matched_rules.append("recall_guard:concurso_context_unknown_act")
        disposition = TriageDisposition.NEEDS_LLM_TRIAGE
    else:
        matched_rules.append("filter:no_personnel_queue_signal")
        disposition = TriageDisposition.IRRELEVANT

    excerpt = cleaned_body[:1500] if cleaned_body else full_text[:1500]

    return SegmentedAct(
        stable_key=_compute_stable_key(article, cleaned_body),
        article_id=article.article_id,
        section=article.section,
        publication_date=article.publication_date,
        edition_number=article.edition_number,
        number_page=article.number_page,
        art_type=article.art_type,
        art_category=article.art_category,
        identifica=article.identifica,
        official_url=article.official_url,
        normalized_text=full_text,
        trecho_fonte=excerpt,
        disposition=disposition,
        act_hint=hint,
        matched_rules=matched_rules,
        layout_flags=layout_flags,
    )


def segment_articles(articles: list[RawGazetteArticle]) -> list[SegmentedAct]:
    """Segment and triage a sequence of raw gazette articles deterministically."""
    return [classify_and_triage_article(article) for article in articles]
