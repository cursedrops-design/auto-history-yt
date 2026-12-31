import unittest

from script_quality import (
    MAX_SEGMENT_WORDS,
    MIN_SEGMENT_WORDS,
    validate_narration_length,
)


class NarrationLengthTests(unittest.TestCase):
    def test_accepts_minimum_and_maximum_word_counts(self):
        self.assertEqual(validate_narration_length("word " * MIN_SEGMENT_WORDS), MIN_SEGMENT_WORDS)
        self.assertEqual(validate_narration_length("word " * MAX_SEGMENT_WORDS), MAX_SEGMENT_WORDS)

    def test_rejects_underwritten_narration(self):
        with self.assertRaisesRegex(ValueError, "must contain 58–60 words"):
            validate_narration_length("word " * (MIN_SEGMENT_WORDS - 1), "chapter 1 segment 1")

    def test_rejects_overwritten_narration(self):
        with self.assertRaisesRegex(ValueError, "must contain 58–60 words"):
            validate_narration_length("word " * (MAX_SEGMENT_WORDS + 1))


if __name__ == "__main__":
    unittest.main()
