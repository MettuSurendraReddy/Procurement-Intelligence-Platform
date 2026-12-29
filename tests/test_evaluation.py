import unittest

from procuregraph.catalog import load_catalog, load_json
from procuregraph.cli import DEFAULT_CATALOG, DEFAULT_CASES
from procuregraph.evaluation import evaluate_cases
from procuregraph.models import DataValidationError


class EvaluationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _, cls.offers = load_catalog(DEFAULT_CATALOG)
        cls.dataset = load_json(DEFAULT_CASES)

    def test_fixed_dataset_matches_expected_sets_and_abstains(self):
        report = evaluate_cases(self.offers, self.dataset["cases"])
        self.assertEqual(report.exact_set_match_rate, 1.0)
        self.assertEqual(report.mean_precision, 1.0)
        self.assertEqual(report.mean_recall, 1.0)
        self.assertEqual(report.abstention_accuracy, 1.0)
        self.assertTrue(report.case_results[2].abstention_correct)

    def test_rejects_empty_evaluation_set(self):
        with self.assertRaisesRegex(DataValidationError, "must not be empty"):
            evaluate_cases(self.offers, [])

    def test_rejects_duplicate_case_ids(self):
        case = self.dataset["cases"][0]
        with self.assertRaisesRegex(DataValidationError, "duplicate evaluation case_id"):
            evaluate_cases(self.offers, [case, case])


if __name__ == "__main__":
    unittest.main()
