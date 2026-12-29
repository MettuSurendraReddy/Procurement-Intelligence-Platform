from dataclasses import dataclass
from typing import Any

from .models import DataValidationError, Offer, Request
from .matching import find_matches


@dataclass(frozen=True)
class CaseResult:
    case_id: str
    expected_offer_ids: tuple[str, ...]
    predicted_offer_ids: tuple[str, ...]
    exact_set_match: bool
    precision: float
    recall: float
    abstention_correct: bool


@dataclass(frozen=True)
class EvaluationReport:
    case_results: tuple[CaseResult, ...]
    exact_set_match_rate: float
    mean_precision: float
    mean_recall: float
    abstention_accuracy: float


def _ratio(numerator: int, denominator: int) -> float:
    return numerator / denominator if denominator else 1.0


def evaluate_cases(
    offers: list[Offer],
    cases: list[dict[str, Any]],
) -> EvaluationReport:
    if not cases:
        raise DataValidationError("evaluation cases must not be empty")

    results: list[CaseResult] = []
    seen_case_ids: set[str] = set()
    for raw_case in cases:
        if not isinstance(raw_case, dict):
            raise DataValidationError("each evaluation case must be an object")
        case_id = raw_case.get("case_id")
        if not isinstance(case_id, str) or not case_id.strip():
            raise DataValidationError("evaluation case.case_id must be a non-empty string")
        case_id = case_id.strip()
        if case_id in seen_case_ids:
            raise DataValidationError(f"duplicate evaluation case_id: {case_id}")
        seen_case_ids.add(case_id)

        request = Request.from_dict(raw_case.get("request"))
        expected = raw_case.get("expected_offer_ids")
        if not isinstance(expected, list) or any(
            not isinstance(value, str) or not value.strip() for value in expected
        ):
            raise DataValidationError(
                f"evaluation case {case_id}.expected_offer_ids must be a list of non-empty strings"
            )
        expected_ids = tuple(expected)
        if len(expected_ids) != len(set(expected_ids)):
            raise DataValidationError(
                f"evaluation case {case_id} contains duplicate expected offer IDs"
            )

        predicted_ids = tuple(
            offer.offer_id for offer in find_matches(request, offers).offers
        )
        expected_set = set(expected_ids)
        predicted_set = set(predicted_ids)
        results.append(
            CaseResult(
                case_id=case_id,
                expected_offer_ids=expected_ids,
                predicted_offer_ids=predicted_ids,
                exact_set_match=expected_set == predicted_set,
                precision=_ratio(len(expected_set & predicted_set), len(predicted_set)),
                recall=_ratio(len(expected_set & predicted_set), len(expected_set)),
                abstention_correct=(not expected_ids) == (not predicted_ids),
            )
        )

    count = len(results)
    return EvaluationReport(
        case_results=tuple(results),
        exact_set_match_rate=sum(result.exact_set_match for result in results) / count,
        mean_precision=sum(result.precision for result in results) / count,
        mean_recall=sum(result.recall for result in results) / count,
        abstention_accuracy=sum(result.abstention_correct for result in results) / count,
    )
