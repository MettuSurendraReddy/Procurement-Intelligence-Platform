from decimal import Decimal, InvalidOperation
from datetime import date
from typing import Any
from urllib.parse import urlsplit

from .models import DataValidationError


def _object(value: Any, context: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise DataValidationError(f"{context} must be an object")
    return value


def _text(value: Any, context: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise DataValidationError(f"{context} must be a non-empty string")
    return value.strip()


def _request_text(value: Any, context: str) -> str:
    text = _text(value, context)
    if text.casefold() in {"string", "placeholder", "your value", "todo", "tbd"}:
        raise DataValidationError(f"{context} must be a real value, not a placeholder")
    return text


def _positive_int(value: Any, context: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise DataValidationError(f"{context} must be a positive integer")
    return value


def _claim(
    claims: dict[str, Any],
    field: str,
    context: str,
) -> tuple[Any, str | list[str] | None]:
    raw = claims.get(field)
    if raw is None:
        return None, None
    data = _object(raw, f"{context}.{field}")
    value = data.get("value")
    if value is None:
        return None, None
    raw_evidence = data.get("evidence")
    if isinstance(raw_evidence, str):
        evidence: str | list[str] = _text(
            raw_evidence,
            f"{context}.{field}.evidence",
        )
    elif isinstance(raw_evidence, list) and raw_evidence:
        evidence = [
            _text(item, f"{context}.{field}.evidence[]")
            for item in raw_evidence
        ]
    else:
        raise DataValidationError(
            f"{context}.{field}.evidence must be a non-empty string or list"
        )
    return value, evidence


def _criterion(
    name: str,
    status: str,
    expected: Any,
    actual: Any,
    evidence: list[dict[str, str]],
) -> dict[str, Any]:
    return {
        "requirement": name,
        "status": status,
        "expected": expected,
        "actual": actual,
        "evidence": evidence,
    }


def _evidence(
    field: str,
    reference: str | list[str] | None,
) -> list[dict[str, str]]:
    if reference is None:
        return []
    references = [reference] if isinstance(reference, str) else reference
    result = []
    for item_reference in references:
        item = {"field": field, "reference": item_reference}
        try:
            parsed = urlsplit(item_reference)
            if (
                parsed.scheme in {"http", "https"}
                and parsed.hostname
                and parsed.username is None
                and parsed.password is None
            ):
                item["url"] = item_reference
        except ValueError:
            pass
        result.append(item)
    return result


def _combine_references(
    *references: str | list[str] | None,
) -> list[str] | None:
    combined = []
    seen = set()
    for reference in references:
        items = [reference] if isinstance(reference, str) else reference or []
        for item in items:
            if item not in seen:
                combined.append(item)
                seen.add(item)
    return combined or None


def _integer_map_claim(
    claims: dict[str, Any],
    field: str,
    context: str,
) -> tuple[dict[str, int] | None, str | None]:
    value, reference = _claim(claims, field, context)
    if value is None:
        return None, None
    if not isinstance(value, dict) or not value:
        raise DataValidationError(
            f"{context}.{field}.value must be a non-empty object of non-negative integers"
        )
    normalized: dict[str, int] = {}
    for key, quantity in value.items():
        if not isinstance(key, str) or not key.strip():
            raise DataValidationError(
                f"{context}.{field}.value keys must be non-empty strings"
            )
        if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity < 0:
            raise DataValidationError(
                f"{context}.{field}.value entries must be non-negative integers"
            )
        normalized[key.strip()] = quantity
    return normalized, reference


def _boolean_claim(
    claims: dict[str, Any],
    field: str,
    expected: bool,
    context: str,
) -> tuple[str, Any, list[dict[str, str]]]:
    value, reference = _claim(claims, field, context)
    if value is None:
        return "unknown", None, []
    if not isinstance(value, bool):
        raise DataValidationError(f"{context}.{field}.value must be true or false")
    return (
        "met" if value is expected else "failed",
        value,
        _evidence(field, reference),
    )


def _decimal_claim(
    claims: dict[str, Any],
    field: str,
    context: str,
) -> tuple[Decimal | None, str | list[str] | None]:
    value, reference = _claim(claims, field, context)
    if value is None:
        return None, None
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise DataValidationError(f"{context}.{field}.value must be a finite number")
    try:
        result = Decimal(str(value))
    except InvalidOperation as exc:
        raise DataValidationError(
            f"{context}.{field}.value must be a finite number"
        ) from exc
    if not result.is_finite() or result < 0:
        raise DataValidationError(
            f"{context}.{field}.value must be a finite non-negative number"
        )
    return result, reference


def _integer_claim(
    claims: dict[str, Any],
    field: str,
    context: str,
) -> tuple[int | None, str | list[str] | None]:
    value, reference = _claim(claims, field, context)
    if value is None:
        return None, None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise DataValidationError(
            f"{context}.{field}.value must be a non-negative integer"
        )
    return value, reference


def _string_list_claim(
    claims: dict[str, Any],
    field: str,
    context: str,
) -> tuple[list[str] | None, str | list[str] | None]:
    value, reference = _claim(claims, field, context)
    if value is None:
        return None, None
    if not isinstance(value, list) or not all(
        isinstance(item, str) and item.strip() for item in value
    ):
        raise DataValidationError(
            f"{context}.{field}.value must be a list of non-empty strings"
        )
    return [item.strip() for item in value], reference


def _aql_claim(
    claims: dict[str, Any],
    context: str,
) -> tuple[Decimal | None, str | None, str | list[str] | None]:
    raw = claims.get("aql")
    if raw is None:
        return None, None, None
    value, reference = _decimal_claim(claims, "aql", context)
    data = _object(raw, f"{context}.aql")
    operator = data.get("operator")
    if operator is not None and (
        not isinstance(operator, str) or operator not in {"<", "<="}
    ):
        raise DataValidationError(
            f"{context}.aql.operator must be '<' or '<='"
        )
    return value, operator, reference


def _compare_offer(request: dict[str, Any], raw_offer: Any) -> dict[str, Any]:
    context = "offer"
    offer = _object(raw_offer, context)
    offer_id = _text(offer.get("offer_id"), f"{context}.offer_id")
    supplier = _text(offer.get("supplier"), f"{context}.supplier")
    product_name = _text(offer.get("product_name"), f"{context}.product_name")
    claims = _object(offer.get("claims"), f"{context}.claims")
    criteria: list[dict[str, Any]] = []

    sizes, sizes_ref = _string_list_claim(claims, "sizes", context)
    required_sizes = request["required_sizes"]
    if sizes is None:
        criteria.append(
            _criterion("Sizes", "unknown", required_sizes, None, [])
        )
    else:
        missing_sizes = [
            size
            for size in required_sizes
            if size.casefold() not in {item.casefold() for item in sizes}
        ]
        criteria.append(
            _criterion(
                "Sizes",
                "failed" if missing_sizes else "met",
                required_sizes,
                sizes,
                _evidence("sizes", sizes_ref),
            )
        )

    material, material_ref = _claim(claims, "material", context)
    if material is None:
        criteria.append(
            _criterion("Material", "unknown", request["material"], None, [])
        )
    else:
        material = _text(material, f"{context}.material.value")
        criteria.append(
            _criterion(
                "Material",
                "met"
                if material.casefold() == request["material"].casefold()
                else "failed",
                request["material"],
                material,
                _evidence("material", material_ref),
            )
        )

    for field, name in (
        ("latex_free", "Latex-free"),
        ("powder_free", "Powder-free"),
        ("medical_grade", "Medical grade"),
    ):
        status, actual, evidence = _boolean_claim(
            claims, field, True, context
        )
        criteria.append(_criterion(name, status, True, actual, evidence))

    standards, standards_ref = _string_list_claim(claims, "standards", context)
    required_standards = request["required_standards"]
    if standards is None:
        criteria.append(
            _criterion("Standards", "unknown", required_standards, None, [])
        )
    else:
        normalized_standards = {item.casefold() for item in standards}
        missing_standards = [
            item
            for item in required_standards
            if item.casefold() not in normalized_standards
        ]
        criteria.append(
            _criterion(
                "Standards",
                "failed" if missing_standards else "met",
                required_standards,
                standards,
                _evidence("standards", standards_ref),
            )
        )

    aql, aql_operator, aql_ref = _aql_claim(claims, context)
    if aql is None:
        criteria.append(
            _criterion(
                "AQL quality limit",
                "unknown",
                f"<= {request['max_aql']}",
                None,
                [],
            )
        )
    else:
        criteria.append(
            _criterion(
                "AQL quality limit",
                "met"
                if aql <= request["max_aql"]
                else "unknown"
                if aql_operator == "<"
                else "failed",
                f"<= {request['max_aql']}",
                (
                    f"< {format(aql, 'f')}"
                    if aql_operator == "<"
                    else format(aql, "f")
                ),
                _evidence("aql", aql_ref),
            )
        )

    pack_size, pack_size_ref = _integer_claim(
        claims, "gloves_per_pack", context
    )
    price, price_ref = _decimal_claim(claims, "price_per_pack_eur", context)
    gross_price, gross_price_ref = _decimal_claim(
        claims,
        "gross_price_per_pack_eur",
        context,
    )
    vat_rate, vat_rate_ref = _decimal_claim(
        claims,
        "vat_rate_percent",
        context,
    )
    if vat_rate is not None and vat_rate > 100:
        raise DataValidationError(
            f"{context}.vat_rate_percent.value must not exceed 100"
        )
    if price is None and gross_price is not None and vat_rate is not None:
        price = gross_price / (Decimal(1) + vat_rate / Decimal(100))
        price_ref = _combine_references(gross_price_ref, vat_rate_ref)
    if (
        price is not None
        and gross_price is not None
        and gross_price < price
    ):
        raise DataValidationError(
            f"{context}.gross_price_per_pack_eur.value must be at least "
            "price_per_pack_eur.value"
        )
    unit_price_per_100 = None
    packs_needed = None
    packs_needed_by_size = None
    if pack_size is not None and pack_size == 0:
        raise DataValidationError(
            f"{context}.gloves_per_pack.value must be a positive integer"
        )
    if pack_size is not None:
        if request["required_quantities_by_size"] is not None:
            packs_needed_by_size = {
                size: (quantity + pack_size - 1) // pack_size
                for size, quantity in request["required_quantities_by_size"].items()
            }
            packs_needed = sum(packs_needed_by_size.values())
        else:
            packs_needed = (
                request["required_gloves"] + pack_size - 1
            ) // pack_size
    if pack_size is not None and price is not None:
        unit_price_per_100 = price * Decimal(100) / Decimal(pack_size)
        criteria.append(
            _criterion(
                "Comparable price",
                "met",
                "price per 100 gloves",
                format(unit_price_per_100.quantize(Decimal("0.01")), "f"),
                _evidence("price_per_pack_eur", price_ref)
                + _evidence("gloves_per_pack", pack_size_ref),
            )
        )
    else:
        criteria.append(
            _criterion(
                "Comparable price",
                "unknown",
                "price per 100 gloves",
                None,
                _evidence("price_per_pack_eur", price_ref)
                + _evidence("gloves_per_pack", pack_size_ref),
            )
        )

    minimum_order, minimum_ref = _integer_claim(
        claims, "minimum_order_packs", context
    )
    if packs_needed is None or minimum_order is None:
        criteria.append(
            _criterion(
                "Minimum order",
                "unknown",
                f"no more than the {packs_needed or 'unknown'} packs needed",
                minimum_order,
                _evidence("minimum_order_packs", minimum_ref),
            )
        )
    else:
        criteria.append(
            _criterion(
                "Minimum order",
                "met" if minimum_order <= packs_needed else "failed",
                f"Minimum order <= {packs_needed} packs required",
                f"{minimum_order} packs minimum",
                _evidence("minimum_order_packs", minimum_ref),
            )
        )

    if request["required_quantities_by_size"] is not None:
        available_by_size, availability_ref = _integer_map_claim(
            claims, "available_packs_by_size", context
        )
        required_by_size = request["required_quantities_by_size"]
        if pack_size is None or available_by_size is None:
            criteria.append(
                _criterion(
                    "Quantity available by size",
                    "unknown",
                    packs_needed_by_size,
                    available_by_size,
                    _evidence("gloves_per_pack", pack_size_ref)
                    + _evidence("available_packs_by_size", availability_ref),
                )
            )
        else:
            normalized_availability = {
                size.casefold(): quantity
                for size, quantity in available_by_size.items()
            }
            actual_by_size = {
                size: normalized_availability.get(size.casefold())
                for size in required_by_size
            }
            missing_sizes = [
                size for size, quantity in actual_by_size.items()
                if quantity is None
            ]
            insufficient_sizes = [
                size
                for size, needed in packs_needed_by_size.items()
                if actual_by_size[size] is not None
                and actual_by_size[size] < needed
            ]
            availability_status = (
                "failed"
                if insufficient_sizes
                else "unknown"
                if missing_sizes
                else "met"
            )
            criteria.append(
                _criterion(
                    "Quantity available by size",
                    availability_status,
                    packs_needed_by_size,
                    actual_by_size,
                    _evidence("gloves_per_pack", pack_size_ref)
                    + _evidence("available_packs_by_size", availability_ref),
                )
            )
    else:
        available_packs, availability_ref = _integer_claim(
            claims, "available_packs", context
        )
        if pack_size is None or available_packs is None:
            criteria.append(
                _criterion(
                    "Quantity available",
                    "unknown",
                    f">= {request['required_gloves']} gloves",
                    None,
                    _evidence("gloves_per_pack", pack_size_ref)
                    + _evidence("available_packs", availability_ref),
                )
            )
        else:
            available_gloves = available_packs * pack_size
            criteria.append(
                _criterion(
                    "Quantity available",
                    "met"
                    if available_gloves >= request["required_gloves"]
                    else "failed",
                    f">= {request['required_gloves']} gloves",
                    available_gloves,
                    _evidence("gloves_per_pack", pack_size_ref)
                    + _evidence("available_packs", availability_ref),
                )
            )

    product_subtotal = (
        price * packs_needed
        if price is not None and packs_needed is not None
        else None
    )
    shipping, shipping_ref = _decimal_claim(claims, "shipping_eur", context)
    tax, tax_ref = _decimal_claim(claims, "tax_eur", context)
    tax_basis = "source_claim"
    product_tax_estimate = None
    product_tax_estimate_ref = None
    if (
        price is not None
        and gross_price is not None
        and packs_needed is not None
    ):
        product_tax_estimate = (gross_price - price) * packs_needed
        product_tax_estimate_ref = _combine_references(
            gross_price_ref,
            price_ref,
        )
        if tax is None and shipping == 0:
            tax = product_tax_estimate
            tax_ref = product_tax_estimate_ref
            tax_basis = "displayed_gross_minus_net_pack_price"

    quoted_net_subtotal, quoted_net_ref = _decimal_claim(
        claims,
        "quoted_net_subtotal_eur",
        context,
    )
    quoted_total, quoted_total_ref = _decimal_claim(
        claims,
        "quoted_total_eur",
        context,
    )
    quote_arithmetic_status = None
    if quoted_net_subtotal is not None or quoted_total is not None:
        calculated_total = (
            product_subtotal + shipping + tax
            if product_subtotal is not None
            and shipping is not None
            and tax is not None
            else None
        )
        checks = []
        if quoted_net_subtotal is not None:
            checks.append(
                product_subtotal is not None
                and abs(product_subtotal - quoted_net_subtotal)
                <= Decimal("0.01")
            )
        if quoted_total is not None:
            checks.append(
                calculated_total is not None
                and abs(calculated_total - quoted_total) <= Decimal("0.01")
            )
        quote_arithmetic_status = "met" if checks and all(checks) else "unknown"
        criteria.append(
            _criterion(
                "Quote arithmetic",
                quote_arithmetic_status,
                "quoted and calculated totals agree within €0.01",
                {
                    "calculated_net_subtotal_eur": (
                        format(product_subtotal.quantize(Decimal("0.01")), "f")
                        if product_subtotal is not None
                        else None
                    ),
                    "quoted_net_subtotal_eur": (
                        format(
                            quoted_net_subtotal.quantize(Decimal("0.01")),
                            "f",
                        )
                        if quoted_net_subtotal is not None
                        else None
                    ),
                    "calculated_total_eur": (
                        format(calculated_total.quantize(Decimal("0.01")), "f")
                        if calculated_total is not None
                        else None
                    ),
                    "quoted_total_eur": (
                        format(quoted_total.quantize(Decimal("0.01")), "f")
                        if quoted_total is not None
                        else None
                    ),
                },
                _evidence(
                    "quote_arithmetic",
                    _combine_references(
                        price_ref,
                        tax_ref,
                        shipping_ref,
                        quoted_net_ref,
                        quoted_total_ref,
                    ),
                ),
            )
        )

    landed_cost_status = (
        "known"
        if (
            product_subtotal is not None
            and shipping is not None
            and tax is not None
            and quote_arithmetic_status != "unknown"
        )
        else "unknown"
    )
    landed_total = (
        product_subtotal + shipping + tax
        if landed_cost_status == "known"
        else None
    )
    product_total_including_tax_estimate = (
        product_subtotal + product_tax_estimate
        if product_subtotal is not None and product_tax_estimate is not None
        else None
    )
    product_total_including_tax = (
        product_subtotal + tax
        if (
            product_subtotal is not None
            and tax is not None
            and shipping == 0
            and quote_arithmetic_status != "unknown"
        )
        else None
    )

    statuses = {item["status"] for item in criteria}
    if "failed" in statuses:
        decision = "ineligible"
    elif "unknown" in statuses:
        decision = "needs_information"
    else:
        decision = "eligible"

    lead_time, lead_time_ref = _integer_claim(
        claims, "lead_time_days", context
    )
    dispatch_by_size, dispatch_by_size_ref = _integer_map_claim(
        claims,
        "dispatch_working_days_by_size",
        context,
    )
    complete_delivery_days, complete_delivery_ref = _integer_claim(
        claims,
        "complete_delivery_working_days",
        context,
    )
    bulk_discount, bulk_discount_ref = _decimal_claim(
        claims,
        "bulk_discount_percent",
        context,
    )
    if bulk_discount is not None and bulk_discount > 100:
        raise DataValidationError(
            f"{context}.bulk_discount_percent.value must not exceed 100"
        )
    return {
        "offer_id": offer_id,
        "supplier": supplier,
        "product_name": product_name,
        "decision": decision,
        "packs_needed": packs_needed,
        "packs_needed_by_size": packs_needed_by_size,
        "price_per_100_gloves_eur": (
            format(unit_price_per_100.quantize(Decimal("0.01")), "f")
            if unit_price_per_100 is not None
            else None
        ),
        "net_price_per_pack_eur": (
            format(price.quantize(Decimal("0.0001")), "f")
            if price is not None
            else None
        ),
        "gross_price_per_pack_eur": (
            format(gross_price, "f")
            if gross_price is not None
            else None
        ),
        "vat_rate_percent": (
            format(vat_rate, "f")
            if vat_rate is not None
            else None
        ),
        "bulk_discount_percent": (
            format(bulk_discount, "f")
            if bulk_discount is not None
            else None
        ),
        "product_subtotal_eur": (
            format(product_subtotal.quantize(Decimal("0.01")), "f")
            if product_subtotal is not None
            else None
        ),
        "quoted_net_subtotal_eur": (
            format(quoted_net_subtotal.quantize(Decimal("0.01")), "f")
            if quoted_net_subtotal is not None
            else None
        ),
        "quoted_total_eur": (
            format(quoted_total.quantize(Decimal("0.01")), "f")
            if quoted_total is not None
            else None
        ),
        "quote_arithmetic_status": quote_arithmetic_status,
        "product_total_including_tax_estimate_eur": (
            format(
                product_total_including_tax_estimate.quantize(Decimal("0.01")),
                "f",
            )
            if product_total_including_tax_estimate is not None
            else None
        ),
        "product_total_including_tax_eur": (
            format(product_total_including_tax.quantize(Decimal("0.01")), "f")
            if product_total_including_tax is not None
            else None
        ),
        "shipping_eur": (
            format(shipping.quantize(Decimal("0.01")), "f")
            if shipping is not None
            else None
        ),
        "tax_eur": (
            format(tax.quantize(Decimal("0.01")), "f")
            if tax is not None
            else None
        ),
        "tax_basis": tax_basis if tax is not None else None,
        "product_tax_estimate_eur": (
            format(product_tax_estimate.quantize(Decimal("0.01")), "f")
            if product_tax_estimate is not None
            else None
        ),
        "landed_cost_status": landed_cost_status,
        "total_cost_eur": (
            format(landed_total.quantize(Decimal("0.01")), "f")
            if landed_total is not None
            else None
        ),
        "_product_subtotal_sort": (
            format(product_subtotal, "f")
            if product_subtotal is not None
            else None
        ),
        "_landed_cost_sort": (
            format(landed_total, "f")
            if landed_total is not None
            else None
        ),
        "shipping_evidence": _evidence("shipping_eur", shipping_ref),
        "tax_evidence": _evidence("tax_eur", tax_ref),
        "product_tax_estimate_evidence": _evidence(
            "product_tax_estimate_eur",
            product_tax_estimate_ref,
        ),
        "lead_time_days": lead_time,
        "lead_time_evidence": _evidence("lead_time_days", lead_time_ref),
        "dispatch_working_days_by_size": dispatch_by_size,
        "dispatch_working_days_by_size_evidence": _evidence(
            "dispatch_working_days_by_size",
            dispatch_by_size_ref,
        ),
        "complete_delivery_working_days": complete_delivery_days,
        "complete_delivery_working_days_evidence": _evidence(
            "complete_delivery_working_days",
            complete_delivery_ref,
        ),
        "bulk_discount_evidence": _evidence(
            "bulk_discount_percent",
            bulk_discount_ref,
        ),
        "criteria": criteria,
    }


def _compare_catalog(
    request_data: Any,
    catalog_data: Any,
    *,
    expected_synthetic: bool,
    source_snapshot: dict[str, Any] | None = None,
) -> dict[str, Any]:
    request = _object(request_data, "request")
    if (
        not isinstance(catalog_data, dict)
        or catalog_data.get("synthetic") is not expected_synthetic
    ):
        if expected_synthetic:
            message = (
                "comparison demo accepts only catalogs explicitly marked synthetic"
            )
        else:
            message = (
                "public comparison requires a catalog explicitly marked non-synthetic"
            )
        raise DataValidationError(message)

    request_id = _request_text(request.get("request_id"), "request.request_id")
    required_gloves = _positive_int(
        request.get("required_gloves"), "request.required_gloves"
    )
    sizes = request.get("required_sizes")
    if not isinstance(sizes, list) or not sizes or not all(
        isinstance(item, str) and item.strip() for item in sizes
    ):
        raise DataValidationError(
            "request.required_sizes must be a non-empty list of strings"
        )
    required_standards = request.get("required_standards")
    if not isinstance(required_standards, list) or not required_standards or not all(
        isinstance(item, str) and item.strip() for item in required_standards
    ):
        raise DataValidationError(
            "request.required_standards must be a non-empty list of strings"
        )
    material = _request_text(request.get("material"), "request.material")
    max_aql_value = request.get("max_aql")
    if isinstance(max_aql_value, bool) or not isinstance(
        max_aql_value, (str, int, float)
    ):
        raise DataValidationError("request.max_aql must be a finite non-negative number")
    try:
        max_aql = Decimal(str(max_aql_value))
    except InvalidOperation as exc:
        raise DataValidationError(
            "request.max_aql must be a finite non-negative number"
        ) from exc
    if not max_aql.is_finite() or max_aql <= 0:
        raise DataValidationError("request.max_aql must be a finite positive number")
    normalized_sizes = [
        _request_text(item, "request.required_sizes[]")
        for item in sizes
    ]
    size_keys = [item.casefold() for item in normalized_sizes]
    if len(size_keys) != len(set(size_keys)):
        raise DataValidationError("request.required_sizes must not contain duplicates")
    raw_quantities = request.get("required_quantities_by_size")
    normalized_quantities = None
    if raw_quantities is not None:
        if not isinstance(raw_quantities, dict) or not raw_quantities:
            raise DataValidationError(
                "request.required_quantities_by_size must be a non-empty object"
            )
        quantities_by_key: dict[str, int] = {}
        for size, quantity in raw_quantities.items():
            normalized_size = _request_text(
                size, "request.required_quantities_by_size size"
            )
            size_key = normalized_size.casefold()
            if size_key in quantities_by_key:
                raise DataValidationError(
                    "request.required_quantities_by_size must not contain duplicate sizes"
                )
            if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity <= 0:
                raise DataValidationError(
                    "request.required_quantities_by_size values must be positive integers"
                )
            quantities_by_key[size_key] = quantity
        if set(quantities_by_key) != set(size_keys):
            raise DataValidationError(
                "request.required_quantities_by_size must include exactly the required sizes"
            )
        if sum(quantities_by_key.values()) != required_gloves:
            raise DataValidationError(
                "request.required_quantities_by_size must sum to required_gloves"
            )
        normalized_quantities = {
            size: quantities_by_key[size.casefold()]
            for size in normalized_sizes
        }
    normalized_standards = [
        _request_text(item, "request.required_standards[]")
        for item in required_standards
    ]

    offers = catalog_data.get("offers")
    if not isinstance(offers, list) or not offers:
        raise DataValidationError("catalog.offers must be a non-empty list")
    normalized_request = {
        "required_gloves": required_gloves,
        "required_sizes": normalized_sizes,
        "required_quantities_by_size": normalized_quantities,
        "required_standards": normalized_standards,
        "material": material,
        "max_aql": max_aql,
    }
    results = [
        _compare_offer(normalized_request, offer)
        for offer in offers
    ]
    offer_ids = [item["offer_id"] for item in results]
    if len(offer_ids) != len(set(offer_ids)):
        raise DataValidationError("catalog contains duplicate offer_id values")

    eligible = [item for item in results if item["decision"] == "eligible"]
    rank_by_landed_cost = bool(eligible) and all(
        item["_landed_cost_sort"] is not None for item in eligible
    )
    ranking_basis = (
        "landed_cost_including_shipping_and_taxes"
        if rank_by_landed_cost
        else "product_subtotal_excluding_shipping_and_taxes"
    )
    ranked = sorted(
        eligible,
        key=lambda item: (
            Decimal(
                item["_landed_cost_sort"]
                if rank_by_landed_cost
                else item["_product_subtotal_sort"]
            ),
            item["lead_time_days"]
            if item["lead_time_days"] is not None
            else float("inf"),
            item["offer_id"].casefold(),
        ),
    )
    ranked_ids = [item["offer_id"] for item in ranked]
    for item in results:
        item.pop("_product_subtotal_sort")
        item.pop("_landed_cost_sort")
    return {
        "request_id": request_id,
        "required_gloves": required_gloves,
        "required_quantities_by_size": normalized_quantities,
        "synthetic_data": expected_synthetic,
        "source_snapshot": source_snapshot,
        "offers": results,
        "eligible_ranked_offer_ids": ranked_ids,
        "ranking_basis": ranking_basis,
        "disclaimer": catalog_data.get("disclaimer", ""),
    }


def compare_offers(request_data: Any, catalog_data: Any) -> dict[str, Any]:
    return _compare_catalog(
        request_data,
        catalog_data,
        expected_synthetic=True,
    )


def compare_public_offers(
    request_data: Any,
    catalog_data: Any,
) -> dict[str, Any]:
    if not isinstance(catalog_data, dict) or catalog_data.get("synthetic") is not False:
        raise DataValidationError(
            "public comparison requires a catalog explicitly marked non-synthetic"
        )
    if catalog_data.get("source_type") != "curated_public_snapshot":
        raise DataValidationError(
            "public catalog.source_type must be 'curated_public_snapshot'"
        )
    source = _object(catalog_data.get("source"), "catalog.source")
    source_id = _text(source.get("source_id"), "catalog.source.source_id")
    source_name = _text(source.get("source_name"), "catalog.source.source_name")
    source_url = _text(source.get("source_url"), "catalog.source.source_url")
    observed_at = _text(source.get("observed_at"), "catalog.source.observed_at")
    version = _text(source.get("version"), "catalog.source.version")
    observation_notes = source.get("observation_notes", "")
    if not isinstance(observation_notes, str):
        raise DataValidationError(
            "catalog.source.observation_notes must be a string"
        )
    try:
        parsed_source_url = urlsplit(source_url)
        date.fromisoformat(observed_at)
    except ValueError as exc:
        raise DataValidationError(
            "public catalog source_url or observed_at is invalid"
        ) from exc
    if (
        parsed_source_url.scheme not in {"http", "https"}
        or not parsed_source_url.hostname
        or parsed_source_url.username is not None
        or parsed_source_url.password is not None
    ):
        raise DataValidationError(
            "public catalog.source.source_url must be an absolute HTTP(S) URL"
        )

    raw_correspondence = catalog_data.get("correspondence", [])
    if not isinstance(raw_correspondence, list):
        raise DataValidationError("catalog.correspondence must be a list")
    correspondence = []
    user_provided_references = set()
    for index, raw_item in enumerate(raw_correspondence):
        item = _object(raw_item, f"catalog.correspondence[{index}]")
        reference = _text(
            item.get("reference"),
            f"catalog.correspondence[{index}].reference",
        )
        received_at = _text(
            item.get("received_at"),
            f"catalog.correspondence[{index}].received_at",
        )
        description = _text(
            item.get("description"),
            f"catalog.correspondence[{index}].description",
        )
        verification_status = _text(
            item.get("verification_status"),
            f"catalog.correspondence[{index}].verification_status",
        )
        validity_days = item.get("validity_days")
        if validity_days is not None and (
            isinstance(validity_days, bool)
            or not isinstance(validity_days, int)
            or validity_days <= 0
        ):
            raise DataValidationError(
                f"catalog.correspondence[{index}].validity_days "
                "must be a positive integer when provided"
            )
        try:
            date.fromisoformat(received_at)
        except ValueError as exc:
            raise DataValidationError(
                f"catalog.correspondence[{index}].received_at must be an ISO date"
            ) from exc
        if not reference.startswith("user-provided:"):
            raise DataValidationError(
                f"catalog.correspondence[{index}].reference must start "
                "with 'user-provided:'"
            )
        if verification_status != "user-provided_unverified":
            raise DataValidationError(
                f"catalog.correspondence[{index}].verification_status must be "
                "'user-provided_unverified'"
            )
        if reference in user_provided_references:
            raise DataValidationError(
                f"catalog.correspondence contains duplicate reference {reference}"
            )
        user_provided_references.add(reference)
        normalized_correspondence = {
            "reference": reference,
            "received_at": received_at,
            "description": description,
            "verification_status": verification_status,
        }
        if validity_days is not None:
            normalized_correspondence["validity_days"] = validity_days
        correspondence.append(normalized_correspondence)

    raw_offers = catalog_data.get("offers")
    if not isinstance(raw_offers, list) or not raw_offers:
        raise DataValidationError("catalog.offers must be a non-empty list")
    for index, raw_offer in enumerate(raw_offers):
        offer = _object(raw_offer, f"catalog.offers[{index}]")
        claims = _object(offer.get("claims"), f"catalog.offers[{index}].claims")
        for field, raw_claim in claims.items():
            claim = _object(raw_claim, f"catalog.offers[{index}].claims.{field}")
            if claim.get("value") is None:
                continue
            evidence = claim.get("evidence")
            references = [evidence] if isinstance(evidence, str) else evidence
            if not isinstance(references, list) or not references:
                raise DataValidationError(
                    f"catalog.offers[{index}].claims.{field}.evidence "
                    "must contain public URLs or registered user-provided references"
                )
            for reference in references:
                if not isinstance(reference, str):
                    raise DataValidationError(
                        f"catalog.offers[{index}].claims.{field}.evidence "
                        "must contain public URLs or registered user-provided references"
                    )
                try:
                    parsed = urlsplit(reference)
                except ValueError as exc:
                    raise DataValidationError(
                        f"catalog.offers[{index}].claims.{field}.evidence "
                        "must contain public URLs or registered user-provided references"
                    ) from exc
                is_public_url = (
                    parsed.scheme in {"http", "https"}
                    and parsed.hostname
                    and parsed.username is None
                    and parsed.password is None
                )
                if not is_public_url and reference not in user_provided_references:
                    raise DataValidationError(
                        f"catalog.offers[{index}].claims.{field}.evidence "
                        "must contain public URLs or registered user-provided references"
                    )

    report = _compare_catalog(
        request_data,
        catalog_data,
        expected_synthetic=False,
        source_snapshot={
            "source_id": source_id,
            "source_name": source_name,
            "source_url": source_url,
            "observed_at": observed_at,
            "version": version,
            "observation_notes": observation_notes,
            "correspondence": correspondence,
            "refresh_note": (
                "Curated point-in-time data; confirm current price, availability, "
                "and terms with the supplier before a purchase."
            ),
        },
    )
    if catalog_data.get("synthetic_simulation") is True:
        report["synthetic_data"] = True
    return report
