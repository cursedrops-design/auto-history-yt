"""Bounded retry policy for documentary chapter failures."""

def is_transient_visual_failure(error):
    """Visual-source exhaustion is retryable because free providers can recover."""
    return "VISUAL_RENDERERS_FAILED" in str(error)


def chapter_retry_delay(attempt, visual_failure=False):
    """Return bounded backoff seconds for a 1-based chapter retry attempt."""
    attempt = max(1, int(attempt))
    if visual_failure:
        return min(180, 30 * (2 ** (attempt - 1)))
    return min(180, 15 * (2 ** (attempt - 1)))
