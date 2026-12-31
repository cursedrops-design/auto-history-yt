import unittest

from ai_retry_policy import is_daily_quota_exhausted


class DailyQuotaClassificationTests(unittest.TestCase):
    def test_gemini_free_tier_daily_cap_is_non_retryable(self):
        error = (
            "429 RESOURCE_EXHAUSTED: quota exceeded for metric "
            "generate_content_free_tier_requests; per day limit exceeded; "
            "please retry in 20h1m54s"
        )
        self.assertTrue(is_daily_quota_exhausted(error))

    def test_daily_quota_phrase_is_case_insensitive(self):
        self.assertTrue(is_daily_quota_exhausted("DAILY QUOTA EXHAUSTED"))

    def test_short_window_rate_limit_remains_retryable(self):
        error = "429 RESOURCE_EXHAUSTED: requests per minute limit; retry in 12s"
        self.assertFalse(is_daily_quota_exhausted(error))

    def test_transient_server_error_is_not_daily_quota(self):
        self.assertFalse(is_daily_quota_exhausted("503 UNAVAILABLE: high demand"))

    def test_exception_cause_is_inspected(self):
        try:
            try:
                raise ValueError("per day limit exceeded")
            except ValueError as inner:
                raise RuntimeError("provider request failed") from inner
        except RuntimeError as error:
            self.assertTrue(is_daily_quota_exhausted(error))


if __name__ == "__main__":
    unittest.main()
