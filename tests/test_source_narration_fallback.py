import unittest

from source_narration_fallback import build_source_backed_blocks


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self.payload


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        payload = self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]
        return FakeResponse(payload)


def source_page(pageid, title, words=700):
    text = " ".join(
        f"In source passage {index}, {title} records historical evidence, material culture, chronology, settlement patterns, and changing interpretations of the past."
        for index in range(words // 18)
    )
    return {"pageid": pageid, "title": title, "extract": text}


def pages_payload(pages):
    return {"query": {"pages": pages}}


class SourceNarrationFallbackTests(unittest.TestCase):
    def test_builds_five_minute_script_and_attributes_sources(self):
        session = FakeSession([pages_payload([
            source_page(1, "Harappan Civilization", 700),
            source_page(2, "Indus Valley Civilisation", 700),
            source_page(3, "Dholavira", 700),
        ])])
        info = {"documentary_title": "Harappan history"}
        result = build_source_backed_blocks("Harappan Civilization", info, session=session)

        self.assertEqual(len(result["blocks"]), 7)
        self.assertTrue(result["partial"])
        self.assertTrue(result["source_backed"])
        self.assertFalse(result["ending_appended"])
        self.assertIn("Creative Commons", info["source_attribution"])
        self.assertEqual(len(session.calls), 1)
        self.assertEqual(session.calls[0][1]["params"]["gsrsearch"], "Harappan Civilization")
        for block in result["blocks"]:
            self.assertEqual(len(block["segments"]), 3)
            for segment in block["segments"]:
                self.assertGreaterEqual(len(segment["narration"].split()), 58)
                self.assertLessEqual(len(segment["narration"].split()), 60)

    def test_uses_title_when_topic_search_has_no_results(self):
        session = FakeSession([
            pages_payload([]),
            pages_payload([source_page(1, "Harappan Civilization", 1800)]),
        ])
        info = {"documentary_title": "Harappan history"}
        result = build_source_backed_blocks("Very specific phrase with no exact match", info, session=session)
        self.assertEqual(len(result["blocks"]), 7)
        self.assertEqual(len(session.calls), 2)
        self.assertEqual(session.calls[1][1]["params"]["gsrsearch"], "Harappan history")

    def test_preserves_existing_validated_batches(self):
        existing = [{
            "block_num": i,
            "segments": [
                {"narration": ("Previously validated historical narration. " * 15).strip()}
                for _ in range(3)
            ],
        } for i in (1, 2)]
        session = FakeSession([pages_payload([
            source_page(1, "Harappan Civilization", 900),
            source_page(2, "Indus Valley Civilisation", 900),
        ])])
        info = {"documentary_title": "Harappan history"}
        result = build_source_backed_blocks(
            "Harappan Civilization", info, existing_blocks=existing, session=session
        )
        self.assertEqual(len(result["blocks"]), 7)
        self.assertEqual(result["blocks"][0], existing[0])
        self.assertEqual(result["blocks"][1], existing[1])

    def test_fails_closed_when_sources_cannot_supply_minimum(self):
        session = FakeSession([pages_payload([
            {"pageid": 1, "title": "Short page", "extract": "Only a few words."}
        ])])
        with self.assertRaisesRegex(RuntimeError, "additional segments are required"):
            build_source_backed_blocks(
                "Unknown topic", {"documentary_title": "Unknown"}, session=session
            )

    def test_accepts_dictionary_pages_response(self):
        session = FakeSession([{"query": {"pages": {"1": source_page(1, "Harappan Civilization", 1800)}}}])
        result = build_source_backed_blocks(
            "Harappan Civilization", {"documentary_title": "Harappan history"}, session=session
        )
        self.assertEqual(len(result["blocks"]), 7)


if __name__ == "__main__":
    unittest.main()
