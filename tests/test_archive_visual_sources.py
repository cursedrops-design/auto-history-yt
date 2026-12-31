import unittest
from unittest.mock import Mock, patch

import archive_visual_sources as sources


class ArchiveVisualSourceTests(unittest.TestCase):
    def setUp(self):
        sources._SOURCE_CIRCUITS.clear()
        sources._WIKIMEDIA_COOLDOWN_UNTIL = 0.0

    def test_query_variants_remove_generic_words(self):
        variants = sources._query_variants(
            "The Antikythera Mechanism Ancient Greek Computer documentary",
            {"antikythera", "mechanism", "greek"},
        )
        self.assertEqual(variants[0], "Antikythera Mechanism Greek")
        self.assertNotIn("documentary", " ".join(variants).lower())

    def test_supplied_prompt_tokens_are_normalized_before_search(self):
        noisy = {"antikythera", "mechanism", "ancient", "computer", "unsolved", "secrets"}
        normalized = sources._tokens(" ".join(noisy))
        self.assertEqual(normalized, {"antikythera", "mechanism"})

    def test_openverse_accepts_only_cc0_or_public_domain_mark(self):
        response = Mock()
        response.status_code = 200
        response.json.return_value = {
            "results": [
                {
                    "title": "Antikythera mechanism",
                    "description": "Ancient Greek astronomical device",
                    "license": "cc-by",
                    "license_url": "https://creativecommons.org/licenses/by/4.0/",
                    "url": "https://example.test/by.jpg",
                },
                {
                    "title": "Antikythera mechanism",
                    "description": "Ancient Greek astronomical device",
                    "license": "cc0",
                    "license_url": "https://creativecommons.org/publicdomain/zero/1.0/",
                    "url": "https://example.test/cc0.jpg",
                    "foreign_landing_url": "https://example.test/item",
                },
            ]
        }
        with patch.object(sources.requests, "get", return_value=response) as get:
            with patch.object(sources, "_download_image", return_value=b"x" * 12000):
                found = sources._openverse(
                    ["Antikythera Mechanism"], {"antikythera", "mechanism"}
                )
        self.assertIsNotNone(found)
        self.assertEqual(found["source"], "Openverse")
        self.assertIn("cc0", found["rights"])
        self.assertTrue(found["content"])
        self.assertEqual(get.call_count, 1)

    def test_openverse_rate_limit_falls_through_without_sleeping(self):
        response = Mock()
        response.status_code = 429
        with patch.object(sources.requests, "get", return_value=response) as get:
            with patch.object(sources.time, "sleep"):
                self.assertIsNone(sources._openverse(["Antikythera"], {"antikythera"}))
        self.assertEqual(get.call_count, 1)

    def test_internet_archive_query_does_not_filter_on_invalid_image_mediatype(self):
        response = Mock()
        response.status_code = 200
        response.json.return_value = {"response": {"docs": []}}
        with patch.object(sources.requests, "get", return_value=response) as get:
            sources._internet_archive(["Antikythera Mechanism"], {"antikythera", "mechanism"})
        params = get.call_args.kwargs["params"]
        self.assertNotIn("mediatype:image", params["q"])

    def test_wikimedia_accepts_versioned_cc0_and_sends_user_agent(self):
        response = Mock()
        response.status_code = 200
        response.json.return_value = {
            "query": {
                "pages": {
                    "1": {
                        "title": "File:Antikythera mechanism.jpg",
                        "imageinfo": [{
                            "mime": "image/jpeg",
                            "url": "https://example.test/antikythera.jpg",
                            "extmetadata": {
                                "LicenseShortName": {"value": "CC0 1.0"},
                                "ImageDescription": {"value": "Ancient Greek mechanism"},
                            },
                        }],
                    }
                }
            }
        }
        with patch.object(sources.requests, "get", return_value=response) as get:
            with patch.object(sources, "_download_image", return_value=b"x" * 12000):
                found = sources._wikimedia(["Antikythera mechanism"], {"antikythera", "mechanism"})
        self.assertIsNotNone(found)
        self.assertEqual(found["source"], "Wikimedia Commons")
        self.assertTrue(get.call_args.kwargs["headers"]["User-Agent"])

    def test_source_queue_order_is_openverse_wikimedia_ia_then_loc(self):
        calls = []
        def record(source):
            def run(*args):
                calls.append(source)
                return None
            return run
        patches = [
            patch.object(sources, "_openverse", record("Openverse")),
            patch.object(sources, "_wikimedia", record("Wikimedia")),
            patch.object(sources, "_internet_archive", record("Internet Archive")),
            patch.object(sources, "_library_of_congress", record("LOC")),
        ]
        for item in patches:
            item.start()
        try:
            self.assertIsNone(sources.fetch_free_historical_image("Antikythera Mechanism"))
        finally:
            for item in reversed(patches):
                item.stop()
        self.assertEqual(calls, ["Openverse", "Wikimedia", "Internet Archive", "LOC"])

    def test_openverse_is_first_in_production_source_queue(self):
        calls = []
        with patch.object(sources, "_openverse", side_effect=lambda *a, **k: calls.append("Openverse")):
            with patch.object(sources, "_wikimedia", side_effect=lambda *a, **k: calls.append("Wikimedia")):
                with patch.object(sources, "_internet_archive", side_effect=lambda *a, **k: calls.append("Internet Archive")):
                    with patch.object(sources, "_library_of_congress", side_effect=lambda *a, **k: calls.append("LOC")):
                        sources.fetch_free_historical_image("Antikythera Mechanism")
        self.assertEqual(calls, ["Openverse", "Wikimedia", "Internet Archive", "LOC"])

    def test_download_cache_reuses_bytes_without_network(self):
        import tempfile
        payload = b"x" * 12000
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(sources, "ARCHIVE_CACHE_DIR", tmp):
                with patch.object(sources, "_get_with_backoff") as get:
                    first = Mock()
                    first.__enter__ = Mock(return_value=first)
                    first.__exit__ = Mock(return_value=False)
                    first.headers = {"Content-Type": "image/jpeg"}
                    first.iter_content.return_value = [payload]
                    get.return_value = first
                    self.assertEqual(sources._download_image("https://example.test/a.jpg"), payload)
                    self.assertEqual(sources._download_image("https://example.test/a.jpg"), payload)
                    self.assertEqual(get.call_count, 1)


    def test_wikimedia_download_429_stops_remaining_candidate_downloads(self):
        pages = {}
        for index in (1, 2):
            pages[str(index)] = {
                "title": f"File:Franklin expedition ship {index}.jpg",
                "imageinfo": [{
                    "mime": "image/jpeg",
                    "url": f"https://upload.wikimedia.org/example-{index}.jpg",
                    "extmetadata": {
                        "LicenseShortName": {"value": "Public domain"},
                        "ImageDescription": {"value": "Franklin expedition ship"},
                    },
                }],
            }
        response = Mock()
        response.status_code = 200
        response.json.return_value = {"query": {"pages": pages}}
        calls = []

        def rate_limited_download(url):
            calls.append(url)
            sources._WIKIMEDIA_COOLDOWN_UNTIL = 100
            return None

        with patch.object(sources, "_WIKIMEDIA_COOLDOWN_UNTIL", 0), \
             patch.object(sources.time, "monotonic", return_value=1), \
             patch.object(sources, "_get_with_backoff", return_value=response), \
             patch.object(sources, "_download_image", side_effect=rate_limited_download):
            found = sources._wikimedia(
                ["Franklin expedition"], {"franklin", "expedition"}
            )

        self.assertIsNone(found)
        self.assertEqual(len(calls), 1)

    def test_wikimedia_429_opens_cooldown(self):
        response = Mock(status_code=429, headers={"Retry-After": "1"})
        with patch.object(sources, "_WIKIMEDIA_COOLDOWN_UNTIL", 0), patch.object(sources.requests, "get", return_value=response) as get:
            self.assertEqual(sources._get_with_backoff("https://commons.wikimedia.org/w/api.php"), response)
            self.assertEqual(get.call_count, 1)


if __name__ == "__main__":
    unittest.main()
