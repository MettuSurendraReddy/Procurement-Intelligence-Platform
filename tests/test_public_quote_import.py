import json
import tempfile
import unittest
from pathlib import Path

from procuregraph.catalog import load_json
from procuregraph.cli import PROJECT_ROOT
from procuregraph.comparison import compare_public_offers
from procuregraph.models import DataValidationError
from procuregraph.public_quote_import import import_public_quote
from procuregraph.public_review import public_review_status, record_public_review


class PublicQuoteImportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.request = load_json(
            PROJECT_ROOT / "data" / "public_request.demo.json"
        )
        cls.catalog = load_json(
            PROJECT_ROOT
            / "data"
            / "public_snapshot.demo.json"
        )

    def test_import_archives_snapshot_and_refreshes_only_quote_claims(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            catalog_file = root / "catalog.json"
            catalog_file.write_text(
                json.dumps(self.catalog),
                encoding="utf-8",
            )
            reviews_file = root / "reviews.json"
            record_public_review(
                self.request,
                self.catalog,
                offer_id="sample-offer-b",
                decision="request_information",
                information_requests=["Reconcile the quoted totals."],
                reviews_file=reviews_file,
            )
            old_catalog = json.loads(json.dumps(self.catalog))
            quote_update = {
                "offer_id": "sample-offer-b",
                "supplier": "Fictional Supplier B",
                "received_at": "2025-01-01",
                "quote_reference": "demo-corrected-quote",
                "validity_days": 14,
                "claims": {
                    "gross_price_per_pack_eur": 7.14,
                    "vat_rate_percent": 19,
                    "quoted_net_subtotal_eur": 600,
                    "tax_eur": 114,
                    "shipping_eur": 0,
                    "quoted_total_eur": 714,
                    "available_packs_by_size": {"M": 45, "L": 65},
                    "dispatch_working_days_by_size": {"M": 2, "L": 2},
                    "complete_delivery_working_days": 4,
                    "partial_delivery_available": True,
                },
            }

            result = import_public_quote(
                self.request,
                quote_update,
                catalog_file=catalog_file,
            )
            updated_catalog = load_json(catalog_file)
            updated_report = compare_public_offers(self.request, updated_catalog)
            offer = next(
                item
                for item in updated_report["offers"]
                if item["offer_id"] == quote_update["offer_id"]
            )
            status = public_review_status(
                self.request,
                updated_catalog,
                reviews_file=reviews_file,
            )
            offer_status = next(
                item
                for item in status["offers"]
                if item["offer_id"] == quote_update["offer_id"]
            )

            current_version = self.catalog["source"]["version"]
            version_prefix, version_number = current_version.rsplit("-v", 1)
            expected_version = f"{version_prefix}-v{int(version_number) + 1}"
            archive = root / "history" / f"catalog.{current_version}.json"
            self.assertEqual(load_json(archive), old_catalog)
            self.assertEqual(result["source_snapshot_version"], expected_version)
            self.assertFalse(result["message_sent"])
            self.assertFalse(result["order_placed"])
            self.assertEqual(offer["decision"], "eligible")
            self.assertEqual(offer["quoted_total_eur"], "714.00")
            self.assertEqual(offer_status["review_freshness"], "stale")
            self.assertEqual(offer_status["quote_validity_days"], 14)

    def test_invalid_quote_update_leaves_catalog_unchanged(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            catalog_file = Path(temporary_directory) / "catalog.json"
            original = json.dumps(self.catalog, indent=2)
            catalog_file.write_text(original, encoding="utf-8")
            quote_update = {
                "offer_id": "sample-offer-b",
                "supplier": "Fictional Supplier B",
                "received_at": "2025-01-01",
                "quote_reference": "invalid-update",
                "claims": {"standards": ["EN 455-1"]},
            }

            with self.assertRaisesRegex(DataValidationError, "unsupported quote claim"):
                import_public_quote(
                    self.request,
                    quote_update,
                    catalog_file=catalog_file,
                )

            self.assertEqual(catalog_file.read_text(encoding="utf-8"), original)


if __name__ == "__main__":
    unittest.main()
