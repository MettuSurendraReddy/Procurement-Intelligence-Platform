import copy
import unittest

from procuregraph.catalog import load_json
from procuregraph.cli import PROJECT_ROOT
from procuregraph.comparison_evaluation import evaluate_comparison_cases
from procuregraph.models import DataValidationError


class ComparisonEvaluationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        data = PROJECT_ROOT / "data"
        cls.request = load_json(data / "comparison_request.example.json")
        cls.catalog = load_json(data / "comparison_offers.example.json")
        cls.cases = load_json(data / "comparison_evaluation_cases.json")["cases"]

    def test_authored_synthetic_regression_suite_passes(self):
        report = evaluate_comparison_cases(
            self.request,
            self.catalog,
            self.cases,
        )
        self.assertEqual(report["case_count"], 24)
        self.assertEqual(report["passed_cases"], 24)
        self.assertEqual(report["case_pass_rate"], 1.0)
        self.assertEqual(report["decision_accuracy"], 1.0)
        self.assertEqual(report["criterion_status_accuracy"], 1.0)
        self.assertEqual(report["ranking_accuracy"], 1.0)
        self.assertIn("do not estimate real-world accuracy", report["limitations"])

    def test_metrics_report_an_incorrect_expected_decision(self):
        cases = copy.deepcopy(self.cases[:1])
        cases[0]["expected_decisions"]["demo-offer-a"] = "ineligible"
        report = evaluate_comparison_cases(self.request, self.catalog, cases)
        self.assertEqual(report["case_pass_rate"], 0.0)
        self.assertEqual(report["decision_accuracy"], 0.75)
        self.assertEqual(report["ranking_accuracy"], 1.0)

    def test_rejects_empty_and_duplicate_case_sets(self):
        with self.assertRaisesRegex(DataValidationError, "must not be empty"):
            evaluate_comparison_cases(self.request, self.catalog, [])
        with self.assertRaisesRegex(DataValidationError, "duplicate comparison evaluation case_id"):
            evaluate_comparison_cases(
                self.request,
                self.catalog,
                [self.cases[0], self.cases[0]],
            )

    def test_rejects_invalid_expected_decision_without_type_error(self):
        case = copy.deepcopy(self.cases[0])
        case["expected_decisions"]["demo-offer-a"] = ["eligible"]
        with self.assertRaisesRegex(DataValidationError, "invalid expected decision"):
            evaluate_comparison_cases(self.request, self.catalog, [case])


if __name__ == "__main__":
    unittest.main()
