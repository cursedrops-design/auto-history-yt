import unittest

from source_narration_fallback import build_source_backed_blocks, fetch_source_extracts


class FakeResponse:
    headers = {"Content-Type": "text/html; charset=utf-8"}

    def __init__(self, text):
        self.text = text

    def raise_for_status(self):
        return None


def page_text(title, paragraphs=36):
    body = "".join(
        f"<p>Paragraph {index} from {title} describes historical evidence, chronology, material culture, "
        f"settlement patterns, political developments, trade networks, archival records, and changing "
        "interpretations of the past across several generations.</p>"
        for index in range(paragraphs)
    )
    return f"<html><body><nav>Ignore navigation</nav><main><h1>{title}</h1>{body}</main><script>ignore()</script></body></html>"


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        if not self.responses:
            raise AssertionError("Unexpected public HTML request")
        return FakeResponse(self.responses.pop(0))


def search_html(*items):
    links = "".join(
        f'<a class="result__a" href="{url}">{title}</a>'
        for title, url in items
    )
    return f"<html><body>{links}</body></html>"


class SourceNarrationFallbackTests(unittest.TestCase):
    def test_builds_five_minute_script_from_no_key_public_html(self):
        session = FakeSession([
            search_html(
                ("Harappan Civilization", "https://www.nps.gov/example/harappa.htm"),
                ("Indus Valley", "https://www.loc.gov/item/indus-history/"),
                ("Dholavira", "https://www.archives.gov/example/dholavira.html"),
            ),
            page_text("Harappan Civilization"),
            page_text("Indus Valley"),
            page_text("Dholavira"),
        ])
        info = {"documentary_title": "Harappan history"}
        result = build_source_backed_blocks("Harappan Civilization", info, session=session)
        self.assertEqual(len(result["blocks"]), 7)
        self.assertTrue(result["partial"])
        self.assertTrue(result["source_backed"])
        self.assertFalse(result["ending_appended"])
        self.assertIn("no source API or API key", info["source_attribution"])
        self.assertEqual(len(session.calls), 4)
        self.assertEqual(session.calls[0][0], "https://html.duckduckgo.com/html/")
        for block in result["blocks"]:
            self.assertEqual(len(block["segments"]), 3)
            for segment in block["segments"]:
                self.assertGreaterEqual(len(segment["narration"].split()), 58)
                self.assertLessEqual(len(segment["narration"].split()), 60)

    def test_rejects_non_allowlisted_search_results(self):
        session = FakeSession([
            search_html(
                ("Untrusted page", "https://example.com/history"),
                ("Wikipedia API", "https://en.wikipedia.org/w/api.php"),
            ),
        ])
        with self.assertRaisesRegex(RuntimeError, "No usable no-key public HTML sources"):
            fetch_source_extracts("Unknown history", session=session)
        self.assertEqual(len(session.calls), 1)

    def test_preserves_existing_validated_batches(self):
        existing = [{
            "block_num": i,
            "segments": [{
                "narration": (f"Previously validated historical narration block {i}. " * 15).strip()
            } for _ in range(3)],
        } for i in (1, 2)]
        session = FakeSession([
            search_html(
                ("Harappan Civilization", "https://www.nps.gov/example/harappa.htm"),
                ("Indus Valley", "https://www.loc.gov/item/indus-history/"),
            ),
            page_text("Harappan Civilization"),
            page_text("Indus Valley"),
        ])
        result = build_source_backed_blocks(
            "Harappan Civilization", {"documentary_title": "Harappan history"},
            existing_blocks=existing, session=session
        )
        self.assertEqual(len(result["blocks"]), 7)
        self.assertEqual(result["blocks"][0], existing[0])
        self.assertEqual(result["blocks"][1], existing[1])

    def test_fails_closed_when_public_pages_cannot_supply_minimum(self):
        session = FakeSession([
            search_html(("Short page", "https://www.nps.gov/example/short.htm")),
            "<html><body><main><p>Only a few words.</p></main></body></html>",
            search_html(),
        ])
        with self.assertRaisesRegex(RuntimeError, "additional segments are required"):
            build_source_backed_blocks("Unknown topic", {"documentary_title": "Unknown"}, session=session)

    def test_tries_documentary_title_when_topic_search_is_empty(self):
        session = FakeSession([
            search_html(),
            search_html(("Harappan Civilization", "https://www.nps.gov/example/harappa.htm")),
            page_text("Harappan Civilization"),
        ])
        with self.assertRaisesRegex(RuntimeError, "additional segments are required"):
            build_source_backed_blocks(
                "Unmatched topic phrase", {"documentary_title": "Harappan history"},
                session=session
            )
        self.assertEqual(len(session.calls), 3)


if __name__ == "__main__":
    unittest.main()
