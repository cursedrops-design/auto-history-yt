"""Regression tests for immediate Groq model rotation on HTTP 429."""
import ast
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "main.py").read_text(encoding="utf-8")
TREE = ast.parse(SOURCE)
FUNCTION = next(
    node for node in TREE.body
    if isinstance(node, ast.FunctionDef) and node.name == "call_groq_json"
)


class GroqRateLimitFailoverTests(unittest.TestCase):
    def test_primary_and_fallback_models_are_configurable(self):
        source = ast.get_source_segment(SOURCE, FUNCTION)
        self.assertIn("GROQ_FALLBACK_MODELS", source)
        self.assertIn("openai/gpt-oss-20b", source)
        self.assertIn("qwen/qwen3.8-27b", source)
        self.assertNotIn("llama-3.3-70b-versatile", source)

    def test_http_429_switches_model_without_json_mode_retries(self):
        source = ast.get_source_segment(SOURCE, FUNCTION)
        self.assertIn("response.status_code == 429", source)
        self.assertIn("rate_limited_models.append(model)", source)
        self.assertIn("if model_rate_limited:", source)
        self.assertIn("continue", source)
        self.assertNotIn("for attempt in range(3)", source)

    def test_unavailable_model_is_not_retried_with_plain_json(self):
        source = ast.get_source_segment(SOURCE, FUNCTION)
        self.assertIn("model_unavailable = False", source)
        self.assertIn("model_not_found", source)
        self.assertIn("if model_unavailable:", source)

    def test_all_models_rate_limited_opens_run_level_circuit(self):
        source = ast.get_source_segment(SOURCE, FUNCTION)
        self.assertIn("_GROQ_RATE_LIMITED_FOR_RUN", SOURCE)
        self.assertIn("_GROQ_RATE_LIMITED_FOR_RUN = True", source)
        self.assertIn("All eligible configured models are rate-limited", source)

    def test_rate_limit_failure_is_reported_explicitly(self):
        source = ast.get_source_segment(SOURCE, FUNCTION)
        self.assertIn("Groq rate-limited every attempted model", source)
        self.assertIn("no configured model could accept the narration request", source)


if __name__ == "__main__":
    unittest.main()
