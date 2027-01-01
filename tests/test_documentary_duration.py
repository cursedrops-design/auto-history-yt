import unittest

from documentary_duration import (
    calculate_batch_count,
    normalize_target_minutes,
    validate_audio_duration,
    MIN_DOCUMENTARY_SECONDS,
)


class DocumentaryDurationPolicyTests(unittest.TestCase):
    def test_only_five_minute_minimum_is_enforced(self):
        self.assertEqual(normalize_target_minutes(1), 5)
        self.assertEqual(normalize_target_minutes(700), 700)
        self.assertEqual(normalize_target_minutes(1200), 1200)

    def test_batch_count_scales_with_selected_runtime(self):
        self.assertLess(calculate_batch_count(90), calculate_batch_count(240))
        self.assertLess(calculate_batch_count(240), calculate_batch_count(1200))
        self.assertGreaterEqual(calculate_batch_count(5), 4)

    def test_audio_gate_accepts_long_runtime_without_a_maximum(self):
        self.assertEqual(validate_audio_duration(MIN_DOCUMENTARY_SECONDS), MIN_DOCUMENTARY_SECONDS)
        self.assertEqual(validate_audio_duration(24 * 60 * 60), 24 * 60 * 60)

    def test_audio_gate_rejects_only_audio_below_five_minutes(self):
        with self.assertRaisesRegex(RuntimeError, "minimum is 5 minutes"):
            validate_audio_duration(MIN_DOCUMENTARY_SECONDS - 1)


if __name__ == "__main__":
    unittest.main()
