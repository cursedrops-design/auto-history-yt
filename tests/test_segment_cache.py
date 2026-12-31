import json
import tempfile
import unittest
from pathlib import Path

from segment_cache import (
    cache_metadata_matches,
    segment_cache_signature,
    voice_cache_signature,
)


class SegmentCacheTests(unittest.TestCase):
    def test_voice_cache_invalidates_when_narration_or_emotion_changes(self):
        first = voice_cache_signature("A factual narration.", "solemn")
        self.assertEqual(first, voice_cache_signature("A factual narration.", "solemn"))
        self.assertNotEqual(first, voice_cache_signature("A longer regenerated narration.", "solemn"))
        self.assertNotEqual(first, voice_cache_signature("A factual narration.", "dramatic"))

    def test_rendered_segment_cache_invalidates_when_script_or_visual_changes(self):
        segment = {
            "narration": "A historical event unfolds.",
            "emotion": "solemn",
            "visual_type": "BROLL",
            "visual_query": "period ship in Arctic ice",
        }
        signature = segment_cache_signature(segment, "Franklin Expedition", "The Voyage")
        self.assertEqual(
            signature,
            segment_cache_signature(dict(segment), "Franklin Expedition", "The Voyage"),
        )
        changed = dict(segment, narration="A different longer narration.")
        self.assertNotEqual(
            signature,
            segment_cache_signature(changed, "Franklin Expedition", "The Voyage"),
        )
        changed_visual = dict(segment, visual_query="close-up of an 1840s ship compass")
        self.assertNotEqual(
            signature,
            segment_cache_signature(changed_visual, "Franklin Expedition", "The Voyage"),
        )

    def test_cache_requires_matching_sidecar_metadata(self):
        signature = voice_cache_signature("Narration", "solemn")
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "voice.meta.json"
            self.assertFalse(cache_metadata_matches(str(path), signature))
            path.write_text(json.dumps({"signature": signature}), encoding="utf-8")
            self.assertTrue(cache_metadata_matches(str(path), signature))
            path.write_text(json.dumps({"signature": "stale"}), encoding="utf-8")
            self.assertFalse(cache_metadata_matches(str(path), signature))


if __name__ == "__main__":
    unittest.main()
