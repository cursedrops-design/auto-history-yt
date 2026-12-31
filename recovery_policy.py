"""Bounded retry policy for continuous documentary production."""

MAX_DOCUMENTARY_ATTEMPTS = 5
MAX_VISUAL_RETRY_DELAY_SECONDS = 45
MAX_OTHER_RETRY_DELAY_SECONDS = 30


def is_transient_visual_failure(error):
    """Identify renderer/source failures without treating arbitrary bugs as transient."""
    pending = [error]
    seen = set()
    while pending:
        current = pending.pop()
        if current is None or id(current) in seen:
            continue
        seen.add(id(current))
        message = str(current).lower()
        if "visual_renderers_failed" in message:
            return True
        if any(marker in message for marker in (
            "http 429", "http 500", "http 502", "http 503", "http 504",
            "readtimeout", "connecttimeout", "connectionerror", "temporarily unavailable",
            "provider circuit open", "archive visual",
        )):
            return True
        cause = getattr(current, "__cause__", None)
        context = getattr(current, "__context__", None)
        if cause is not None:
            pending.append(cause)
        if context is not None:
            pending.append(context)
    return False


def documentary_retry_delay(attempt, visual_failure=False):
    """Return bounded exponential delay for a 1-based full-documentary retry."""
    try:
        attempt = max(1, min(10, int(attempt)))
    except (TypeError, ValueError, OverflowError):
        attempt = 1
    if visual_failure:
        return min(MAX_VISUAL_RETRY_DELAY_SECONDS, 10 * (2 ** (attempt - 1)))
    return min(MAX_OTHER_RETRY_DELAY_SECONDS, 8 * (2 ** (attempt - 1)))
