import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from procuregraph.catalog import load_json
from procuregraph.cli import DEFAULT_CATALOG
from procuregraph.ingestion import ingest_snapshot, load_active_offers
from procuregraph.models import DataValidationError


class IngestionTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary_directory.name)
        self.source_path = self.root / "catalog.json"
        self.database_path = self.root / "catalog.sqlite3"
        self.snapshot = load_json(DEFAULT_CATALOG)
        self.write_snapshot()

    def tearDown(self):
        self.temporary_directory.cleanup()

    def write_snapshot(self):
        self.source_path.write_text(
            json.dumps(self.snapshot, indent=2),
            encoding="utf-8",
        )

    def test_import_is_repeatable_and_keeps_source_provenance(self):
        first = ingest_snapshot(self.source_path, self.database_path)
        second = ingest_snapshot(self.source_path, self.database_path)

        self.assertEqual(first.inserted_count, 6)
        self.assertFalse(first.already_current)
        self.assertTrue(second.already_current)
        self.assertEqual(second.unchanged_count, 6)

        offers = load_active_offers(self.database_path)
        self.assertEqual(len(offers), 6)
        self.assertTrue(all(offer.source_id == "synthetic-demo-catalog" for offer in offers))
        with sqlite3.connect(self.database_path) as connection:
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM offer_history").fetchone()[0],
                6,
            )
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM ingestion_runs").fetchone()[0],
                1,
            )

    def test_changed_snapshot_updates_and_deactivates_with_history(self):
        ingest_snapshot(self.source_path, self.database_path)
        self.snapshot["source_version"] = "2"
        self.snapshot["offers"] = [
            offer for offer in self.snapshot["offers"] if offer["offer_id"] != "offer-006"
        ]
        self.snapshot["offers"][0]["unit_price_eur"] = 8.6
        self.write_snapshot()

        result = ingest_snapshot(self.source_path, self.database_path)
        self.assertEqual(result.updated_count, 1)
        self.assertEqual(result.unchanged_count, 4)
        self.assertEqual(result.deactivated_count, 1)

        current = {offer.offer_id: offer for offer in load_active_offers(self.database_path)}
        self.assertEqual(len(current), 5)
        self.assertEqual(str(current["offer-001"].unit_price_eur), "8.6")
        self.assertNotIn("offer-006", current)
        with sqlite3.connect(self.database_path) as connection:
            changes = connection.execute(
                "SELECT offer_id, change_type FROM offer_history "
                "WHERE source_version = '2' ORDER BY offer_id"
            ).fetchall()
        self.assertEqual(changes, [("offer-001", "updated"), ("offer-006", "deactivated")])

    def test_invalid_snapshot_cannot_change_existing_database(self):
        ingest_snapshot(self.source_path, self.database_path)
        self.snapshot["offers"][1]["offer_id"] = self.snapshot["offers"][0]["offer_id"]
        self.write_snapshot()

        with self.assertRaisesRegex(DataValidationError, "duplicate offer_id"):
            ingest_snapshot(self.source_path, self.database_path)

        self.assertEqual(len(load_active_offers(self.database_path)), 6)

    def test_database_failure_rolls_back_the_entire_snapshot(self):
        ingest_snapshot(self.source_path, self.database_path)
        self.snapshot["source_version"] = "2"
        self.snapshot["offers"][0]["unit_price_eur"] = 8.6
        self.write_snapshot()
        with sqlite3.connect(self.database_path) as connection:
            connection.execute(
                """
                CREATE TRIGGER reject_test_offer BEFORE UPDATE ON offers
                WHEN NEW.offer_id = 'offer-001'
                BEGIN SELECT RAISE(ABORT, 'test transaction failure'); END
                """
            )

        with self.assertRaisesRegex(sqlite3.IntegrityError, "test transaction failure"):
            ingest_snapshot(self.source_path, self.database_path)

        offers = {offer.offer_id: offer for offer in load_active_offers(self.database_path)}
        self.assertEqual(str(offers["offer-001"].unit_price_eur), "8.5")
        with sqlite3.connect(self.database_path) as connection:
            self.assertEqual(
                connection.execute(
                    "SELECT source_version FROM sources WHERE source_id = 'synthetic-demo-catalog'"
                ).fetchone()[0],
                "1",
            )
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM ingestion_runs").fetchone()[0],
                1,
            )

    def test_incomplete_or_empty_snapshots_are_rejected(self):
        ingest_snapshot(self.source_path, self.database_path)
        self.snapshot["snapshot_complete"] = False
        self.write_snapshot()
        with self.assertRaisesRegex(DataValidationError, "snapshot_complete"):
            ingest_snapshot(self.source_path, self.database_path)

        self.snapshot["snapshot_complete"] = True
        self.snapshot["offers"] = []
        self.write_snapshot()
        with self.assertRaisesRegex(DataValidationError, "non-empty list"):
            ingest_snapshot(self.source_path, self.database_path)

        self.assertEqual(len(load_active_offers(self.database_path)), 6)

    def test_offer_ids_are_scoped_to_their_source(self):
        ingest_snapshot(self.source_path, self.database_path)
        self.snapshot["source_id"] = "second-synthetic-source"
        self.write_snapshot()
        ingest_snapshot(self.source_path, self.database_path)

        offers = load_active_offers(self.database_path)
        self.assertEqual(len(offers), 12)
        self.assertEqual(
            sum(offer.offer_id == "offer-001" for offer in offers),
            2,
        )

    def test_real_catalogs_are_not_enabled_in_this_prototype(self):
        self.snapshot["synthetic"] = False
        self.write_snapshot()
        with self.assertRaisesRegex(DataValidationError, "only explicitly synthetic"):
            ingest_snapshot(self.source_path, self.database_path)
        self.assertFalse(self.database_path.exists())


if __name__ == "__main__":
    unittest.main()
