import json
import os
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

from .comparison import compare_public_offers
from .models import DataValidationError


_QUOTE_CLAIM_FIELDS = {
    "available_packs",
    "available_packs_by_size",
    "bulk_discount_percent",
    "complete_delivery_working_days",
    "dispatch_working_days_by_size",
    "gross_price_per_pack_eur",
    "lead_time_days",
    "list_gross_price_per_pack_eur",
    "partial_delivery_available",
    "price_per_pack_eur",
    "quoted_net_subtotal_eur",
    "quoted_total_eur",
    "shipping_eur",
    "tax_eur",
    "vat_rate_percent",
}


def record_public_review(
    request: dict[str, Any],
    catalog: dict[str, Any],
    *,
    offer_id: str,
    decision: str,
    reviews_file: Path,
    information_requests: list[str] | None = None,
) -> dict[str, Any]:
    if decision not in {"approve", "reject", "request_information"}:
        raise DataValidationError(
            "decision must be 'approve', 'reject', or 'request_information'"
        )
    if not isinstance(offer_id, str) or not offer_id.strip():
        raise DataValidationError("offer_id must be a non-empty string")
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
                "request_information requires 1 to 10 non-empty information requests "
                "of at most 500 characters"
            )
    elif information_requests is not None:
        raise DataValidationError(
            "information requests are only valid for request_information"
        )

    report = compare_public_offers(request, catalog)
    offer = next(
        (item for item in report["offers"] if item["offer_id"] == offer_id),
        None,
    )
    if offer is None:
        raise DataValidationError(f"offer {offer_id!r} is not in this public comparison")
    if decision == "approve" and offer["decision"] != "eligible":
        raise DataValidationError("only an eligible offer can be approved")
    if decision == "request_information" and offer["decision"] != "needs_information":
        raise DataValidationError(
            "request_information is only valid for an offer marked needs_information"
        )

    record = {
        "review_id": str(uuid4()),
        "recorded_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "request_id": report["request_id"],
        "source_snapshot_version": report["source_snapshot"]["version"],
        "offer_id": offer["offer_id"],
        "supplier": offer["supplier"],
        "comparison_decision": offer["decision"],
        "decision": decision,
        "information_requests": information_requests or [],
        "communication_status": "not_sent",
        "order_status": "not_placed",
    }

    if reviews_file.exists():
        reviews = _load_reviews(reviews_file)
    else:
        reviews = {"schema_version": 1, "reviews": []}
    reviews["reviews"].append(record)
    _write_reviews(reviews_file, reviews)
    return record


def public_review_status(
    request: dict[str, Any],
    catalog: dict[str, Any],
    *,
    reviews_file: Path,
    today: date | None = None,
) -> dict[str, Any]:
    report = compare_public_offers(request, catalog)
    as_of = today or date.today()
    review_data = (
        _load_reviews(reviews_file)
        if reviews_file.exists()
        else {"schema_version": 1, "reviews": []}
    )
    raw_offers = {
        offer["offer_id"]: offer
        for offer in catalog["offers"]
    }
    correspondence = {
        item["reference"]: item
        for item in report["source_snapshot"]["correspondence"]
    }
    latest_reviews: dict[str, dict[str, Any]] = {}
    for review in review_data["reviews"]:
        if review.get("request_id") == report["request_id"]:
            offer_id = review.get("offer_id")
            if isinstance(offer_id, str) and offer_id:
                latest_reviews[offer_id] = review

    ranked_ids = set(report["eligible_ranked_offer_ids"])
    offers = []
    for offer in report["offers"]:
        review = latest_reviews.get(offer["offer_id"])
        availability = next(
            (
                item.get("actual")
                for item in offer["criteria"]
                if item["requirement"] == "Quantity available by size"
            ),
            None,
        )
        quote_arithmetic = next(
            (
                item
                for item in offer["criteria"]
                if item["requirement"] == "Quote arithmetic"
            ),
            None,
        )
        quote_validity = _quote_validity(
            raw_offers[offer["offer_id"]],
            correspondence,
            as_of,
        )
        freshness = (
            "not_reviewed"
            if review is None
            else (
                "current"
                if review.get("source_snapshot_version")
                == report["source_snapshot"]["version"]
                else "stale"
            )
        )
        offers.append(
            {
                "offer_id": offer["offer_id"],
                "supplier": offer["supplier"],
                "product_name": offer["product_name"],
                "comparison_decision": offer["decision"],
                "eligible_ranked": offer["offer_id"] in ranked_ids,
                "packs_needed_by_size": offer["packs_needed_by_size"],
                "available_packs_by_size": availability,
                "product_subtotal_eur": offer["product_subtotal_eur"],
                "quoted_total_eur": offer["quoted_total_eur"],
                "total_cost_eur": offer["total_cost_eur"],
                "quote_arithmetic_status": offer["quote_arithmetic_status"],
                "quote_arithmetic": quote_arithmetic,
                **quote_validity,
                "dispatch_working_days_by_size": offer[
                    "dispatch_working_days_by_size"
                ],
                "complete_delivery_working_days": offer[
                    "complete_delivery_working_days"
                ],
                "human_decision": review.get("decision") if review else None,
                "review_freshness": freshness,
                "review_recorded_at": review.get("recorded_at") if review else None,
                "information_requests": (
                    review.get("information_requests", []) if review else []
                ),
                "communication_status": (
                    review.get("communication_status", "unknown")
                    if review
                    else None
                ),
                "order_status": review.get("order_status", "unknown") if review else None,
                "evidence": _collect_evidence(offer["criteria"]),
            }
        )
    return {
        "request_id": report["request_id"],
        "synthetic_data": report["synthetic_data"],
        "source_snapshot_version": report["source_snapshot"]["version"],
        "offers": offers,
    }


def _quote_validity(
    offer: dict[str, Any],
    correspondence: dict[str, dict[str, Any]],
    today: date,
) -> dict[str, Any]:
    references = set()
    for field in _QUOTE_CLAIM_FIELDS:
        claim = offer["claims"].get(field)
        if not isinstance(claim, dict):
            continue
        evidence = claim.get("evidence")
        items = [evidence] if isinstance(evidence, str) else evidence or []
        references.update(
            item
            for item in items
            if isinstance(item, str) and item.startswith("user-provided:")
        )
    dated_quotes = [
        item
        for item in correspondence.values()
        if item["reference"] in references
        and item.get("validity_days") is not None
    ]
    if not dated_quotes:
        return {
            "quote_validity_status": "unknown",
            "quote_valid_through_date": None,
            "quote_days_remaining": None,
            "quote_validity_days": None,
            "quote_received_at": None,
        }

    quote = max(
        enumerate(dated_quotes),
        key=lambda indexed_quote: (
            indexed_quote[1]["received_at"],
            indexed_quote[0],
        ),
    )[1]
    received_at = date.fromisoformat(quote["received_at"])
    validity_days = quote["validity_days"]
    valid_through = received_at + timedelta(days=validity_days)
    return {
        "quote_validity_status": "valid" if today <= valid_through else "expired",
        "quote_valid_through_date": valid_through.isoformat(),
        "quote_days_remaining": max(0, (valid_through - today).days),
        "quote_validity_days": validity_days,
        "quote_received_at": quote["received_at"],
    }


def _collect_evidence(criteria: list[dict[str, Any]]) -> list[dict[str, str]]:
    evidence = []
    seen = set()
    for criterion in criteria:
        for item in criterion["evidence"]:
            reference = item["reference"]
            if reference in seen:
                continue
            seen.add(reference)
            entry = {
                "requirement": criterion["requirement"],
                "reference": reference,
            }
            if "url" in item:
                entry["url"] = item["url"]
            evidence.append(entry)
    return evidence


def _load_reviews(path: Path) -> dict[str, Any]:
    try:
        with path.open("r", encoding="utf-8") as file:
            data = json.load(file)
    except json.JSONDecodeError as exc:
        raise DataValidationError(
            f"{path}: invalid review JSON at line {exc.lineno}"
        ) from exc
    except OSError as exc:
        raise DataValidationError(f"Cannot read review file {path}: {exc}") from exc
    if (
        not isinstance(data, dict)
        or data.get("schema_version") != 1
        or not isinstance(data.get("reviews"), list)
        or any(not isinstance(item, dict) for item in data["reviews"])
    ):
        raise DataValidationError(
            f"{path}: review file must have schema_version 1 and a reviews list"
        )
    return data


def _write_reviews(path: Path, reviews: dict[str, Any]) -> None:
    temporary_path = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with temporary_path.open("x", encoding="utf-8") as file:
            json.dump(reviews, file, indent=2, ensure_ascii=False)
            file.write("\n")
        os.replace(temporary_path, path)
    except OSError as exc:
        raise DataValidationError(f"Cannot save review file {path}: {exc}") from exc
    finally:
        if temporary_path.exists():
            temporary_path.unlink()
