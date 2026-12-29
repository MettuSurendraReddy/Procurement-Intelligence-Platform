import tempfile
import unittest
from pathlib import Path

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from procuregraph.cli import DEFAULT_CATALOG
from procuregraph.ingestion import ingest_snapshot
from procuregraph.workflow import build_workflow


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary_directory.name)
        self.catalog_db = self.root / "catalog.sqlite3"
        ingest_snapshot(DEFAULT_CATALOG, self.catalog_db)
        self.graph = build_workflow(InMemorySaver())
        self.config = {"configurable": {"thread_id": "test-thread"}}
        self.request = {
            "request_id": "workflow-request",
            "category": "examination_gloves",
            "material": "nitrile",
            "size": "M",
            "powder_free": True,
            "sterile": False,
            "max_unit_price_eur": 12,
        }

    def tearDown(self):
        self.temporary_directory.cleanup()

    def test_matching_pauses_for_review_then_records_decision_without_action(self):
        paused = self.graph.invoke(
            {"request": self.request, "catalog_db": str(self.catalog_db)},
            config=self.config,
        )
        self.assertEqual(paused["status"], "pending_human_review")
        self.assertTrue(paused["review_required"])
        self.assertEqual(
            [offer["offer_id"] for offer in paused["matches"]],
            ["offer-001", "offer-002"],
        )
        self.assertIn("__interrupt__", paused)

        reviewed = self.graph.invoke(
            Command(resume={"decision": "reject"}),
            config=self.config,
        )
        self.assertEqual(reviewed["status"], "reviewed")
        self.assertEqual(reviewed["review_decision"], "reject")
        self.assertFalse(reviewed["review_required"])
        self.assertNotIn("order", reviewed)

    def test_no_matches_abstains_without_pausing_for_review(self):
        request = {**self.request, "sterile": True}
        result = self.graph.invoke(
            {"request": request, "catalog_db": str(self.catalog_db)},
            config=self.config,
        )
        self.assertEqual(result["status"], "abstained")
        self.assertEqual(result["matches"], [])
        self.assertFalse(result["review_required"])
        self.assertNotIn("__interrupt__", result)

    def test_invalid_request_stops_before_catalog_access(self):
        result = self.graph.invoke(
            {"request": {"request_id": "incomplete"}, "catalog_db": "missing.sqlite3"},
            config=self.config,
        )
        self.assertEqual(result["status"], "invalid_request")
        self.assertIn("category", result["error"])

    def test_missing_catalog_is_reported_as_workflow_state(self):
        result = self.graph.invoke(
            {"request": self.request, "catalog_db": str(self.root / "missing.sqlite3")},
            config=self.config,
        )
        self.assertEqual(result["status"], "catalog_error")
        self.assertIn("does not exist", result["error"])


if __name__ == "__main__":
    unittest.main()
