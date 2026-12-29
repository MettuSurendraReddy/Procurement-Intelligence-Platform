import copy
import unittest

from procuregraph.catalog import load_json
from procuregraph.cli import PROJECT_ROOT
from procuregraph.comparison import compare_offers, compare_public_offers
from procuregraph.models import DataValidationError


PUBLIC_DEMO_CATALOG = (
    PROJECT_ROOT
    / "data"
    / "public_snapshot.demo.json"
)


class ComparisonTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.request = load_json(PROJECT_ROOT / "data" / "comparison_request.example.json")
        cls.catalog = load_json(PROJECT_ROOT / "data" / "comparison_offers.example.json")

    def test_comparison_marks_ineligible_unknown_and_comparable_offers(self):
        report = compare_offers(self.request, self.catalog)
        by_id = {offer["offer_id"]: offer for offer in report["offers"]}

        self.assertEqual(by_id["demo-offer-a"]["decision"], "eligible")
        self.assertEqual(by_id["demo-offer-a"]["price_per_100_gloves_eur"], "5.20")
        self.assertEqual(by_id["demo-offer-a"]["packs_needed"], 500)

        self.assertEqual(by_id["demo-offer-b"]["decision"], "needs_information")
        standards = next(
            item for item in by_id["demo-offer-b"]["criteria"]
            if item["requirement"] == "Standards"
        )
        self.assertEqual(standards["status"], "unknown")
        self.assertEqual(standards["evidence"], [])

        self.assertEqual(by_id["demo-offer-c"]["decision"], "ineligible")
        latex_free = next(
            item for item in by_id["demo-offer-c"]["criteria"]
            if item["requirement"] == "Latex-free"
        )
        self.assertEqual(latex_free["status"], "failed")

        self.assertEqual(by_id["demo-offer-d"]["decision"], "eligible")
        self.assertEqual(by_id["demo-offer-d"]["price_per_100_gloves_eur"], "4.70")
        self.assertEqual(by_id["demo-offer-d"]["packs_needed"], 250)
        self.assertEqual(report["eligible_ranked_offer_ids"], [
            "demo-offer-d",
            "demo-offer-a",
        ])

    def test_known_claims_require_evidence_and_unmarked_catalogs_are_rejected(self):
        catalog = copy.deepcopy(self.catalog)
        del catalog["offers"][0]["claims"]["latex_free"]["evidence"]
        with self.assertRaisesRegex(DataValidationError, "latex_free.evidence"):
            compare_offers(self.request, catalog)

        catalog = copy.deepcopy(self.catalog)
        catalog["synthetic"] = False
        with self.assertRaisesRegex(DataValidationError, "only catalogs explicitly marked synthetic"):
            compare_offers(self.request, catalog)

    def test_missing_availability_never_counts_as_eligible(self):
        catalog = copy.deepcopy(self.catalog)
        del catalog["offers"][0]["claims"]["available_packs"]
        result = compare_offers(self.request, catalog)
        offer = result["offers"][0]
        self.assertEqual(offer["decision"], "needs_information")
        availability = next(
            item for item in offer["criteria"]
            if item["requirement"] == "Quantity available"
        )
        self.assertEqual(availability["status"], "unknown")

    def test_ranking_uses_unrounded_normalized_prices(self):
        catalog = copy.deepcopy(self.catalog)
        catalog["offers"][3]["claims"]["price_per_pack_eur"]["value"] = 10.41
        report = compare_offers(self.request, catalog)
        self.assertEqual(report["offers"][3]["price_per_100_gloves_eur"], "5.20")
        self.assertEqual(
            report["eligible_ranked_offer_ids"],
            ["demo-offer-a", "demo-offer-d"],
        )

    def test_reports_product_subtotals_without_inventing_shipping_or_tax(self):
        report = compare_offers(self.request, self.catalog)
        offers = {item["offer_id"]: item for item in report["offers"]}
        self.assertEqual(offers["demo-offer-a"]["product_subtotal_eur"], "2600.00")
        self.assertEqual(offers["demo-offer-d"]["product_subtotal_eur"], "2350.00")
        self.assertIsNone(offers["demo-offer-a"]["shipping_eur"])
        self.assertIsNone(offers["demo-offer-a"]["tax_eur"])
        self.assertIsNone(offers["demo-offer-a"]["total_cost_eur"])
        self.assertEqual(offers["demo-offer-a"]["landed_cost_status"], "unknown")
        self.assertEqual(
            report["ranking_basis"],
            "product_subtotal_excluding_shipping_and_taxes",
        )
        self.assertEqual(report["eligible_ranked_offer_ids"], [
            "demo-offer-d",
            "demo-offer-a",
        ])

    def test_size_specific_demand_requires_size_specific_inventory(self):
        request = {
            **self.request,
            "required_quantities_by_size": {"M": 25000, "L": 25000},
        }
        report = compare_offers(request, self.catalog)
        offers = {item["offer_id"]: item for item in report["offers"]}
        self.assertEqual(offers["demo-offer-a"]["packs_needed_by_size"], {
            "M": 250,
            "L": 250,
        })
        self.assertEqual(offers["demo-offer-d"]["packs_needed"], 250)
        self.assertEqual(offers["demo-offer-a"]["decision"], "needs_information")
        availability = next(
            item
            for item in offers["demo-offer-a"]["criteria"]
            if item["requirement"] == "Quantity available by size"
        )
        self.assertEqual(availability["status"], "unknown")

    def test_size_specific_inventory_is_checked_per_size(self):
        request = {
            **self.request,
            "required_quantities_by_size": {"M": 25000, "L": 25000},
        }
        catalog = copy.deepcopy(self.catalog)
        catalog["offers"][0]["claims"]["available_packs_by_size"] = {
            "value": {"M": 250, "L": 249},
            "evidence": "https://example.test/offer-a/stock",
        }
        catalog["offers"][3]["claims"]["available_packs_by_size"] = {
            "value": {"M": 125, "L": 125},
            "evidence": "https://example.test/offer-d/stock",
        }
        report = compare_offers(request, catalog)
        offers = {item["offer_id"]: item for item in report["offers"]}
        self.assertEqual(offers["demo-offer-a"]["decision"], "ineligible")
        self.assertEqual(offers["demo-offer-d"]["decision"], "eligible")
        availability = next(
            item
            for item in offers["demo-offer-d"]["criteria"]
            if item["requirement"] == "Quantity available by size"
        )
        self.assertEqual(availability["status"], "met")
        self.assertEqual(
            next(
                item["url"]
                for item in availability["evidence"]
                if item["field"] == "available_packs_by_size"
            ),
            "https://example.test/offer-d/stock",
        )

    def test_size_quantities_must_cover_sizes_and_match_total(self):
        for quantities, message in (
            ({"M": 25000}, "include exactly the required sizes"),
            ({"M": 20000, "L": 20000}, "must sum to required_gloves"),
            ({"M": True, "L": 49999}, "values must be positive integers"),
        ):
            request = {
                **self.request,
                "required_quantities_by_size": quantities,
            }
            with self.subTest(quantities=quantities):
                with self.assertRaisesRegex(DataValidationError, message):
                    compare_offers(request, self.catalog)

    def test_landed_costs_are_used_for_ranking_when_all_are_known(self):
        catalog = copy.deepcopy(self.catalog)
        for offer in catalog["offers"]:
            claims = offer["claims"]
            claims["shipping_eur"] = {
                "value": 0,
                "evidence": "https://example.test/shipping",
            }
            claims["tax_eur"] = {
                "value": 0,
                "evidence": "https://example.test/tax",
            }
        catalog["offers"][3]["claims"]["shipping_eur"]["value"] = 400
        report = compare_offers(self.request, catalog)
        offers = {item["offer_id"]: item for item in report["offers"]}
        self.assertEqual(offers["demo-offer-a"]["total_cost_eur"], "2600.00")
        self.assertEqual(offers["demo-offer-d"]["total_cost_eur"], "2750.00")
        self.assertEqual(
            report["ranking_basis"],
            "landed_cost_including_shipping_and_taxes",
        )
        self.assertEqual(report["eligible_ranked_offer_ids"], [
            "demo-offer-a",
            "demo-offer-d",
        ])

    def test_strict_aql_bounds_are_supported_without_overstating_precision(self):
        catalog = copy.deepcopy(self.catalog)
        catalog["offers"][0]["claims"]["aql"] = {
            "value": 1.5,
            "operator": "<",
            "evidence": "https://example.test/aql",
        }
        report = compare_offers(self.request, catalog)
        offer = report["offers"][0]
        aql = next(
            item for item in offer["criteria"]
            if item["requirement"] == "AQL quality limit"
        )
        self.assertEqual(aql["status"], "met")
        self.assertEqual(aql["actual"], "< 1.5")

        stricter_request = {**self.request, "max_aql": 1.4}
        report = compare_offers(stricter_request, catalog)
        aql = next(
            item for item in report["offers"][0]["criteria"]
            if item["requirement"] == "AQL quality limit"
        )
        self.assertEqual(aql["status"], "unknown")

    def test_curated_public_quote_records_stock_and_landed_cost(self):
        request = load_json(
            PROJECT_ROOT / "data" / "public_request.demo.json"
        )
        catalog = load_json(PUBLIC_DEMO_CATALOG)
        report = compare_public_offers(request, catalog)
        offer = report["offers"][0]
        criteria = {
            item["requirement"]: item
            for item in offer["criteria"]
        }

        self.assertTrue(report["synthetic_data"])
        self.assertEqual(report["source_snapshot"]["observed_at"], "2025-01-01")
        self.assertIn(
            "Fictional simulation only",
            report["source_snapshot"]["observation_notes"],
        )
        self.assertEqual(
            report["source_snapshot"]["correspondence"][0]["verification_status"],
            "user-provided_unverified",
        )
        self.assertEqual(offer["decision"], "eligible")
        self.assertEqual(offer["packs_needed_by_size"], {"M": 40, "L": 60})
        self.assertEqual(offer["price_per_100_gloves_eur"], "5.00")
        self.assertEqual(offer["bulk_discount_percent"], "5")
        self.assertEqual(offer["product_subtotal_eur"], "500.00")
        self.assertEqual(
            offer["product_total_including_tax_eur"],
            "595.00",
        )
        self.assertEqual(offer["shipping_eur"], "0.00")
        self.assertEqual(offer["tax_eur"], "95.00")
        self.assertEqual(offer["landed_cost_status"], "known")
        self.assertEqual(offer["total_cost_eur"], "595.00")
        self.assertEqual(
            offer["dispatch_working_days_by_size"],
            {"M": 3, "L": 2},
        )
        self.assertEqual(offer["complete_delivery_working_days"], 4)
        self.assertEqual(criteria["Standards"]["status"], "met")
        self.assertEqual(criteria["AQL quality limit"]["status"], "met")
        self.assertEqual(
            criteria["Quantity available by size"]["status"],
            "met",
        )
        self.assertEqual(
            report["eligible_ranked_offer_ids"],
            ["sample-offer-a"],
        )
        self.assertTrue(
            all(
                item.get("url", "").startswith("https://")
                for item in criteria["Standards"]["evidence"]
            )
        )

    def test_public_quote_validity_must_be_a_positive_integer(self):
        request = load_json(
            PROJECT_ROOT / "data" / "public_request.demo.json"
        )
        catalog = load_json(PUBLIC_DEMO_CATALOG)
        catalog["correspondence"][1]["validity_days"] = True

        with self.assertRaisesRegex(DataValidationError, "validity_days must be a positive integer"):
            compare_public_offers(request, catalog)

    def test_quote_arithmetic_mismatch_blocks_ranking(self):
        request = load_json(
            PROJECT_ROOT / "data" / "public_request.demo.json"
        )
        catalog = load_json(PUBLIC_DEMO_CATALOG)
        report = compare_public_offers(request, catalog)
        offers = {item["offer_id"]: item for item in report["offers"]}
        offer = offers["sample-offer-b"]
        quote_arithmetic = next(
            item
            for item in offer["criteria"]
            if item["requirement"] == "Quote arithmetic"
        )

        self.assertEqual(offer["decision"], "needs_information")
        self.assertEqual(offer["packs_needed_by_size"], {"M": 40, "L": 60})
        availability = next(
            item
            for item in offer["criteria"]
            if item["requirement"] == "Quantity available by size"
        )
        self.assertEqual(availability["actual"], {"M": 45, "L": 65})
        self.assertEqual(availability["status"], "met")
        self.assertEqual(offer["net_price_per_pack_eur"], "6.0000")
        self.assertEqual(offer["product_subtotal_eur"], "600.00")
        self.assertEqual(offer["quoted_net_subtotal_eur"], "600.00")
        self.assertEqual(offer["quoted_total_eur"], "700.00")
        self.assertEqual(offer["product_total_including_tax_estimate_eur"], "714.00")
        self.assertEqual(offer["landed_cost_status"], "unknown")
        self.assertIsNone(offer["total_cost_eur"])
        self.assertEqual(quote_arithmetic["status"], "unknown")
        self.assertEqual(
            quote_arithmetic["actual"]["calculated_total_eur"],
            "714.00",
        )
        self.assertEqual(
            report["eligible_ranked_offer_ids"],
            ["sample-offer-a"],
        )

    def test_corrected_quote_reconciles_for_human_review(self):
        request = load_json(
            PROJECT_ROOT / "data" / "public_request.demo.json"
        )
        catalog = load_json(PUBLIC_DEMO_CATALOG)
        catalog["offers"][1]["claims"]["quoted_total_eur"]["value"] = 714
        report = compare_public_offers(request, catalog)
        offer = next(
            offer
            for offer in report["offers"]
            if offer["offer_id"] == "sample-offer-b"
        )

        self.assertEqual(offer["decision"], "eligible")
        self.assertEqual(offer["quote_arithmetic_status"], "met")
        self.assertEqual(offer["product_subtotal_eur"], "600.00")
        self.assertEqual(offer["total_cost_eur"], "714.00")

    def test_public_and_synthetic_comparison_paths_are_separate(self):
        request = load_json(
            PROJECT_ROOT / "data" / "public_request.demo.json"
        )
        public_catalog = load_json(PUBLIC_DEMO_CATALOG)
        with self.assertRaisesRegex(DataValidationError, "marked synthetic"):
            compare_offers(request, public_catalog)

        with self.assertRaisesRegex(DataValidationError, "marked non-synthetic"):
            compare_public_offers(request, self.catalog)

        invalid_catalog = copy.deepcopy(public_catalog)
        invalid_catalog["offers"][0]["claims"]["aql"]["evidence"] = (
            "synthetic:source#claim"
        )
        with self.assertRaisesRegex(DataValidationError, "public URLs"):
            compare_public_offers(request, invalid_catalog)

    def test_public_snapshot_does_not_infer_tax_on_paid_shipping(self):
        request = load_json(
            PROJECT_ROOT / "data" / "public_request.demo.json"
        )
        catalog = load_json(PUBLIC_DEMO_CATALOG)
        catalog["offers"][0]["claims"].pop("tax_eur")
        catalog["offers"][0]["claims"]["shipping_eur"] = {
            "value": 5,
            "evidence": "https://example.test/shipping",
        }
        report = compare_public_offers(request, catalog)

        offer = report["offers"][0]
        self.assertIsNone(offer["tax_eur"])
        self.assertIsNone(offer["product_tax_estimate_eur"])
        self.assertEqual(offer["landed_cost_status"], "unknown")
        self.assertIsNone(offer["total_cost_eur"])

    def test_request_rejects_placeholder_values_and_zero_aql(self):
        for overrides, message in (
            ({"material": "string"}, "material must be a real value"),
            ({"required_sizes": ["M", "string"]}, "required_sizes\\[\\] must be a real value"),
            ({"required_standards": ["string"]}, "required_standards\\[\\] must be a real value"),
            ({"max_aql": 0}, "max_aql must be a finite positive number"),
        ):
            request = {**self.request, **overrides}
            with self.subTest(overrides=overrides):
                with self.assertRaisesRegex(DataValidationError, message):
                    compare_offers(request, self.catalog)


if __name__ == "__main__":
    unittest.main()
