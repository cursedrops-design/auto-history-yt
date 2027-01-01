"""Regression tests for the Gemini/Groq/Hugging Face fallback wiring."""
import ast
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "main.py").read_text(encoding="utf-8")
TREE = ast.parse(SOURCE)
FUNCTIONS = {node.name: ast.get_source_segment(SOURCE, node) for node in TREE.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}

class IndependentTextProviderTests(unittest.TestCase):
    def test_huggingface_provider_uses_router_and_token(self):
        source = FUNCTIONS["call_huggingface_json"]
        self.assertIn("HF_TOKEN", source)
        self.assertIn("HF_FREE_CREDITS_CONFIRMED", source)
        self.assertIn("paid inference is disabled by default", source)
        self.assertIn("router.huggingface.co/v1/chat/completions", source)
        self.assertIn("HF_FALLBACK_MODELS", source)

    def test_free_provider_prompts_are_compacted_for_tpm_limits(self):
        source = FUNCTIONS["_compact_provider_prompt"]
        self.assertIn("max_chars=14500", source)
        self.assertIn("Earlier context compacted", source)
        self.assertIn("_compact_provider_prompt(prompt)", FUNCTIONS["call_groq_json"])

    def test_provider_exhaustion_preserves_checkpoint_and_stops_retries(self):
        self.assertIn("NON_RETRYABLE_PROVIDER_FAILURE", FUNCTIONS["generate_documentary_script"])
        self.assertIn("validated checkpoint", FUNCTIONS["generate_documentary_script"])
        self.assertIn("NON_RETRYABLE_PROVIDER_FAILURE", FUNCTIONS["main"])

    def test_provider_chain_is_groq_then_huggingface_after_gemini(self):
        source = FUNCTIONS["call_free_text_json"]
        self.assertLess(source.index("call_groq_json"), source.index("call_huggingface_json"))
        self.assertNotIn("pollinations", source.lower())
        self.assertNotIn("horde", source.lower())

    def test_gemini_uses_fallback_chain(self):
        self.assertIn("call_free_text_json(prompt)", FUNCTIONS["call_gemini_json_with_retry"])

    def test_workflow_passes_only_required_ai_secrets(self):
        workflow = (ROOT / ".github/workflows/daily_movie.yml").read_text(encoding="utf-8")
        self.assertIn("GEMINI_API_KEY:", workflow)
        self.assertIn("GROQ_API_KEY:", workflow)
        self.assertIn("HF_TOKEN:", workflow)
        self.assertIn("HF_FREE_CREDITS_CONFIRMED:", workflow)
        self.assertNotIn("POLLINATIONS_", workflow)

if __name__ == "__main__":
    unittest.main()
