from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any


class DataValidationError(ValueError):
    """Raised when input data does not satisfy the project's data contract."""


def _required_text(data: dict[str, Any], key: str, context: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise DataValidationError(f"{context}.{key} must be a non-empty string")
    return value.strip()


def _required_bool(data: dict[str, Any], key: str, context: str) -> bool:
    value = data.get(key)
    if not isinstance(value, bool):
        raise DataValidationError(f"{context}.{key} must be true or false")
    return value


def _price(value: Any, context: str, *, optional: bool = False) -> Decimal | None:
    if value is None and optional:
        return None
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise DataValidationError(f"{context} must be a non-negative number")
    try:
        result = Decimal(str(value))
    except InvalidOperation as exc:
        raise DataValidationError(f"{context} must be a non-negative number") from exc
    if not result.is_finite() or result < 0:
        raise DataValidationError(f"{context} must be a finite, non-negative number")
    return result


@dataclass(frozen=True)
class Request:
    request_id: str
    category: str
    material: str
    size: str
    powder_free: bool
    sterile: bool
    max_unit_price_eur: Decimal | None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Request":
        context = "request"
        if not isinstance(data, dict):
            raise DataValidationError(f"{context} must be an object")
        return cls(
            request_id=_required_text(data, "request_id", context),
            category=_required_text(data, "category", context),
            material=_required_text(data, "material", context),
            size=_required_text(data, "size", context),
            powder_free=_required_bool(data, "powder_free", context),
            sterile=_required_bool(data, "sterile", context),
            max_unit_price_eur=_price(
                data.get("max_unit_price_eur"),
                f"{context}.max_unit_price_eur",
                optional=True,
            ),
        )


@dataclass(frozen=True)
class Offer:
    offer_id: str
    supplier: str
    product_name: str
    category: str
    material: str
    size: str
    powder_free: bool
    sterile: bool
    unit_price_eur: Decimal
    lead_time_days: int
    source: str
    source_id: str = "local"

    @classmethod
    def from_dict(cls, data: dict[str, Any], source_id: str = "local") -> "Offer":
        context = "offer"
        if not isinstance(data, dict):
            raise DataValidationError(f"{context} must be an object")
        lead_time = data.get("lead_time_days")
        if isinstance(lead_time, bool) or not isinstance(lead_time, int) or lead_time < 0:
            raise DataValidationError(f"{context}.lead_time_days must be a non-negative integer")
        price = _price(data.get("unit_price_eur"), f"{context}.unit_price_eur")
        return cls(
            offer_id=_required_text(data, "offer_id", context),
            supplier=_required_text(data, "supplier", context),
            product_name=_required_text(data, "product_name", context),
            category=_required_text(data, "category", context),
            material=_required_text(data, "material", context),
            size=_required_text(data, "size", context),
            powder_free=_required_bool(data, "powder_free", context),
            sterile=_required_bool(data, "sterile", context),
            unit_price_eur=price,
            lead_time_days=lead_time,
            source=_required_text(data, "source", context),
            source_id=source_id,
        )
