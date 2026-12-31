import json
import os
import tempfile
import unittest
from unittest.mock import Mock, patch

import final_quality_gate


class FinalDocumentaryQualityGateTests(unittest.TestCase):
    def _probe(self, duration, streams):
        response = Mock()
        response.stdout = json.dumps({
            "format": {"duration": str(duration)},
            "streams": streams,
        })
        return response

    def test_accepts_150_to_180_minute_audio_video(self):
        with tempfile.NamedTemporaryFile() as movie:
            movie.write(b"x" * 1_000_001)
            movie.flush()
            with patch.object(final_quality_gate.subprocess, "run", return_value=self._probe(
                150 * 60, [{"codec_type": "video"}, {"codec_type": "audio"}]
            )):
                self.assertEqual(final_quality_gate.validate_final_documentary(movie.name), 9000)

    def test_rejects_short_video_before_upload(self):
        with tempfile.NamedTemporaryFile() as movie:
            movie.write(b"x" * 1_000_001)
            movie.flush()
            with patch.object(final_quality_gate.subprocess, "run", return_value=self._probe(
                60 * 60, [{"codec_type": "video"}, {"codec_type": "audio"}]
            )):
                with self.assertRaisesRegex(RuntimeError, "outside the required 150–180 minute range"):
                    final_quality_gate.validate_final_documentary(movie.name)

    def test_rejects_silent_video(self):
        with tempfile.NamedTemporaryFile() as movie:
            movie.write(b"x" * 1_000_001)
            movie.flush()
            with patch.object(final_quality_gate.subprocess, "run", return_value=self._probe(
                160 * 60, [{"codec_type": "video"}]
            )):
                with self.assertRaisesRegex(RuntimeError, "video and narration/audio streams"):
                    final_quality_gate.validate_final_documentary(movie.name)


if __name__ == "__main__":
    unittest.main()
