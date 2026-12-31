import unittest

from recovery_policy import chapter_retry_delay, is_transient_visual_failure


class ChapterRecoveryPolicyTests(unittest.TestCase):
    def test_visual_provider_exhaustion_is_retryable(self):
        error = RuntimeError(
            "VISUAL_RENDERERS_FAILED: no grounded historical image/video was available"
        )
        self.assertTrue(is_transient_visual_failure(error))

    def test_other_errors_are_not_misclassified_as_visual_failures(self):
        self.assertFalse(is_transient_visual_failure(RuntimeError("TTS unavailable")))

    def test_visual_retries_use_longer_bounded_backoff(self):
        self.assertEqual(
            [chapter_retry_delay(i, visual_failure=True) for i in range(1, 6)],
            [30, 60, 120, 180, 180],
        )

    def test_general_retries_keep_existing_backoff(self):
        self.assertEqual(
            [chapter_retry_delay(i) for i in range(1, 6)],
            [15, 30, 60, 120, 180],
        )

    def test_backoff_handles_nonpositive_attempts_safely(self):
        self.assertEqual(chapter_retry_delay(0, visual_failure=True), 30)


if __name__ == "__main__":
    unittest.main()
