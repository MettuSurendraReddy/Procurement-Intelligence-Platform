import json
import re
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from procuregraph.cli import (
    DEFAULT_CATALOG,
    PROJECT_ROOT,
)
from procuregraph.ingestion import ingest_snapshot
from procuregraph.api import create_app


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary_directory.name)
        self.catalog_db = self.root / "catalog.sqlite3"
        self.state_db = self.root / "workflow.sqlite3"
        self.public_request_file = self.root / "public-request.json"
        self.public_catalog_file = self.root / "public-catalog.json"
        self.public_reviews_file = self.root / "public-reviews.json"
        self.public_request_file.write_text(
            (PROJECT_ROOT / "data" / "public_request.demo.json").read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        self.public_catalog_file.write_text(
            (PROJECT_ROOT / "data" / "public_snapshot.demo.json").read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        ingest_snapshot(DEFAULT_CATALOG, self.catalog_db)
        self.client = TestClient(
            create_app(
                self.catalog_db,
                self.state_db,
                public_request_file=self.public_request_file,
                public_catalog_file=self.public_catalog_file,
                public_reviews_file=self.public_reviews_file,
            )
        )
        self.request = {
            "request_id": "api-request",
            "category": "examination_gloves",
            "material": "nitrile",
            "size": "M",
            "powder_free": True,
            "sterile": False,
            "max_unit_price_eur": 12,
        }
        self.comparison_request = {
            "request_id": "swagger-comparison-demo",
            "required_gloves": 50000,
            "required_sizes": ["M", "L"],
            "material": "nitrile",
            "required_standards": ["EN 455-1", "EN 455-2"],
            "max_aql": 1.5,
        }

    def tearDown(self):
        self.client.close()
        self.temporary_directory.cleanup()

    def test_local_health_and_interactive_docs(self):
        health = self.client.get("/health")
        self.assertEqual(health.status_code, 200)
        self.assertEqual(health.json(), {"status": "ok", "catalog_ready": True})
        self.assertEqual(self.client.get("/docs").status_code, 200)

    def test_public_dashboard_escapes_supplier_text_and_shows_review_actions(self):
        catalog = json.loads(self.public_catalog_file.read_text(encoding="utf-8"))
        catalog["offers"][1]["supplier"] = "<script>alert(1)</script>"
        self.public_catalog_file.write_text(
            json.dumps(catalog),
            encoding="utf-8",
        )

        page = self.client.get("/")
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page.headers["cache-control"], "no-store")
        self.assertIn("Human-controlled dashboard", page.text)
        self.assertIn("Fictional demo data.", page.text)
        self.assertIn("Nothing is sent and no order is placed.", page.text)
        self.assertIn("window.confirm", page.text)
        self.assertIn("Quote validity (reported)", page.text)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", page.text)
        self.assertNotIn("<script>alert(1)</script>", page.text)

        status = self.client.get("/api/v1/public-comparison/status")
        self.assertEqual(status.status_code, 200)
        self.assertEqual(status.headers["cache-control"], "no-store")
        report = status.json()
        self.assertEqual(report["request_id"], "demo-glove-request")
        offer = next(
            item
            for item in report["offers"]
            if item["offer_id"] == "sample-offer-b"
        )
        self.assertEqual(offer["review_freshness"], "not_reviewed")
        self.assertEqual(offer["packs_needed_by_size"], {"M": 40, "L": 60})
        self.assertTrue(
            any(
                evidence.get("url", "").startswith("https://")
                for evidence in offer["evidence"]
            )
        )

    def test_dashboard_actions_require_token_and_only_record_reviews(self):
        page = self.client.get("/")
        token = re.search(
            r'<meta name="review-token" content="([^"]+)">',
            page.text,
        ).group(1)
        path = (
            "/api/v1/public-comparison/offers/"
            "sample-offer-a/review"
        )
        unauthorized = self.client.post(path, json={"decision": "approve"})
        self.assertEqual(unauthorized.status_code, 403)

        approved = self.client.post(
            path,
            json={"decision": "approve"},
            headers={"X-ProcureGraph-Review-Token": token},
        )
        self.assertEqual(approved.status_code, 200)
        self.assertEqual(approved.headers["cache-control"], "no-store")
        approval = approved.json()["review"]
        self.assertEqual(approval["decision"], "approve")
        self.assertEqual(approval["communication_status"], "not_sent")
        self.assertEqual(approval["order_status"], "not_placed")

        rejected = self.client.post(
            path,
            json={"decision": "reject"},
            headers={"X-ProcureGraph-Review-Token": token},
        )
        self.assertEqual(rejected.status_code, 200)
        self.assertEqual(rejected.json()["review"]["decision"], "reject")
        self.assertEqual(rejected.json()["review"]["communication_status"], "not_sent")
        self.assertEqual(rejected.json()["review"]["order_status"], "not_placed")

        offer_b_path = (
            "/api/v1/public-comparison/offers/"
            "sample-offer-b/review"
        )
        rejected_approval = self.client.post(
            offer_b_path,
            json={"decision": "approve"},
            headers={"X-ProcureGraph-Review-Token": token},
        )
        self.assertEqual(rejected_approval.status_code, 409)

        missing_information = self.client.post(
            offer_b_path,
            json={"decision": "request_information"},
            headers={"X-ProcureGraph-Review-Token": token},
        )
        self.assertEqual(missing_information.status_code, 422)

        info_request = self.client.post(
            offer_b_path,
            json={
                "decision": "request_information",
                "information_requests": ["Confirm the corrected total."],
            },
            headers={"X-ProcureGraph-Review-Token": token},
        )
        self.assertEqual(info_request.status_code, 200)
        self.assertEqual(
            info_request.json()["review"]["communication_status"],
            "not_sent",
        )

    def test_comparison_demo_is_available_through_api(self):
        response = self.client.post(
            "/api/v1/comparisons/demo",
            json=self.comparison_request,
        )
        self.assertEqual(response.status_code, 201)
        report = response.json()
        self.assertEqual(report["status"], "pending_human_review")
        self.assertTrue(report["review_required"])
        self.assertTrue(report["comparison"]["synthetic_data"])
        self.assertEqual(
            report["comparison"]["eligible_ranked_offer_ids"],
            ["demo-offer-d", "demo-offer-a"],
        )
        offers = {
            item["offer_id"]: item
            for item in report["comparison"]["offers"]
        }
        self.assertEqual(offers["demo-offer-b"]["decision"], "needs_information")
        standards = next(
            item
            for item in offers["demo-offer-b"]["criteria"]
            if item["requirement"] == "Standards"
        )
        self.assertEqual(standards["status"], "unknown")

        thread_id = report["thread_id"]
        current = self.client.get(f"/api/v1/comparisons/{thread_id}")
        self.assertEqual(current.status_code, 200)
        self.assertEqual(current.json()["status"], "pending_human_review")
        self.assertIn("interrupt", current.json())

        reviewed = self.client.post(
            f"/api/v1/comparisons/{thread_id}/review",
            json={"decision": "approve"},
        )
        self.assertEqual(reviewed.status_code, 200)
        self.assertEqual(reviewed.json()["status"], "reviewed")
        self.assertEqual(reviewed.json()["review_decision"], "approve")
        self.assertNotIn("order", reviewed.json())

        final_state = self.client.get(f"/api/v1/comparisons/{thread_id}")
        self.assertEqual(final_state.json()["status"], "reviewed")

    def test_comparison_without_eligible_offers_abstains_without_interrupt(self):
        request = {
            **self.comparison_request,
            "required_sizes": ["XXXL"],
        }
        response = self.client.post("/api/v1/comparisons/demo", json=request)
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["status"], "abstained")
        self.assertFalse(response.json()["review_required"])
        self.assertEqual(
            response.json()["comparison"]["eligible_ranked_offer_ids"],
            [],
        )
        self.assertNotIn("interrupt", response.json())

    def test_comparison_accepts_and_validates_size_quantities(self):
        response = self.client.post(
            "/api/v1/comparisons/demo",
            json={
                **self.comparison_request,
                "required_quantities_by_size": {"M": 25000, "L": 25000},
            },
        )
        self.assertEqual(response.status_code, 201)
        comparison = response.json()["comparison"]
        self.assertEqual(
            comparison["required_quantities_by_size"],
            {"M": 25000, "L": 25000},
        )
        offer_a = next(
            item for item in comparison["offers"]
            if item["offer_id"] == "demo-offer-a"
        )
        availability = next(
            item for item in offer_a["criteria"]
            if item["requirement"] == "Quantity available by size"
        )
        self.assertEqual(availability["status"], "unknown")

        invalid_split = self.client.post(
            "/api/v1/comparisons/demo",
            json={
                **self.comparison_request,
                "required_quantities_by_size": {"M": 20000, "L": 20000},
            },
        )
        self.assertEqual(invalid_split.status_code, 422)

        boolean_quantity = self.client.post(
            "/api/v1/comparisons/demo",
            json={
                **self.comparison_request,
                "required_quantities_by_size": {"M": True, "L": 49999},
            },
        )
        self.assertEqual(boolean_quantity.status_code, 422)

    def test_reviewer_can_record_information_request_without_sending_it(self):
        started = self.client.post(
            "/api/v1/comparisons/demo",
            json=self.comparison_request,
        ).json()
        thread_id = started["thread_id"]
        response = self.client.post(
            f"/api/v1/comparisons/{thread_id}/review",
            json={
                "decision": "request_information",
                "information_requests": [
                    "Provide EN 455-1 and EN 455-2 documentation."
                ],
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "information_requested")
        self.assertEqual(
            response.json()["information_requests"],
            ["Provide EN 455-1 and EN 455-2 documentation."],
        )
        self.assertNotIn("supplier_contacted", response.json())
        self.assertEqual(
            self.client.get(f"/api/v1/comparisons/{thread_id}").json()[
                "information_requests"
            ],
            ["Provide EN 455-1 and EN 455-2 documentation."],
        )

    def test_information_request_requires_details_and_is_only_for_that_decision(self):
        started = self.client.post(
            "/api/v1/comparisons/demo",
            json=self.comparison_request,
        ).json()
        thread_id = started["thread_id"]
        missing_details = self.client.post(
            f"/api/v1/comparisons/{thread_id}/review",
            json={"decision": "request_information"},
        )
        self.assertEqual(missing_details.status_code, 422)

        other_decision_with_details = self.client.post(
            f"/api/v1/comparisons/{thread_id}/review",
            json={
                "decision": "approve",
                "information_requests": ["Check the documents."],
            },
        )
        self.assertEqual(other_decision_with_details.status_code, 422)

    def test_unresolved_comparison_pauses_for_human_review(self):
        request = {
            **self.comparison_request,
            "required_standards": ["EN 455-99"],
        }
        response = self.client.post("/api/v1/comparisons/demo", json=request)
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["status"], "pending_human_review")
        self.assertTrue(response.json()["review_required"])
        self.assertEqual(
            response.json()["comparison"]["eligible_ranked_offer_ids"],
            [],
        )
        self.assertTrue(
            any(
                offer["decision"] == "needs_information"
                for offer in response.json()["comparison"]["offers"]
            )
        )

    def test_comparison_demo_rejects_non_strict_or_extra_input(self):
        extra_field = self.client.post(
            "/api/v1/comparisons/demo",
            json={**self.comparison_request, "supplier_email": "example@example.test"},
        )
        self.assertEqual(extra_field.status_code, 422)

        coerced_quantity = self.client.post(
            "/api/v1/comparisons/demo",
            json={**self.comparison_request, "required_gloves": True},
        )
        self.assertEqual(coerced_quantity.status_code, 422)

        placeholder_input = self.client.post(
            "/api/v1/comparisons/demo",
            json={**self.comparison_request, "material": "string"},
        )
        self.assertEqual(placeholder_input.status_code, 422)

        invalid_aql = self.client.post(
            "/api/v1/comparisons/demo",
            json={**self.comparison_request, "max_aql": 0},
        )
        self.assertEqual(invalid_aql.status_code, 422)

        empty_size = self.client.post(
            "/api/v1/comparisons/demo",
            json={**self.comparison_request, "required_sizes": [""]},
        )
        self.assertEqual(empty_size.status_code, 422)

    def test_workflow_can_pause_resume_and_be_retrieved(self):
        started = self.client.post("/api/v1/workflows", json=self.request)
        self.assertEqual(started.status_code, 201)
        paused = started.json()
        self.assertEqual(paused["status"], "pending_human_review")
        self.assertTrue(paused["review_required"])
        self.assertIn("interrupt", paused)
        self.assertEqual(len(paused["matches"]), 2)

        thread_id = paused["thread_id"]
        current = self.client.get(f"/api/v1/workflows/{thread_id}")
        self.assertEqual(current.status_code, 200)
        self.assertEqual(current.json()["status"], "pending_human_review")

        reviewed = self.client.post(
            f"/api/v1/workflows/{thread_id}/review",
            json={"decision": "reject"},
        )
        self.assertEqual(reviewed.status_code, 200)
        self.assertEqual(reviewed.json()["status"], "reviewed")
        self.assertEqual(reviewed.json()["review_decision"], "reject")
        self.assertNotIn("order", reviewed.json())

        final_state = self.client.get(f"/api/v1/workflows/{thread_id}")
        self.assertEqual(final_state.json()["status"], "reviewed")

    def test_no_match_abstains_without_human_interrupt(self):
        request = {**self.request, "sterile": True}
        response = self.client.post("/api/v1/workflows", json=request)
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["status"], "abstained")
        self.assertEqual(response.json()["matches"], [])
        self.assertNotIn("interrupt", response.json())

    def test_request_schema_rejects_extra_fields_and_coerced_booleans(self):
        extra_field = self.client.post(
            "/api/v1/workflows",
            json={**self.request, "place_order": True},
        )
        self.assertEqual(extra_field.status_code, 422)

        coerced_boolean = self.client.post(
            "/api/v1/workflows",
            json={**self.request, "powder_free": "true"},
        )
        self.assertEqual(coerced_boolean.status_code, 422)

    def test_reviews_are_one_time_and_unknown_threads_are_not_found(self):
        self.assertEqual(
            self.client.get("/api/v1/workflows/missing-thread").status_code,
            404,
        )
        started = self.client.post("/api/v1/workflows", json=self.request).json()
        thread_id = started["thread_id"]
        self.assertEqual(
            self.client.post(
                f"/api/v1/workflows/{thread_id}/review",
                json={"decision": "approve"},
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.post(
                f"/api/v1/workflows/{thread_id}/review",
                json={"decision": "reject"},
            ).status_code,
            409,
        )

    def test_missing_catalog_is_reported_as_unavailable(self):
        client = TestClient(
            create_app(self.root / "missing.sqlite3", self.state_db)
        )
        try:
            response = client.post("/api/v1/workflows", json=self.request)
            self.assertEqual(response.status_code, 503)
            self.assertIn("does not exist", response.json()["detail"])
        finally:
            client.close()


if __name__ == "__main__":
    unittest.main()
