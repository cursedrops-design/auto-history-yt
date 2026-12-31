import json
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

    def test_accepts_5_minutes_and_11_hours(self):
        for duration in (5 * 60, 11 * 60 * 60):
            with tempfile.NamedTemporaryFile() as movie:
                movie.write(b"x" * 1_000_001)
                movie.flush()
                with patch.object(final_quality_gate.subprocess, "run", return_value=self._probe(
                    duration, [{"codec_type": "video"}, {"codec_type": "audio"}]
                )):
                    self.assertEqual(final_quality_gate.validate_final_documentary(movie.name), duration)

    def test_rejects_short_video_before_upload(self):
        with tempfile.NamedTemporaryFile() as movie:
            movie.write(b"x" * 1_000_001)
            movie.flush()
            with patch.object(final_quality_gate.subprocess, "run", return_value=self._probe(
                5 * 60 - 1, [{"codec_type": "video"}, {"codec_type": "audio"}]
            )):
                with self.assertRaisesRegex(RuntimeError, "outside the required 5–660 minute range"):
                    final_quality_gate.validate_final_documentary(movie.name)

    def test_rejects_video_over_11_hours(self):
        with tempfile.NamedTemporaryFile() as movie:
            movie.write(b"x" * 1_000_001)
            movie.flush()
            with patch.object(final_quality_gate.subprocess, "run", return_value=self._probe(
                11 * 60 * 60 + 1, [{"codec_type": "video"}, {"codec_type": "audio"}]
            )):
                with self.assertRaisesRegex(RuntimeError, "outside the required 90–660 minute range"):
                    final_quality_gate.validate_final_documentary(movie.name)

    def test_rejects_silent_video(self):
        with tempfile.NamedTemporaryFile() as movie:
            movie.write(b"x" * 1_000_001)
            movie.flush()
            with patch.object(final_quality_gate.subprocess, "run", return_value=self._probe(
                160 * 60, [{"codec_type": "video"}]
            )):
                with self.assertRaisesRegex(RuntimeError, "video and audio streams"):
                    final_quality_gate.validate_final_documentary(movie.name)

    def test_ffprobe_failure_fails_closed(self):
        with tempfile.NamedTemporaryFile() as movie:
            movie.write(b"x" * 1_000_001)
            movie.flush()
            with patch.object(final_quality_gate.subprocess, "run", side_effect=FileNotFoundError("ffprobe")):
                with self.assertRaisesRegex(RuntimeError, "ffprobe could not verify"):
                    final_quality_gate.validate_final_documentary(movie.name)


if __name__ == "__main__":
    unittest.main()
