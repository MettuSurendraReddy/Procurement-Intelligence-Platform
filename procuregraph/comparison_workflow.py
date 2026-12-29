from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from .catalog import load_json
from .cli import DEFAULT_COMPARISON_OFFERS
from .comparison import compare_offers
from .models import DataValidationError


class ComparisonState(TypedDict, total=False):
    request: dict[str, Any]
    comparison: dict[str, Any]
    status: str
    error: str
    review_required: bool
    review_decision: str
    information_requests: list[str]


def compare_synthetic_offers(state: ComparisonState) -> dict[str, Any]:
    try:
        report = compare_offers(
            state["request"],
            load_json(DEFAULT_COMPARISON_OFFERS),
        )
    except DataValidationError as exc:
        return {
            "status": "comparison_error",
            "error": str(exc),
            "review_required": False,
        }

    review_required = bool(report["eligible_ranked_offer_ids"]) or any(
        offer["decision"] == "needs_information"
        for offer in report["offers"]
    )
    return {
        "comparison": report,
        "status": "pending_human_review" if review_required else "abstained",
        "review_required": review_required,
    }


def route_comparison(state: ComparisonState) -> str:
    return "human_review" if state.get("review_required") else END


def review_comparison(state: ComparisonState) -> dict[str, Any]:
    response = interrupt(
        {
            "message": (
                "Review the eligible offers and any unresolved information. "
                "You may approve, reject, or record information to request. "
                "This workflow cannot purchase or contact suppliers."
            ),
            "allowed_decisions": [
                "approve",
                "reject",
                "request_information",
            ],
            "request_id": state["comparison"]["request_id"],
            "eligible_ranked_offer_ids": state["comparison"][
                "eligible_ranked_offer_ids"
            ],
            "offers": state["comparison"]["offers"],
        }
    )
    if not isinstance(response, dict) or response.get("decision") not in {
        "approve",
        "reject",
        "request_information",
    }:
        raise DataValidationError(
            "human review decision must be 'approve', 'reject', or 'request_information'"
        )
    decision = response["decision"]
    information_requests = response.get("information_requests")
    if decision == "request_information":
        if (
            not isinstance(information_requests, list)
            or not information_requests
            or len(information_requests) > 10
            or any(
                not isinstance(item, str)
                or not item.strip()
                or len(item) > 500
                for item in information_requests
            )
        ):
            raise DataValidationError(
                "request_information requires 1 to 10 non-empty information_requests "
                "of at most 500 characters"
            )
    elif information_requests is not None:
        raise DataValidationError(
            "information_requests are only valid for request_information"
        )
    return {
        "status": (
            "information_requested"
            if decision == "request_information"
            else "reviewed"
        ),
        "review_required": False,
        "review_decision": decision,
        "information_requests": information_requests or [],
    }


def build_comparison_workflow(checkpointer: Any):
    graph = StateGraph(ComparisonState)
    graph.add_node("compare", compare_synthetic_offers)
    graph.add_node("human_review", review_comparison)
    graph.add_edge(START, "compare")
    graph.add_conditional_edges(
        "compare",
        route_comparison,
        {"human_review": "human_review", END: END},
    )
    graph.add_edge("human_review", END)
    return graph.compile(checkpointer=checkpointer)
