import os
import unittest
from unittest.mock import Mock, patch

from ai_horde_text import ANONYMOUS_API_KEY, generate_horde_text


class AIHordeTextTests(unittest.TestCase):
    def test_uses_documented_anonymous_key_when_secret_is_missing(self):
        accepted = Mock(status_code=202)
        accepted.json.return_value = {"id": "request-123"}
        completed = Mock(status_code=200, ok=True)
        completed.json.return_value = {
            "done": True,
            "faulted": False,
            "generations": [{"text": '{"ok": true}', "state": "ok", "model": "test-model"}],
        }
        with patch.dict(os.environ, {}, clear=True):
            with patch("requests.post", return_value=accepted) as post:
                with patch("requests.get", return_value=completed) as get:
                    with patch("requests.delete") as delete:
                        with patch("ai_horde_text.time.monotonic", return_value=100.0):
                            result = generate_horde_text("write JSON", timeout_seconds=3)
        self.assertEqual(result, '{"ok": true}')
        self.assertEqual(post.call_args.kwargs["headers"]["apikey"], ANONYMOUS_API_KEY)
        self.assertEqual(ANONYMOUS_API_KEY, "0000000000")
        connect_timeout, read_timeout = post.call_args.kwargs["timeout"]
        self.assertLessEqual(connect_timeout + read_timeout, 1.2)
        self.assertFalse(post.call_args.kwargs["json"]["slow_workers"])\n        self.assertEqual(post.call_args.kwargs["json"]["params"]["max_length"], 512)
        self.assertTrue(post.call_args.kwargs["json"]["allow_downgrade"])
        self.assertIn("/v2/generate/text/status/request-123", get.call_args.args[0])
        delete.assert_not_called()

    def test_registered_key_takes_precedence(self):
        accepted = Mock(status_code=202)
        accepted.json.return_value = {"id": "request-456"}
        completed = Mock(status_code=200, ok=True)
        completed.json.return_value = {
            "done": True,
            "faulted": False,
            "generations": [{"text": '{"ok": true}', "state": "ok"}],
        }
        with patch.dict(os.environ, {"AI_HORDE_API_KEY": "registered-key"}):
            with patch("requests.post", return_value=accepted) as post:
                with patch("requests.get", return_value=completed):
                    with patch("ai_horde_text.time.monotonic", return_value=100.0):
                        generate_horde_text("write JSON", timeout_seconds=3)
        self.assertEqual(post.call_args.kwargs["headers"]["apikey"], "registered-key")


if __name__ == "__main__":
    unittest.main()
