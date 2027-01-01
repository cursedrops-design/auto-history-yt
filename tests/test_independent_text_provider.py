"""Regression tests for independent text-provider fallback wiring."""
import ast
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "main.py").read_text(encoding="utf-8")
TREE = ast.parse(SOURCE)
FUNCTIONS = {
    node.name: ast.get_source_segment(SOURCE, node)
    for node in TREE.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
}


class IndependentTextProviderTests(unittest.TestCase):
    def test_pollinations_is_optional_when_secret_is_absent(self):
        source = FUNCTIONS["call_pollinations_json"]
        self.assertIn("POLLINATIONS_API_KEY", source)
        self.assertIn("optional POLLINATIONS_API_KEY is not configured", source)
        self.assertIn("https://gen.pollinations.ai/v1/chat/completions", source)
        self.assertIn("response_format", source)
        self.assertIn("text/models?free=true&limit=4", source)
        self.assertIn("model_names) == 4", source)

    def test_free_provider_prompts_are_compacted_for_tpm_limits(self):
        source = FUNCTIONS["_compact_provider_prompt"]
        self.assertIn("max_chars=14500", source)
        self.assertIn("Earlier context compacted", source)
        groq = FUNCTIONS["call_groq_json"]
        self.assertIn("_compact_provider_prompt(prompt)", groq)
        self.assertIn('"max_completion_tokens": 2048', groq)

    def test_provider_exhaustion_stops_nested_retries_and_preserves_checkpoint(self):
        batch_source = FUNCTIONS["generate_documentary_script"]
        self.assertIn("NON_RETRYABLE_PROVIDER_FAILURE", batch_source)
        self.assertIn("validated checkpoint", batch_source)
        main_source = FUNCTIONS["main"]
        self.assertIn("NON_RETRYABLE_PROVIDER_FAILURE", main_source)

    def test_workflow_stops_repeating_full_pipeline_on_provider_exhaustion(self):
        workflow = (ROOT / ".github/workflows/daily_movie.yml").read_text(encoding="utf-8")
        self.assertIn("NON_RETRYABLE_PROVIDER_FAILURE", workflow)

    def test_provider_chain_uses_groq_then_pollinations_without_horde(self):
        source = FUNCTIONS["call_free_text_json"]
        self.assertLess(source.index("call_groq_json"), source.index("call_pollinations_json"))
        self.assertNotIn("horde", source.lower())
        self.assertIn("All configured free text providers failed", source)

    def test_gemini_fallback_uses_provider_chain(self):
        source = FUNCTIONS["call_gemini_json_with_retry"]
        self.assertIn("call_free_text_json(prompt)", source)

    def test_workflow_passes_optional_pollinations_secret(self):
        workflow = (ROOT / ".github/workflows/daily_movie.yml").read_text(encoding="utf-8")
        self.assertIn("POLLINATIONS_API_KEY: ${{ secrets.POLLINATIONS_API_KEY }}", workflow)


if __name__ == "__main__":
    unittest.main()
