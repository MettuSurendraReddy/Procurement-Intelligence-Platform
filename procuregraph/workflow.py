from pathlib import Path
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from .ingestion import load_active_offers
from .matching import find_matches
from .models import DataValidationError, Offer, Request


class ProcurementState(TypedDict, total=False):
    request: dict[str, Any]
    catalog_db: str
    request_id: str
    status: str
    error: str
    offers: list[dict[str, Any]]
    matches: list[dict[str, Any]]
    review_required: bool
    review_decision: str


def _offer_payload(offer: Offer) -> dict[str, Any]:
    return {
        "offer_id": offer.offer_id,
        "source_id": offer.source_id,
        "supplier": offer.supplier,
        "product_name": offer.product_name,
        "category": offer.category,
        "material": offer.material,
        "size": offer.size,
        "powder_free": offer.powder_free,
        "sterile": offer.sterile,
        "unit_price_eur": format(offer.unit_price_eur, "f"),
        "lead_time_days": offer.lead_time_days,
        "source": offer.source,
    }


def validate_request(state: ProcurementState) -> dict[str, Any]:
    try:
        request = Request.from_dict(state.get("request"))
    except DataValidationError as exc:
        return {"status": "invalid_request", "error": str(exc)}
    return {"request_id": request.request_id, "status": "validated"}


def route_request(state: ProcurementState) -> str:
    return "load_offers" if state.get("status") == "validated" else END


def load_offers(state: ProcurementState) -> dict[str, Any]:
    try:
        offers = load_active_offers(Path(state["catalog_db"]))
    except DataValidationError as exc:
        return {"status": "catalog_error", "error": str(exc)}
    return {"offers": [_offer_payload(offer) for offer in offers], "status": "catalog_loaded"}


def route_catalog(state: ProcurementState) -> str:
    return "match_offers" if state.get("status") == "catalog_loaded" else END


def match_offers(state: ProcurementState) -> dict[str, Any]:
    request = Request.from_dict(state["request"])
    offers = [
        Offer.from_dict(raw, source_id=raw["source_id"])
        for raw in state.get("offers", [])
    ]
    result = find_matches(request, offers)
    if result.abstained:
        return {"matches": [], "status": "abstained", "review_required": False}
    return {
        "matches": [_offer_payload(offer) for offer in result.offers],
        "status": "pending_human_review",
        "review_required": True,
    }


def route_matches(state: ProcurementState) -> str:
    return "human_review" if state.get("status") == "pending_human_review" else END


def human_review(state: ProcurementState) -> dict[str, Any]:
    response = interrupt(
        {
            "message": "Review the evidence-backed matches. This workflow will not place an order.",
            "request_id": state["request_id"],
            "matches": state["matches"],
        }
    )
    if not isinstance(response, dict) or response.get("decision") not in {"approve", "reject"}:
        raise DataValidationError("human review decision must be 'approve' or 'reject'")
    return {
        "status": "reviewed",
        "review_required": False,
        "review_decision": response["decision"],
    }


def build_workflow(checkpointer: Any):
    graph = StateGraph(ProcurementState)
    graph.add_node("validate_request", validate_request)
    graph.add_node("load_offers", load_offers)
    graph.add_node("match_offers", match_offers)
    graph.add_node("human_review", human_review)
    graph.add_edge(START, "validate_request")
    graph.add_conditional_edges(
        "validate_request",
        route_request,
        {"load_offers": "load_offers", END: END},
    )
    graph.add_conditional_edges(
        "load_offers",
        route_catalog,
        {"match_offers": "match_offers", END: END},
    )
    graph.add_conditional_edges(
        "match_offers",
        route_matches,
        {"human_review": "human_review", END: END},
    )
    graph.add_edge("human_review", END)
    return graph.compile(checkpointer=checkpointer)
