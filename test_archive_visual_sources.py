import unittest
from unittest.mock import Mock, patch

import archive_visual_sources as sources


class ArchiveVisualRecoveryTests(unittest.TestCase):
    def test_openverse_tries_thumbnail_when_original_download_fails(self):
        payload = b"verified-image-bytes" * 1000
        response = Mock()
        response.status_code = 200
        response.raise_for_status.return_value = None
        response.json.return_value = {
            "results": [{
                "license": "cc0",
                "license_url": "https://creativecommons.org/publicdomain/zero/1.0/",
                "title": "Franklin expedition ship",
                "description": "Arctic expedition vessel",
                "url": "https://origin.example/image.jpg",
                "thumbnail": "https://images.openverse.org/thumb.jpg",
                "foreign_landing_url": "https://example.org/item",
            }]
        }
        with patch.object(sources, "_get_with_backoff", return_value=response), patch.object(
            sources, "_download_image", side_effect=[None, payload]
        ) as download:
            result = sources._openverse(["Franklin Arctic Expedition"], {"franklin", "arctic", "expedition"})
        self.assertIsNotNone(result)
        self.assertEqual(result["content"], payload)
        self.assertEqual(result["source"], "Openverse")
        self.assertEqual(download.call_count, 2)
        self.assertEqual(download.call_args_list[0].args[0], "https://images.openverse.org/thumb.jpg")
        self.assertEqual(download.call_args_list[1].args[0], "https://origin.example/image.jpg")

    def test_openverse_handles_exhausted_network_retries_without_attribute_error(self):
        with patch.object(sources, "_get_with_backoff", return_value=None):
            self.assertIsNone(sources._openverse(["Franklin Arctic Expedition"], {"franklin", "arctic"}))

    def test_network_retry_exhaustion_returns_none(self):
        import requests
        with patch.object(sources.requests, "get", side_effect=requests.ConnectionError("offline")), patch.object(
            sources.time, "sleep", return_value=None
        ):
            self.assertIsNone(sources._get_with_backoff("https://example.org/image.jpg"))


if __name__ == "__main__":
    unittest.main()
