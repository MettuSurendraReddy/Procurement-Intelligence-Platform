import json
from pathlib import Path
from typing import Any

from .models import DataValidationError, Offer


def load_json(path: Path) -> Any:
    try:
        with path.open("r", encoding="utf-8") as file:
            return json.load(file)
    except json.JSONDecodeError as exc:
        raise DataValidationError(f"{path}: invalid JSON at line {exc.lineno}") from exc
    except OSError as exc:
        raise DataValidationError(f"Cannot read {path}: {exc}") from exc


def load_catalog(path: Path) -> tuple[bool, list[Offer]]:
    data = load_json(path)
    if not isinstance(data, dict):
        raise DataValidationError("catalog must be a JSON object")
    synthetic = data.get("synthetic")
    if not isinstance(synthetic, bool):
        raise DataValidationError("catalog.synthetic must be true or false")
    raw_offers = data.get("offers")
    if not isinstance(raw_offers, list):
        raise DataValidationError("catalog.offers must be a list")
    source_id = data.get("source_id", data.get("dataset_id", "local"))
    if not isinstance(source_id, str) or not source_id.strip():
        raise DataValidationError("catalog.source_id must be a non-empty string")
    offers = [Offer.from_dict(item, source_id=source_id.strip()) for item in raw_offers]
    offer_ids = [offer.offer_id for offer in offers]
    if len(offer_ids) != len(set(offer_ids)):
        raise DataValidationError("catalog contains duplicate offer_id values")
    return synthetic, offers
