import os
import unittest
from unittest.mock import Mock, patch

from ai_horde_text import generate_horde_text


class AIHordeTextTests(unittest.TestCase):
    def test_missing_key_skips_without_network(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(RuntimeError, "AI_HORDE_API_KEY"):
                generate_horde_text("prompt")

    def test_submits_and_reads_completed_free_worker_result(self):
        accepted = Mock(status_code=202)
        accepted.json.return_value = {"id": "request-123"}
        completed = Mock(status_code=200, ok=True)
        completed.json.return_value = {
            "done": True,
            "faulted": False,
            "generations": [{"text": '{"ok": true}', "state": "ok", "model": "test-model"}],
        }
        with patch.dict(os.environ, {"AI_HORDE_API_KEY": "test-key"}):
            with patch("requests.post", return_value=accepted) as post:
                with patch("requests.get", return_value=completed) as get:
                    with patch("requests.delete") as delete:
                        with patch("ai_horde_text.time.monotonic", return_value=100.0):
                            result = generate_horde_text("write JSON", timeout_seconds=3)
        self.assertEqual(result, '{"ok": true}')
        self.assertIn("/v2/generate/text/async", post.call_args.args[0])
        connect_timeout, read_timeout = post.call_args.kwargs["timeout"]
        self.assertLessEqual(connect_timeout + read_timeout, 3.0)
        self.assertTrue(post.call_args.kwargs["json"]["slow_workers"])
        self.assertTrue(post.call_args.kwargs["json"]["allow_downgrade"])
        self.assertIn("/v2/generate/text/status/request-123", get.call_args.args[0])
        delete.assert_not_called()


if __name__ == "__main__":
    unittest.main()
