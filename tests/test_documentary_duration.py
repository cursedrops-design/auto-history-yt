import unittest

from documentary_duration import (
    calculate_batch_count,
    normalize_target_minutes,
    validate_audio_duration,
    MIN_DOCUMENTARY_SECONDS,
    MAX_DOCUMENTARY_SECONDS,
)


class DocumentaryDurationPolicyTests(unittest.TestCase):
    def test_target_is_bounded(self):
        self.assertEqual(normalize_target_minutes(30), 90)
        self.assertEqual(normalize_target_minutes(700), 660)

    def test_batch_count_scales_with_selected_runtime(self):
        self.assertLess(calculate_batch_count(90), calculate_batch_count(240))
        self.assertLess(calculate_batch_count(240), calculate_batch_count(660))
        self.assertGreaterEqual(calculate_batch_count(90), 74)

    def test_audio_gate_accepts_floor_and_ceiling(self):
        self.assertEqual(validate_audio_duration(MIN_DOCUMENTARY_SECONDS), MIN_DOCUMENTARY_SECONDS)
        self.assertEqual(validate_audio_duration(MAX_DOCUMENTARY_SECONDS), MAX_DOCUMENTARY_SECONDS)

    def test_audio_gate_rejects_short_and_oversized_audio(self):
        with self.assertRaisesRegex(RuntimeError, "minimum is 90 minutes"):
            validate_audio_duration(MIN_DOCUMENTARY_SECONDS - 1)
        with self.assertRaisesRegex(RuntimeError, "maximum is 11 hours"):
            validate_audio_duration(MAX_DOCUMENTARY_SECONDS + 1)


if __name__ == "__main__":
    unittest.main()
