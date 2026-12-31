import unittest

from ai_horde_models import select_ai_horde_models


class AIHordeModelSelectionTests(unittest.TestCase):
    def test_uses_more_than_flux_when_free_workers_exist(self):
        rows = [
            {"name": "Flux.1-Schnell fp8 (Compact)", "count": 2},
            {"name": "Z-Image-Turbo", "workers": 1},
            {"name": "stable_diffusion", "count": 3},
            {"name": "Dreamshaper", "count": 1},
            {"name": "Unknown community model", "count": 9},
        ]
        self.assertEqual(
            select_ai_horde_models(rows),
            [
                "Flux.1-Schnell fp8 (Compact)",
                "Z-Image-Turbo",
                "stable_diffusion",
                "Dreamshaper",
            ],
        )

    def test_excludes_inactive_adult_and_unknown_models(self):
        rows = [
            {"name": "Flux.1-Schnell", "count": 0},
            {"name": "Z-Image-Turbo NSFW", "count": 2},
            {"name": "stable_diffusion", "count": 1, "nsfw": True},
            {"name": "Juggernaut XL", "count": 4},
            {"name": "Krea2-Turbo", "count": 5},
        ]
        self.assertEqual(select_ai_horde_models(rows), [])

    def test_accepts_wrapped_api_response_and_deduplicates(self):
        rows = {"models": [
            {"name": "stable_diffusion", "count": 1},
            {"name": "stable_diffusion", "workers": 2},
        ]}
        self.assertEqual(select_ai_horde_models(rows), ["stable_diffusion"])

    def test_invalid_model_payload_is_safe(self):
        self.assertEqual(select_ai_horde_models(None), [])
        self.assertEqual(select_ai_horde_models({"models": "bad"}), [])


if __name__ == "__main__":
    unittest.main()
