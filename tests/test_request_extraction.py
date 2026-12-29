import os
import unittest
from unittest.mock import patch

from langchain_core.runnables import RunnableLambda

from procuregraph.models import DataValidationError
from procuregraph.request_extraction import (
    RequestExtraction,
    create_groq_model,
    extract_request,
)


class FakeStructuredModel:
    def __init__(self, response):
        self.response = response
        self.method = None

    def with_structured_output(self, schema, method):
        self.method = method
        return RunnableLambda(lambda _prompt: self.response)


class RequestExtractionTests(unittest.TestCase):
    def setUp(self):
        self.text = (
            "Need examination gloves made of nitrile, size M, powder-free and "
            "non-sterile, with a maximum unit price of 12 euros."
        )

    def test_extracts_only_values_with_exact_source_quotes(self):
        model = FakeStructuredModel(
            RequestExtraction(
                category="examination gloves",
                category_evidence="examination gloves",
                material="nitrile",
                material_evidence="nitrile",
                size="M",
                size_evidence="size M",
                powder_free=True,
                powder_free_evidence="powder-free",
                sterile=False,
                sterile_evidence="non-sterile",
                max_unit_price_eur=12,
                max_unit_price_eur_evidence="maximum unit price of 12 euros",
            )
        )

        result = extract_request(self.text, model)

        self.assertEqual(model.method, "function_calling")
        self.assertEqual(result.status, "ready_for_confirmation")
        self.assertTrue(result.requires_human_confirmation)
        self.assertEqual(result.candidate_request["category"], "examination_gloves")
        self.assertEqual(result.candidate_request["size"], "M")
        self.assertFalse(result.candidate_request["sterile"])
        self.assertEqual(result.candidate_request["max_unit_price_eur"], 12)
        self.assertEqual(result.evidence["material"], "nitrile")

    def test_missing_required_detail_needs_clarification(self):
        model = FakeStructuredModel(
            RequestExtraction(
                category="examination gloves",
                category_evidence="examination gloves",
                material="nitrile",
                material_evidence="nitrile",
                powder_free=True,
                powder_free_evidence="powder-free",
                sterile=False,
                sterile_evidence="non-sterile",
            )
        )

        result = extract_request(self.text, model)

        self.assertEqual(result.status, "needs_clarification")
        self.assertIsNone(result.candidate_request)
        self.assertIn("size", result.missing_fields)

    def test_unsupported_quote_blocks_candidate(self):
        model = FakeStructuredModel(
            RequestExtraction(
                category="examination gloves",
                category_evidence="examination gloves",
                material="nitrile",
                material_evidence="nitrile",
                size="XL",
                size_evidence="size XL",
                powder_free=True,
                powder_free_evidence="powder-free",
                sterile=False,
                sterile_evidence="non-sterile",
            )
        )

        result = extract_request(self.text, model)

        self.assertEqual(result.status, "needs_clarification")
        self.assertIsNone(result.candidate_request)
        self.assertTrue(any("exact substring" in issue for issue in result.issues))
        self.assertIn("size", result.missing_fields)

    def test_boolean_polarity_must_agree_with_the_quoted_text(self):
        model = FakeStructuredModel(
            RequestExtraction(
                category="examination gloves",
                category_evidence="examination gloves",
                material="nitrile",
                material_evidence="nitrile",
                size="M",
                size_evidence="size M",
                powder_free=False,
                powder_free_evidence="powder-free",
                sterile=False,
                sterile_evidence="non-sterile",
            )
        )

        result = extract_request(self.text, model)

        self.assertEqual(result.status, "needs_clarification")
        self.assertIsNone(result.candidate_request)
        self.assertTrue(any("boolean" in issue for issue in result.issues))
        self.assertIn("powder_free", result.missing_fields)

    def test_price_value_must_match_an_explicit_euro_quote(self):
        model = FakeStructuredModel(
            RequestExtraction(
                category="examination gloves",
                category_evidence="examination gloves",
                material="nitrile",
                material_evidence="nitrile",
                size="M",
                size_evidence="size M",
                powder_free=True,
                powder_free_evidence="powder-free",
                sterile=False,
                sterile_evidence="non-sterile",
                max_unit_price_eur=99,
                max_unit_price_eur_evidence="maximum unit price of 12 euros",
            )
        )

        result = extract_request(self.text, model)

        self.assertEqual(result.status, "needs_clarification")
        self.assertIsNone(result.candidate_request)
        self.assertTrue(any("explicit EUR amount" in issue for issue in result.issues))

    def test_non_euro_price_does_not_become_a_euro_ceiling(self):
        model = FakeStructuredModel(
            RequestExtraction(
                category="examination gloves",
                category_evidence="examination gloves",
                material="nitrile",
                material_evidence="nitrile",
                size="M",
                size_evidence="size M",
                powder_free=True,
                powder_free_evidence="powder-free",
                sterile=False,
                sterile_evidence="non-sterile",
                max_unit_price_eur=12,
                max_unit_price_eur_evidence="$12",
            )
        )

        result = extract_request(self.text + " The supplier quote is $12.", model)

        self.assertEqual(result.status, "needs_clarification")
        self.assertIsNone(result.candidate_request)
        self.assertTrue(any("explicit EUR amount" in issue for issue in result.issues))

    def test_rejects_empty_or_oversized_input_before_model_call(self):
        model = FakeStructuredModel(RequestExtraction())
        with self.assertRaisesRegex(DataValidationError, "must not be empty"):
            extract_request("  ", model)
        with self.assertRaisesRegex(DataValidationError, "character limit"):
            extract_request("x" * 12_001, model)
        self.assertIsNone(model.method)

    def test_groq_model_requires_environment_configuration(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(DataValidationError, "GROQ_API_KEY"):
                create_groq_model()


if __name__ == "__main__":
    unittest.main()
