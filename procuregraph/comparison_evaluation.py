import copy
from typing import Any

from .comparison import compare_offers
from .models import DataValidationError


VALID_DECISIONS = {"eligible", "ineligible", "needs_information"}
VALID_STATUSES = {"met", "failed", "unknown"}


def _non_empty_text(value: Any, context: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise DataValidationError(f"{context} must be a non-empty string")
    return value.strip()


def _apply_mutation(catalog: dict[str, Any], case: dict[str, Any]) -> None:
    mutation = case.get("mutation")
    if mutation is None:
        return
    if not isinstance(mutation, dict):
        raise DataValidationError(f"case {case['case_id']}.mutation must be an object")

    offer_id = _non_empty_text(
        case.get("offer_id"),
        f"case {case['case_id']}.offer_id",
    )
    targets = [
        offer
        for offer in catalog["offers"]
        if isinstance(offer, dict) and offer.get("offer_id") == offer_id
    ]
    if len(targets) != 1:
        raise DataValidationError(
            f"case {case['case_id']} must target exactly one known offer"
        )
    claims = targets[0].get("claims")
    if not isinstance(claims, dict):
        raise DataValidationError(f"offer {offer_id}.claims must be an object")

    remove_claim = mutation.get("remove_claim")
    set_claim = mutation.get("set_claim")
    if (remove_claim is None) == (set_claim is None) or len(mutation) != 1:
        raise DataValidationError(
            f"case {case['case_id']}.mutation must specify exactly one operation"
        )
    if remove_claim is not None:
        field = _non_empty_text(
            remove_claim,
            f"case {case['case_id']}.mutation.remove_claim",
        )
        claims.pop(field, None)
        return
    if not isinstance(set_claim, dict) or len(set_claim) != 1:
        raise DataValidationError(
            f"case {case['case_id']}.mutation.set_claim must contain one claim"
        )
    field, claim = next(iter(set_claim.items()))
    field = _non_empty_text(field, f"case {case['case_id']}.mutation.set_claim field")
    if not isinstance(claim, dict):
        raise DataValidationError(
            f"case {case['case_id']}.mutation.set_claim.{field} must be an object"
        )
    claims[field] = copy.deepcopy(claim)


def evaluate_comparison_cases(
    request: Any,
    catalog: Any,
    cases: Any,
) -> dict[str, Any]:
    if not isinstance(catalog, dict) or catalog.get("synthetic") is not True:
        raise DataValidationError("comparison evaluation requires a synthetic catalog")
    if not isinstance(cases, list) or not cases:
        raise DataValidationError("comparison evaluation cases must not be empty")

    case_ids: set[str] = set()
    results: list[dict[str, Any]] = []
    decision_assertions = passed_decisions = 0
    criterion_assertions = passed_criteria = 0
    ranking_assertions = passed_rankings = 0

    for index, raw_case in enumerate(cases):
        context = f"comparison evaluation case {index + 1}"
        if not isinstance(raw_case, dict):
            raise DataValidationError(f"{context} must be an object")
        case_id = _non_empty_text(raw_case.get("case_id"), f"{context}.case_id")
        if case_id in case_ids:
            raise DataValidationError(f"duplicate comparison evaluation case_id: {case_id}")
        case_ids.add(case_id)

        scenario_catalog = copy.deepcopy(catalog)
        _apply_mutation(scenario_catalog, raw_case)
        report = compare_offers(request, scenario_catalog)
        offers = {item["offer_id"]: item for item in report["offers"]}

        expected_decisions = raw_case.get("expected_decisions")
        if expected_decisions is not None:
            if not isinstance(expected_decisions, dict) or not expected_decisions:
                raise DataValidationError(
                    f"case {case_id}.expected_decisions must be a non-empty object"
                )
            decision_checks = []
            for offer_id, expected in expected_decisions.items():
                offer_id = _non_empty_text(
                    offer_id, f"case {case_id}.expected_decisions offer_id"
                )
                if not isinstance(expected, str) or expected not in VALID_DECISIONS:
                    raise DataValidationError(
                        f"case {case_id} has invalid expected decision for {offer_id}"
                    )
                if offer_id not in offers:
                    raise DataValidationError(
                        f"case {case_id} references unknown offer {offer_id}"
                    )
                actual = offers[offer_id]["decision"]
                passed = actual == expected
                decision_assertions += 1
                passed_decisions += int(passed)
                decision_checks.append(
                    {
                        "offer_id": offer_id,
                        "expected": expected,
                        "actual": actual,
                        "passed": passed,
                    }
                )
        else:
            decision_checks = []

        expected_criteria = raw_case.get("expected_criteria")
        if expected_criteria is not None:
            target_id = _non_empty_text(
                raw_case.get("offer_id"), f"case {case_id}.offer_id"
            )
            if target_id not in offers:
                raise DataValidationError(
                    f"case {case_id} references unknown offer {target_id}"
                )
            if not isinstance(expected_criteria, dict) or not expected_criteria:
                raise DataValidationError(
                    f"case {case_id}.expected_criteria must be a non-empty object"
                )
            actual_criteria = {
                item["requirement"]: item["status"]
                for item in offers[target_id]["criteria"]
            }
            criterion_checks = []
            for name, expected in expected_criteria.items():
                name = _non_empty_text(name, f"case {case_id}.expected_criteria name")
                if not isinstance(expected, str) or expected not in VALID_STATUSES:
                    raise DataValidationError(
                        f"case {case_id} has invalid expected status for {name}"
                    )
                if name not in actual_criteria:
                    raise DataValidationError(
                        f"case {case_id} references unknown criterion {name}"
                    )
                actual = actual_criteria[name]
                passed = actual == expected
                criterion_assertions += 1
                passed_criteria += int(passed)
                criterion_checks.append(
                    {
                        "requirement": name,
                        "expected": expected,
                        "actual": actual,
                        "passed": passed,
                    }
                )
        else:
            criterion_checks = []

        expected_ranking = raw_case.get("expected_eligible_ranked_offer_ids")
        if expected_ranking is not None:
            if not isinstance(expected_ranking, list) or not all(
                isinstance(item, str) for item in expected_ranking
            ):
                raise DataValidationError(
                    f"case {case_id}.expected_eligible_ranked_offer_ids must be a list of strings"
                )
            actual_ranking = report["eligible_ranked_offer_ids"]
            passed = actual_ranking == expected_ranking
            ranking_assertions += 1
            passed_rankings += int(passed)
            ranking_check = {
                "expected": expected_ranking,
                "actual": actual_ranking,
                "passed": passed,
            }
        else:
            ranking_check = None

        case_passed = (
            all(item["passed"] for item in decision_checks)
            and all(item["passed"] for item in criterion_checks)
            and (ranking_check is None or ranking_check["passed"])
            and bool(decision_checks or criterion_checks or ranking_check)
        )
        results.append(
            {
                "case_id": case_id,
                "passed": case_passed,
                "decision_checks": decision_checks,
                "criterion_checks": criterion_checks,
                "ranking_check": ranking_check,
            }
        )

    passed_cases = sum(item["passed"] for item in results)
    return {
        "synthetic_evaluation": True,
        "case_count": len(results),
        "passed_cases": passed_cases,
        "case_pass_rate": round(passed_cases / len(results), 4),
        "decision_assertions": decision_assertions,
        "decision_accuracy": (
            round(passed_decisions / decision_assertions, 4)
            if decision_assertions
            else None
        ),
        "criterion_assertions": criterion_assertions,
        "criterion_status_accuracy": (
            round(passed_criteria / criterion_assertions, 4)
            if criterion_assertions
            else None
        ),
        "ranking_assertions": ranking_assertions,
        "ranking_accuracy": (
            round(passed_rankings / ranking_assertions, 4)
            if ranking_assertions
            else None
        ),
        "cases": results,
        "limitations": (
            "Fixed synthetic regression cases only; these metrics do not estimate "
            "real-world accuracy, buyer usability, or time savings."
        ),
    }
