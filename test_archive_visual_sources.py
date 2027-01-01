import unittest
from unittest.mock import Mock, patch

import archive_visual_sources as sources


class PublicHtmlVisualSourceTests(unittest.TestCase):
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

    def test_only_public_archive_html_hosts_are_allowed(self):
        self.assertTrue(sources._allowed_public_page("https://www.loc.gov/item/abc/"))
        self.assertTrue(sources._allowed_public_page("https://archive.org/details/example"))
        self.assertTrue(sources._allowed_public_page("https://commons.wikimedia.org/wiki/File:Example.jpg"))
        self.assertFalse(sources._allowed_public_page("https://example.com/image.jpg"))
        self.assertFalse(sources._allowed_public_page("http://loc.gov/item/abc/"))

    def test_search_result_parser_unwraps_and_filters_domains(self):
        response = Mock(status_code=200)
        response.text = (
            '<a href="/l/?uddg=https%3A%2F%2Fwww.loc.gov%2Fitem%2Fabc%2F">LOC</a>'
            '<a href="https://example.com/private">Other</a>'
        )
        with patch.object(sources, "_get_with_backoff", return_value=response):
            pages = sources._html_search_pages("Antikythera")
        self.assertEqual(pages, ["https://www.loc.gov/item/abc/"])

    def test_html_page_requires_explicit_public_domain_rights(self):
        response = Mock(status_code=200)
        response.text = (
            '<html><head><meta property="og:title" content="Antikythera device">'
            '<meta property="og:image" content="https://images.loc.gov/a.jpg"></head>'
            '<body><p>No known copyright restrictions.</p></body></html>'
        )
        with patch.object(sources, "_get_with_backoff", return_value=response):
            record = sources._page_image_candidates("https://www.loc.gov/item/abc/")
        self.assertIsNotNone(record)
        self.assertEqual(record["title"], "Antikythera device")
        self.assertEqual(record["images"], ["https://images.loc.gov/a.jpg"])

    def test_html_page_without_rights_statement_is_rejected(self):
        response = Mock(status_code=200)
        response.text = (
            '<meta property="og:image" content="https://images.loc.gov/a.jpg">'
            '<p>Historical photograph.</p>'
        )
        with patch.object(sources, "_get_with_backoff", return_value=response):
            self.assertIsNone(sources._page_image_candidates("https://www.loc.gov/item/abc/"))

    def test_public_html_archive_returns_rights_checked_image(self):
        with patch.object(sources, "_html_search_pages", return_value=["https://www.loc.gov/item/abc/"]):
            with patch.object(sources, "_page_image_candidates", return_value={
                "title": "Antikythera mechanism",
                "rights": "public domain",
                "images": ["https://images.loc.gov/a.jpg"],
                "source_url": "https://www.loc.gov/item/abc/",
            }):
                with patch.object(sources, "_download_image", return_value=b"x" * 12000):
                    found = sources._public_html_archive(["Antikythera"], {"antikythera"})
        self.assertIsNotNone(found)
        self.assertEqual(found["source"], "www.loc.gov")
        self.assertEqual(len(found["content"]), 12000)

    def test_no_source_api_endpoints_remain_in_visual_module(self):
        with open(sources.__file__, encoding="utf-8") as source_file:
            source = source_file.read()
        for endpoint in (
            "api.openverse.org", "commons.wikimedia.org/w/api.php",
            "loc.gov/search/", "archive.org/advancedsearch.php",
            "archive.org/metadata/",
        ):
            self.assertNotIn(endpoint, source)

    def test_network_retry_exhaustion_returns_none(self):
        import requests
        with patch.object(sources.requests, "get", side_effect=requests.ConnectionError("offline")):
            self.assertIsNone(sources._get_with_backoff("https://example.org/image.jpg"))

    def test_image_download_cache_reuses_bytes_without_network(self):
        import tempfile
        payload = b"x" * 12000
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(sources, "ARCHIVE_CACHE_DIR", tmp):
                with patch.object(sources, "_get_with_backoff") as get:
                    response = Mock()
                    response.__enter__ = Mock(return_value=response)
                    response.__exit__ = Mock(return_value=False)
                    response.headers = {"Content-Type": "image/jpeg"}
                    response.iter_content.return_value = [payload]
                    get.return_value = response
                    self.assertEqual(sources._download_image("https://images.loc.gov/a.jpg"), payload)
                    self.assertEqual(sources._download_image("https://images.loc.gov/a.jpg"), payload)
                    self.assertEqual(get.call_count, 1)

    def test_documentary_retry_backoff_is_strictly_bounded(self):
        from recovery_policy import documentary_retry_delay
        self.assertEqual(documentary_retry_delay(1, visual_failure=True), 5)
        self.assertEqual(documentary_retry_delay(50, visual_failure=True), 5)
        self.assertEqual(documentary_retry_delay(50, visual_failure=False), 5)

    def test_visual_failure_classifier_walks_wrapped_exceptions(self):
        from recovery_policy import is_transient_visual_failure
        try:
            try:
                raise ValueError("archive visual timed out")
            except ValueError as inner:
                raise RuntimeError("documentary build failed") from inner
        except RuntimeError as error:
            self.assertTrue(is_transient_visual_failure(error))
        self.assertFalse(is_transient_visual_failure(ValueError("unrelated programming bug")))


if __name__ == "__main__":
    unittest.main()
