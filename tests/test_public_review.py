import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

from procuregraph.catalog import load_json
from procuregraph.cli import PROJECT_ROOT
from procuregraph.models import DataValidationError
from procuregraph.public_review import public_review_status, record_public_review


class PublicReviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.request = load_json(
            PROJECT_ROOT / "data" / "public_request.demo.json"
        )
        cls.catalog = load_json(
            PROJECT_ROOT / "data" / "public_snapshot.demo.json"
        )

    def test_records_information_request_without_sending_or_ordering(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            reviews_file = Path(temporary_directory) / "reviews.json"
            record = record_public_review(
                self.request,
                self.catalog,
                offer_id="sample-offer-b",
                decision="request_information",
                information_requests=[
                    "Confirm the gross pack price.",
                    "Reconcile the quoted totals.",
                ],
                reviews_file=reviews_file,
            )

            saved = json.loads(reviews_file.read_text(encoding="utf-8"))
            self.assertEqual(saved["schema_version"], 1)
            self.assertEqual(saved["reviews"], [record])
            self.assertEqual(record["decision"], "request_information")
            self.assertEqual(record["comparison_decision"], "needs_information")
            self.assertEqual(
                record["source_snapshot_version"],
                self.catalog["source"]["version"],
            )
            self.assertEqual(record["communication_status"], "not_sent")
            self.assertEqual(record["order_status"], "not_placed")
            self.assertEqual(len(record["information_requests"]), 2)

    def test_does_not_approve_an_offer_needing_information(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            with self.assertRaisesRegex(DataValidationError, "only an eligible offer"):
                record_public_review(
                    self.request,
                    self.catalog,
                    offer_id="sample-offer-b",
                    decision="approve",
                    reviews_file=Path(temporary_directory) / "reviews.json",
                )

    def test_rejects_empty_information_request(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            with self.assertRaisesRegex(DataValidationError, "requires 1 to 10"):
                record_public_review(
                    self.request,
                    self.catalog,
                    offer_id="sample-offer-b",
                    decision="request_information",
                    information_requests=["  "],
                    reviews_file=Path(temporary_directory) / "reviews.json",
                )

    def test_status_joins_reviews_and_marks_snapshot_changes_stale(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            reviews_file = Path(temporary_directory) / "reviews.json"
            record_public_review(
                self.request,
                self.catalog,
                offer_id="sample-offer-b",
                decision="request_information",
                information_requests=["Reconcile the quoted totals."],
                reviews_file=reviews_file,
            )
            record_public_review(
                self.request,
                self.catalog,
                offer_id="sample-offer-a",
                decision="approve",
                reviews_file=reviews_file,
            )

            status = public_review_status(
                self.request,
                self.catalog,
                reviews_file=reviews_file,
            )
            by_id = {offer["offer_id"]: offer for offer in status["offers"]}
            self.assertEqual(by_id["sample-offer-b"]["review_freshness"], "current")
            self.assertEqual(by_id["sample-offer-b"]["human_decision"], "request_information")
            self.assertEqual(by_id["sample-offer-a"]["human_decision"], "approve")
            self.assertEqual(by_id["sample-offer-a"]["review_freshness"], "current")

            updated_catalog = json.loads(json.dumps(self.catalog))
            updated_catalog["source"]["version"] = (
                self.catalog["source"]["version"] + "-changed"
            )
            stale_status = public_review_status(
                self.request,
                updated_catalog,
                reviews_file=reviews_file,
            )
            stale_by_id = {offer["offer_id"]: offer for offer in stale_status["offers"]}
            self.assertTrue(
                all(
                    offer["review_freshness"] == "stale"
                    for offer in stale_by_id.values()
                )
            )

    def test_status_shows_unreviewed_without_a_review_file(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            status = public_review_status(
                self.request,
                self.catalog,
                reviews_file=Path(temporary_directory) / "missing.json",
            )

        self.assertTrue(
            all(offer["review_freshness"] == "not_reviewed" for offer in status["offers"])
        )

    def test_status_calculates_reported_quote_expiry(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            reviews_file = Path(temporary_directory) / "missing.json"
            current_status = public_review_status(
                self.request,
                self.catalog,
                reviews_file=reviews_file,
                today=date(2025, 1, 1),
            )
            expired_status = public_review_status(
                self.request,
                self.catalog,
                reviews_file=reviews_file,
                today=date(2025, 1, 16),
            )

        current_by_id = {offer["offer_id"]: offer for offer in current_status["offers"]}
        expired_by_id = {offer["offer_id"]: offer for offer in expired_status["offers"]}
        offer_b = "sample-offer-b"
        offer_a = "sample-offer-a"
        self.assertEqual(current_by_id[offer_b]["quote_validity_status"], "valid")
        self.assertEqual(
            current_by_id[offer_b]["quote_valid_through_date"],
            "2025-01-15",
        )
        self.assertEqual(current_by_id[offer_b]["quote_days_remaining"], 14)
        self.assertEqual(expired_by_id[offer_b]["quote_validity_status"], "expired")
        self.assertEqual(
            current_by_id[offer_a]["quote_validity_status"],
            "unknown",
        )

    def test_revised_quote_does_not_inherit_superseded_validity(self):
        catalog = json.loads(json.dumps(self.catalog))
        catalog["correspondence"].append({
            "reference": "user-provided:demo-revised",
            "received_at": "2025-01-02",
            "description": "Revised fictional quote.",
            "verification_status": "user-provided_unverified",
        })
        claims = catalog["offers"][1]["claims"]
        for field in (
            "gross_price_per_pack_eur", "vat_rate_percent", "quoted_net_subtotal_eur",
            "tax_eur", "shipping_eur", "quoted_total_eur", "available_packs_by_size",
        ):
            claims[field]["evidence"] = "user-provided:demo-revised"
        claims["quoted_total_eur"]["value"] = 714
        with tempfile.TemporaryDirectory() as temporary_directory:
            status = public_review_status(
                self.request,
                catalog,
                reviews_file=Path(temporary_directory) / "missing.json",
                today=date(2025, 1, 2),
            )

        offer = next(
            offer
            for offer in status["offers"]
            if offer["offer_id"] == "sample-offer-b"
        )
        self.assertEqual(offer["comparison_decision"], "eligible")
        self.assertEqual(offer["quote_validity_status"], "unknown")
        self.assertEqual(offer["review_freshness"], "not_reviewed")


if __name__ == "__main__":
    unittest.main()
