"""Per-field recall-first evaluation metrics and baseline regression comparator for MinhaVez."""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence

from pydantic import BaseModel, Field

from evals.schema import ActExtraction, ActType, GoldenSetCase
from minhavez.domain.extraction import normalize_person_name


class EvalPredictionItem(BaseModel):
    """Single model prediction output paired to an evaluation case ID."""

    case_id: str
    predicted: ActExtraction | None = None
    routed_to_review: bool = False
    cost_usd: float = Field(default=0.0, ge=0.0)
    latency_ms: int = Field(default=0, ge=0)


class EvalMetricsSummary(BaseModel):
    """Aggregate per-field metrics aligned with docs/01-specification.md Section 5.3."""

    total_cases: int = Field(ge=1)
    schema_valid_rate: float = Field(ge=0.0, le=1.0)
    tipo_ato_accuracy: float = Field(ge=0.0, le=1.0)
    person_precision: float = Field(ge=0.0, le=1.0)
    person_recall: float = Field(ge=0.0, le=1.0)
    person_f1: float = Field(ge=0.0, le=1.0)
    classificacao_accuracy: float = Field(ge=0.0, le=1.0)
    ato_referenciado_accuracy: float = Field(ge=0.0, le=1.0)
    pending_review_rate: float = Field(ge=0.0, le=1.0)
    avg_cost_usd: float = Field(ge=0.0)
    avg_latency_ms: float = Field(ge=0.0)


class RegressionTolerances(BaseModel):
    """Maximum allowed metric drops relative to measured M1 baseline (calibrated post-M1)."""

    max_person_recall_drop: float = Field(ge=0.0, le=1.0)
    max_tipo_ato_drop: float = Field(ge=0.0, le=1.0)
    max_classificacao_drop: float = Field(ge=0.0, le=1.0)
    max_schema_valid_drop: float = Field(ge=0.0, le=1.0)


class RegressionComparison(BaseModel):
    """Before/after evaluation comparison result for CI PR comments."""

    passed: bool
    candidate: EvalMetricsSummary
    baseline: EvalMetricsSummary
    regressions: list[str] = Field(default_factory=list)


def _person_match_key(nome: str, classificacao: int | None) -> tuple[str, int | None]:
    return (normalize_person_name(nome), classificacao)


def evaluate_predictions(
    cases: Sequence[GoldenSetCase],
    predictions: Sequence[EvalPredictionItem],
) -> EvalMetricsSummary:
    """Compute per-field recall-first metrics across `cases`."""
    if not cases:
        raise ValueError("At least one evaluation case is required.")

    pred_by_id = {item.case_id: item for item in predictions}
    total = len(cases)

    schema_valid = 0
    tipo_ato_ok = 0
    review_count = 0
    total_cost = 0.0
    total_latency = 0

    expected_people_total = 0
    predicted_people_total = 0
    matched_people_total = 0

    rank_expected_total = 0
    rank_matched_total = 0

    ref_expected_total = 0
    ref_matched_total = 0

    for case in cases:
        exp = case.expected
        exp_people = Counter(_person_match_key(p.nome, p.classificacao) for p in exp.pessoas)
        expected_people_total += sum(exp_people.values())

        exp_ranks = Counter(
            _person_match_key(p.nome, p.classificacao)
            for p in exp.pessoas
            if p.classificacao is not None
        )
        rank_expected_total += sum(exp_ranks.values())

        needs_ref = exp.tipo_ato in {ActType.RETIFICACAO, ActType.TORNAR_SEM_EFEITO}
        if needs_ref:
            ref_expected_total += 1

        pred_item = pred_by_id.get(case.case_id)
        if pred_item is None:
            continue

        total_cost += pred_item.cost_usd
        total_latency += pred_item.latency_ms
        if pred_item.routed_to_review:
            review_count += 1

        pred = pred_item.predicted
        if pred is None:
            continue

        schema_valid += 1
        if pred.tipo_ato == exp.tipo_ato:
            tipo_ato_ok += 1

        pred_people = Counter(_person_match_key(p.nome, p.classificacao) for p in pred.pessoas)
        predicted_people_total += sum(pred_people.values())
        matched_people_total += sum((exp_people & pred_people).values())

        pred_ranks = Counter(
            _person_match_key(p.nome, p.classificacao)
            for p in pred.pessoas
            if p.classificacao is not None
        )
        rank_matched_total += sum((exp_ranks & pred_ranks).values())

        if needs_ref and pred.ato_referenciado and exp.ato_referenciado:
            exp_ref_norm = normalize_person_name(exp.ato_referenciado, strip_particles=False)
            pred_ref_norm = normalize_person_name(pred.ato_referenciado, strip_particles=False)
            if (
                bool(exp_ref_norm)
                and bool(pred_ref_norm)
                and (
                    exp_ref_norm == pred_ref_norm
                    or exp_ref_norm in pred_ref_norm
                    or (
                        len(pred_ref_norm.split()) >= 2
                        and len(pred_ref_norm) >= 8
                        and pred_ref_norm in exp_ref_norm
                    )
                )
            ):
                ref_matched_total += 1

    precision = matched_people_total / predicted_people_total if predicted_people_total > 0 else 1.0
    recall = matched_people_total / expected_people_total if expected_people_total > 0 else 1.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0

    return EvalMetricsSummary(
        total_cases=total,
        schema_valid_rate=round(schema_valid / total, 4),
        tipo_ato_accuracy=round(tipo_ato_ok / total, 4),
        person_precision=round(precision, 4),
        person_recall=round(recall, 4),
        person_f1=round(f1, 4),
        classificacao_accuracy=round(
            rank_matched_total / rank_expected_total if rank_expected_total > 0 else 1.0, 4
        ),
        ato_referenciado_accuracy=round(
            ref_matched_total / ref_expected_total if ref_expected_total > 0 else 1.0, 4
        ),
        pending_review_rate=round(review_count / total, 4),
        avg_cost_usd=round(total_cost / total, 6),
        avg_latency_ms=round(total_latency / total, 2),
    )


def compare_metrics_against_baseline(
    candidate: EvalMetricsSummary,
    baseline: EvalMetricsSummary,
    tolerances: RegressionTolerances,
) -> RegressionComparison:
    """Compare candidate metrics against baseline and flag critical regressions."""
    checks = [
        (
            "person_recall",
            candidate.person_recall,
            baseline.person_recall,
            tolerances.max_person_recall_drop,
        ),
        (
            "tipo_ato_accuracy",
            candidate.tipo_ato_accuracy,
            baseline.tipo_ato_accuracy,
            tolerances.max_tipo_ato_drop,
        ),
        (
            "classificacao_accuracy",
            candidate.classificacao_accuracy,
            baseline.classificacao_accuracy,
            tolerances.max_classificacao_drop,
        ),
        (
            "schema_valid_rate",
            candidate.schema_valid_rate,
            baseline.schema_valid_rate,
            tolerances.max_schema_valid_drop,
        ),
    ]
    regressions: list[str] = []
    for name, cand_val, base_val, max_drop in checks:
        drop = round(base_val - cand_val, 4)
        if drop > max_drop:
            regressions.append(
                f"{name} dropped by {drop:.4f} (baseline={base_val:.4f}, "
                f"candidate={cand_val:.4f}, max_drop={max_drop:.4f})"
            )

    return RegressionComparison(
        passed=not regressions,
        candidate=candidate,
        baseline=baseline,
        regressions=regressions,
    )


def format_comparison_markdown(comparison: RegressionComparison) -> str:
    """Render a zero-PII Markdown before/after diff table suitable for PR comments."""
    b = comparison.baseline
    c = comparison.candidate
    status_badge = "PASS" if comparison.passed else "REGRESSION DETECTED"
    lines = [
        f"### Evals Regression Gate — {status_badge}",
        "",
        "| Metric | Baseline | Candidate | Delta |",
        "| --- | ---: | ---: | ---: |",
    ]
    rows = [
        ("schema_valid_rate", b.schema_valid_rate, c.schema_valid_rate),
        ("tipo_ato_accuracy", b.tipo_ato_accuracy, c.tipo_ato_accuracy),
        ("person_recall (priority)", b.person_recall, c.person_recall),
        ("person_precision", b.person_precision, c.person_precision),
        ("classificacao_accuracy", b.classificacao_accuracy, c.classificacao_accuracy),
        ("ato_referenciado_accuracy", b.ato_referenciado_accuracy, c.ato_referenciado_accuracy),
        ("pending_review_rate", b.pending_review_rate, c.pending_review_rate),
        ("avg_cost_usd", b.avg_cost_usd, c.avg_cost_usd),
    ]
    for label, bv, cv in rows:
        delta = cv - bv
        lines.append(f"| `{label}` | {bv:.4f} | {cv:.4f} | {delta:+.4f} |")

    if comparison.regressions:
        lines.append("")
        lines.append("**Regressions:**")
        for reg in comparison.regressions:
            lines.append(f"- {reg}")

    return "\n".join(lines)
