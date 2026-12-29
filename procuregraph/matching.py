from dataclasses import dataclass
from decimal import Decimal

from .models import Offer, Request


@dataclass(frozen=True)
class MatchResult:
    request_id: str
    offers: tuple[Offer, ...]
    abstained: bool


def find_matches(request: Request, offers: list[Offer]) -> MatchResult:
    eligible = [
        offer
        for offer in offers
        if offer.category.casefold() == request.category.casefold()
        and offer.material.casefold() == request.material.casefold()
        and offer.size.casefold() == request.size.casefold()
        and offer.powder_free is request.powder_free
        and offer.sterile is request.sterile
        and (
            request.max_unit_price_eur is None
            or offer.unit_price_eur <= request.max_unit_price_eur
        )
    ]
    ordered = tuple(
        sorted(
            eligible,
            key=lambda offer: (
                offer.unit_price_eur,
                offer.lead_time_days,
                offer.offer_id.casefold(),
            ),
        )
    )
    return MatchResult(
        request_id=request.request_id,
        offers=ordered,
        abstained=not ordered,
    )
