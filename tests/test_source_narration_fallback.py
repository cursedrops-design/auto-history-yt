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
    def __init__(self, pages):
        self.pages = pages
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return FakeResponse({"query": {"pages": self.pages}})


def source_page(pageid, title, words=700):
    # Distinct source text, with sentence punctuation retained by the chunker.
    text = " ".join(
        f"{title} records historical evidence, material culture, chronology, settlement patterns, and changing interpretations of the past."
        for _ in range(words // 16)
    )
    return {"pageid": pageid, "title": title, "extract": text}


class SourceNarrationFallbackTests(unittest.TestCase):
    def test_builds_five_minute_script_and_attributes_sources(self):
        session = FakeSession([
            source_page(1, "Harappan Civilization", 700),
            source_page(2, "Indus Valley Civilisation", 700),
            source_page(3, "Dholavira", 700),
        ])
        info = {"documentary_title": "Harappan history"}
        result = build_source_backed_blocks("Harappan Civilization", info, session=session)

        self.assertEqual(len(result["blocks"]), 7)
        self.assertTrue(result["partial"])
        self.assertTrue(result["source_backed"])
        self.assertFalse(result["ending_appended"])
        self.assertIn("Creative Commons", info["source_attribution"])
        self.assertEqual(len(session.calls), 1)
        for block in result["blocks"]:
            self.assertEqual(len(block["segments"]), 3)
            for segment in block["segments"]:
                self.assertGreaterEqual(len(segment["narration"].split()), 58)
                self.assertLessEqual(len(segment["narration"].split()), 60)

    def test_preserves_existing_validated_batches(self):
        existing = [{
            "block_num": i,
            "segments": [
                {"narration": ("Previously validated historical narration. " * 15).strip()}
                for _ in range(3)
            ],
        } for i in (1, 2)]
        session = FakeSession([
            source_page(1, "Harappan Civilization", 900),
            source_page(2, "Indus Valley Civilisation", 900),
        ])
        info = {"documentary_title": "Harappan history"}
        result = build_source_backed_blocks(
            "Harappan Civilization", info, existing_blocks=existing, session=session
        )
        self.assertEqual(len(result["blocks"]), 7)
        self.assertEqual(result["blocks"][0], existing[0])
        self.assertEqual(result["blocks"][1], existing[1])

    def test_fails_closed_when_sources_cannot_supply_minimum(self):
        session = FakeSession([{"pageid": 1, "title": "Short page", "extract": "Only a few words."}])
        with self.assertRaisesRegex(RuntimeError, "additional segments are required"):
            build_source_backed_blocks(
                "Unknown topic", {"documentary_title": "Unknown"}, session=session
            )


if __name__ == "__main__":
    unittest.main()
