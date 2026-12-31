import unittest

from ai_horde_payload import normalize_horde_dimensions


class HordeDimensionTests(unittest.TestCase):
    def test_landscape_dimensions_align_height_up(self):
        self.assertEqual(normalize_horde_dimensions(768, 432), (768, 448))

    def test_dimensions_already_aligned_are_unchanged(self):
        self.assertEqual(normalize_horde_dimensions(768, 448), (768, 448))

    def test_small_positive_dimensions_are_at_least_one_multiple(self):
        self.assertEqual(normalize_horde_dimensions(1, 1), (64, 64))

    def test_invalid_dimensions_are_rejected(self):
        for values in ((0, 432), (768, -1), (768, 432, 0), ("bad", 432)):
            with self.subTest(values=values):
                with self.assertRaises(ValueError):
                    normalize_horde_dimensions(*values)


if __name__ == "__main__":
    unittest.main()
