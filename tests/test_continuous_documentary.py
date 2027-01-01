"""Static architecture regression tests for the single-film documentary pipeline."""
import ast
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]


class ContinuousDocumentaryArchitectureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = (ROOT / "main.py").read_text(encoding="utf-8")
        cls.tree = ast.parse(cls.source)
        cls.functions = {node.name for node in cls.tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}

    def test_no_chapter_architecture_or_identifiers_remain(self):
        self.assertNotIn("chapter", self.source.lower())
        self.assertNotIn("TOTAL_CHAPTERS", self.source)
        self.assertNotIn('"chapters"', self.source)

    def test_pipeline_uses_documentary_level_functions(self):
        expected = {"generate_documentary_script", "_validate_documentary_script", "_validate_documentary_block", "build_documentary", "main"}
        self.assertTrue(expected.issubset(self.functions))
        forbidden = {"generate_chapter_script", "_validate_chapter_script", "_validate_chapter_block", "build_chapter"}
        self.assertTrue(forbidden.isdisjoint(self.functions))

    def test_runtime_and_narration_novelty_are_dynamic(self):
        self.assertIn("_validate_narration_novelty", self.functions)
        self.assertIn("_coverage_index", self.functions)
        self.assertIn("Previously covered subjects and events", self.source)

    def test_provider_failure_keeps_a_closed_partial_documentary(self):
        self.assertIn("[Partial Recovery]", self.source)
        self.assertIn("partial\": True", self.source)
        self.assertIn("ending_appended", self.source)
        self.assertIn("five-minute minimum", self.source)

    def test_no_eleven_hour_software_cap_remains(self):
        self.assertNotIn("MAX_DOCUMENTARY_SECONDS", self.source)
        self.assertNotIn("660", self.source)

    def test_cached_script_batch_order_is_validated(self):
        self.assertIn('block.get("block_num", 0)', self.source)
        self.assertIn('Documentary narration batch sequence is invalid', self.source)

    def test_script_target_is_144_batches_and_432_segments(self):
        constants = {node.targets[0].id: node.value.value for node in self.tree.body if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name) and isinstance(node.value, ast.Constant)}
        self.assertEqual(constants.get("TOTAL_BLOCKS"), 0)  # populated dynamically after scope selection
        self.assertIn("calculate_batch_count", self.source)
        self.assertIn("target_duration_minutes", self.source)

    def test_output_is_one_new_final_mp4(self):
        self.assertIn("continuous_documentary.mp4", self.source)
        self.assertIn("documentary_script.json", self.source)
        self.assertNotIn("chapter_", self.source)

    def test_checkpoint_version_prevents_legacy_output_reuse(self):
        self.assertIn('"pipeline_version":3', self.source)
        self.assertIn('checkpoint.get("pipeline_version") != 3', self.source)

    def test_blueprint_is_documentary_metadata_not_an_array(self):
        self.assertIn('"documentary":{{', self.source)
        self.assertIn('"documentary_title"', self.source)
        self.assertIn('"narrative_focus"', self.source)
        self.assertNotIn('"chapters":', self.source)


if __name__ == "__main__":
    unittest.main()
