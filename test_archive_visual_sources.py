import unittest
import os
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



    def test_wikimedia_429_opens_cooldown_and_skips_followup_requests(self):
        import requests
        response = Mock()
        response.status_code = 429
        response.headers = {"Retry-After": "90"}
        with patch.object(sources, "_WIKIMEDIA_COOLDOWN_UNTIL", 0), \
             patch.object(sources.time, "monotonic", return_value=100), \
             patch.object(sources.requests, "get", return_value=response) as get:
            first = sources._get_with_backoff("https://commons.wikimedia.org/w/api.php")
            second = sources._get_with_backoff("https://commons.wikimedia.org/w/api.php")
        self.assertEqual(first.status_code, 429)
        self.assertIsNone(second)
        self.assertEqual(get.call_count, 1)

    def test_wikimedia_malformed_json_shape_is_skipped(self):
        response = Mock()
        response.status_code = 200
        response.raise_for_status.return_value = None
        response.json.return_value = ["unexpected", "list"]
        with patch.object(sources, "_get_with_backoff", return_value=response):
            self.assertIsNone(sources._wikimedia(["Franklin expedition"], {"franklin"}))

    def test_library_of_congress_malformed_json_shape_is_skipped(self):
        response = Mock()
        response.status_code = 200
        response.raise_for_status.return_value = None
        response.json.return_value = None
        with patch.object(sources, "_get_with_backoff", return_value=response):
            self.assertIsNone(sources._library_of_congress(["Franklin expedition"], {"franklin"}))

    def test_internet_archive_malformed_response_and_metadata_shapes_are_skipped(self):
        response = Mock()
        response.status_code = 200
        response.raise_for_status.return_value = None
        response.json.return_value = {"response": {"docs": [None, "bad", {}]}}
        with patch.object(sources, "_get_with_backoff", return_value=response):
            self.assertIsNone(sources._internet_archive(["Franklin expedition"], {"franklin"}))

    def test_archive_timeout_opens_provider_circuit_after_bounded_attempts(self):
        import requests
        with patch.object(sources, "_SOURCE_CIRCUITS", {}), \
             patch.object(sources.time, "monotonic", return_value=100), \
             patch.object(sources.time, "sleep", return_value=None), \
             patch.object(sources.requests, "get", side_effect=requests.Timeout("slow archive")) as get:
            self.assertIsNone(sources._get_with_backoff("https://www.loc.gov/search/"))
            self.assertEqual(get.call_count, sources._SOURCE_REQUEST_ATTEMPTS)
            self.assertTrue(sources._source_circuit_open("www.loc.gov"))
            self.assertIsNone(sources._get_with_backoff("https://www.loc.gov/search/"))
            self.assertEqual(get.call_count, sources._SOURCE_REQUEST_ATTEMPTS)

    def test_archive_fallback_exhaustion_returns_none_without_raising(self):
        with patch.object(sources, "_wikimedia", return_value=None), \
             patch.object(sources, "_internet_archive", return_value=None), \
             patch.object(sources, "_library_of_congress", return_value=None):
            self.assertIsNone(sources.fetch_free_historical_image("Franklin expedition ship"))



    def test_tiered_dedup_blocks_only_adjacent_fallback_repeats(self):
        import hashlib
        import visual_engine
        content = b"same fallback image"
        digest = hashlib.sha256(content).hexdigest()
        with patch.object(visual_engine, "_perceptual_hash", return_value="0000000000000000"):
            adjacent = {"recent_visuals": [{"sha256": digest, "phash": "0000000000000000"}]}
            older = {
                "recent_visuals": [
                    {"sha256": digest, "phash": "0000000000000000"},
                    {"sha256": "different", "phash": "ffffffffffffffff"},
                ],
                "sha256": [digest],
            }
            self.assertTrue(visual_engine._is_adjacent_duplicate_image(content, adjacent))
            self.assertFalse(visual_engine._is_adjacent_duplicate_image(content, older))

    def test_fallback_picker_rotates_away_from_immediately_previous_plate(self):
        import tempfile
        import visual_engine
        with tempfile.TemporaryDirectory() as tmp:
            path = visual_engine._render_local_fallback_asset(
                "Franklin expedition ship",
                os.path.join(tmp, "segment.mp4"),
                recent_visuals=[{
                    "title": "bundled:maritime_expedition.svg:abc",
                    "source": "Bundled historical illustration",
                }],
            )
            self.assertIsNotNone(path)
            self.assertNotEqual(visual_engine._LAST_FALLBACK_ASSET_NAME, "maritime_expedition.svg")
            self.assertTrue(os.path.isfile(path))

    def test_chapter_retry_backoff_is_strictly_bounded(self):
        from recovery_policy import chapter_retry_delay
        self.assertEqual(chapter_retry_delay(1, visual_failure=True), 10)
        self.assertEqual(chapter_retry_delay(50, visual_failure=True), 45)
        self.assertEqual(chapter_retry_delay(50, visual_failure=False), 30)

    def test_visual_failure_classifier_walks_wrapped_exceptions(self):
        from recovery_policy import is_transient_visual_failure
        try:
            try:
                raise ValueError("archive visual timed out")
            except ValueError as inner:
                raise RuntimeError("chapter build failed") from inner
        except RuntimeError as error:
            self.assertTrue(is_transient_visual_failure(error))
        self.assertFalse(is_transient_visual_failure(ValueError("unrelated programming bug")))


if __name__ == "__main__":
    unittest.main()
