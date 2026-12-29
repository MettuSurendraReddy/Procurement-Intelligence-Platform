import unittest

from procuregraph.catalog import load_catalog
from procuregraph.matching import find_matches
from procuregraph.models import DataValidationError, Offer, Request
from procuregraph.cli import DEFAULT_CATALOG


class MatchingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.synthetic, cls.offers = load_catalog(DEFAULT_CATALOG)

    def make_request(self, **overrides):
        data = {
            "request_id": "test-request",
            "category": "examination_gloves",
            "material": "nitrile",
            "size": "M",
            "powder_free": True,
            "sterile": False,
            "max_unit_price_eur": 12.0,
        }
        data.update(overrides)
        return Request.from_dict(data)

    def test_strictly_filters_hard_constraints_and_sorts_deterministically(self):
        result = find_matches(self.make_request(), self.offers)
        self.assertTrue(self.synthetic)
        self.assertEqual(
            [offer.offer_id for offer in result.offers],
            ["offer-001", "offer-002"],
        )
        self.assertFalse(result.abstained)

    def test_abstains_when_no_offer_satisfies_every_requirement(self):
        result = find_matches(self.make_request(sterile=True), self.offers)
        self.assertEqual(result.offers, ())
        self.assertTrue(result.abstained)

    def test_price_ceiling_is_inclusive(self):
        result = find_matches(self.make_request(max_unit_price_eur=14), self.offers)
        self.assertEqual(
            [offer.offer_id for offer in result.offers],
            ["offer-001", "offer-002", "offer-006"],
        )

    def test_rejects_non_boolean_constraints(self):
        with self.assertRaisesRegex(DataValidationError, "powder_free"):
            self.make_request(powder_free="yes")

    def test_rejects_non_finite_price(self):
        with self.assertRaisesRegex(DataValidationError, "finite"):
            Request.from_dict(
                {
                    "request_id": "bad",
                    "category": "examination_gloves",
                    "material": "nitrile",
                    "size": "M",
                    "powder_free": True,
                    "sterile": False,
                    "max_unit_price_eur": "NaN",
                }
            )

    def test_rejects_negative_lead_time(self):
        raw = {
            "offer_id": "bad-offer",
            "supplier": "Synthetic Supplier",
            "product_name": "Demo product",
            "category": "examination_gloves",
            "material": "nitrile",
            "size": "M",
            "powder_free": True,
            "sterile": False,
            "unit_price_eur": 1.0,
            "lead_time_days": -1,
            "source": "synthetic:test",
        }
        with self.assertRaisesRegex(DataValidationError, "lead_time_days"):
            Offer.from_dict(raw)


if __name__ == "__main__":
    unittest.main()
