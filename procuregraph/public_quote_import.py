import json
import os
import re
from copy import deepcopy
from datetime import date
from pathlib import Path
from typing import Any
from uuid import uuid4

from .catalog import load_json
from .comparison import compare_public_offers
from .models import DataValidationError


QUOTE_CLAIMS = {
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


def import_public_quote(
    request: dict[str, Any],
    quote_update: Any,
    *,
    catalog_file: Path,
) -> dict[str, Any]:
    update = _validate_quote_update(quote_update)
    catalog = load_json(catalog_file)
    if not isinstance(catalog, dict) or not isinstance(catalog.get("offers"), list):
        raise DataValidationError("public catalog must contain an offers list")

    offer = next(
        (
            item
            for item in catalog["offers"]
            if isinstance(item, dict) and item.get("offer_id") == update["offer_id"]
        ),
        None,
    )
    if offer is None:
        raise DataValidationError(
            f"offer {update['offer_id']!r} is not in this catalog; "
            "quote import only refreshes existing offers"
        )
    if offer.get("supplier") != update["supplier"]:
        raise DataValidationError(
            "quote supplier must match the selected catalog offer"
        )

    reference = f"user-provided:{update['quote_reference']}"
    correspondence = catalog.get("correspondence")
    if not isinstance(correspondence, list):
        raise DataValidationError("catalog.correspondence must be a list")
    if any(
        isinstance(item, dict) and item.get("reference") == reference
        for item in correspondence
    ):
        raise DataValidationError(f"quote reference {reference!r} already exists")

    updated_catalog = deepcopy(catalog)
    updated_offer = next(
        item
        for item in updated_catalog["offers"]
        if item.get("offer_id") == update["offer_id"]
    )
    claims = updated_offer.get("claims")
    if not isinstance(claims, dict):
        raise DataValidationError("selected offer claims must be an object")
    for field in QUOTE_CLAIMS:
        claims.pop(field, None)
    for field, value in update["claims"].items():
        claims[field] = {"value": value, "evidence": reference}

    correspondence_record = {
        "reference": reference,
        "received_at": update["received_at"],
        "description": (
            "Supplier quotation imported from a user-provided local quote "
            "record; contents not independently verified."
        ),
        "verification_status": "user-provided_unverified",
    }
    if update.get("validity_days") is not None:
        correspondence_record["validity_days"] = update["validity_days"]
    updated_catalog["correspondence"].append(correspondence_record)
    source = updated_catalog.get("source")
    if not isinstance(source, dict):
        raise DataValidationError("catalog.source must be an object")
    old_version = source.get("version")
    new_version = _next_snapshot_version(old_version)
    source["version"] = new_version
    notes = source.get("observation_notes", "")
    if not isinstance(notes, str):
        raise DataValidationError("catalog.source.observation_notes must be a string")
    source["observation_notes"] = (
        f"{notes.rstrip()} Imported a user-provided {update['supplier']} quote "
        f"received {update['received_at']}; quote claims remain unverified."
    ).strip()

    compare_public_offers(request, updated_catalog)

    archive_file = catalog_file.parent / "history" / (
        f"{catalog_file.stem}.{old_version}.json"
    )
    if archive_file.exists():
        if load_json(archive_file) != catalog:
            raise DataValidationError(
                f"snapshot archive already exists with different contents: {archive_file}"
            )
    else:
        _write_json(archive_file, catalog)
    _write_json(catalog_file, updated_catalog)

    return {
        "offer_id": update["offer_id"],
        "supplier": update["supplier"],
        "quote_reference": reference,
        "source_snapshot_version": new_version,
        "claims_imported": sorted(update["claims"]),
        "catalog_file": str(catalog_file),
        "archived_snapshot": str(archive_file),
        "message_sent": False,
        "order_placed": False,
    }


def _validate_quote_update(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise DataValidationError("quote update must be a JSON object")
    required_keys = {
        "offer_id",
        "supplier",
        "received_at",
        "quote_reference",
        "claims",
    }
    allowed_keys = required_keys | {"validity_days"}
    if not required_keys.issubset(value) or set(value) - allowed_keys:
        raise DataValidationError(
            "quote update must contain exactly: "
            + ", ".join(sorted(allowed_keys))
        )
    for field in ("offer_id", "supplier", "quote_reference"):
        if not isinstance(value[field], str) or not value[field].strip():
            raise DataValidationError(f"quote update.{field} must be non-empty text")
    try:
        date.fromisoformat(value["received_at"])
    except (TypeError, ValueError) as exc:
        raise DataValidationError(
            "quote update.received_at must be an ISO date"
        ) from exc
    validity_days = value.get("validity_days")
    if validity_days is not None and (
        isinstance(validity_days, bool)
        or not isinstance(validity_days, int)
        or validity_days <= 0
    ):
        raise DataValidationError(
            "quote update.validity_days must be a positive integer"
        )
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", value["quote_reference"]):
        raise DataValidationError(
            "quote update.quote_reference must use 1-80 letters, numbers, dots, "
            "underscores, or hyphens"
        )
    claims = value["claims"]
    if not isinstance(claims, dict) or not claims:
        raise DataValidationError("quote update.claims must be a non-empty object")
    unsupported = set(claims) - QUOTE_CLAIMS
    if unsupported:
        raise DataValidationError(
            f"unsupported quote claim(s): {', '.join(sorted(unsupported))}"
        )
    if any(item is None for item in claims.values()):
        raise DataValidationError(
            "omit unknown quote claims; null values are not accepted"
        )
    return value


def _next_snapshot_version(value: Any) -> str:
    if not isinstance(value, str):
        raise DataValidationError("catalog.source.version must be text")
    match = re.fullmatch(r"(.+-v)(\d+)", value)
    if not match:
        raise DataValidationError(
            "catalog.source.version must end with a version such as '-v1'"
        )
    return f"{match.group(1)}{int(match.group(2)) + 1}"


def _write_json(path: Path, value: Any) -> None:
    temporary_path = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with temporary_path.open("x", encoding="utf-8") as file:
            json.dump(value, file, indent=2, ensure_ascii=False)
            file.write("\n")
        os.replace(temporary_path, path)
    except OSError as exc:
        raise DataValidationError(f"Cannot save catalog file {path}: {exc}") from exc
    finally:
        if temporary_path.exists():
            temporary_path.unlink()
