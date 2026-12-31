"""Provider retry classification for free-tier AI failover."""

def is_daily_quota_exhausted(error):
    """Return True only for provider errors that cannot recover by short retry.

    Gemini's daily free-tier request cap commonly reports RESOURCE_EXHAUSTED
    with a reset window measured in hours. Retrying every narration segment
    wastes time and repeats requests while the daily cap is still closed.
    """
    pending = [error]
    seen = set()
    while pending:
        current = pending.pop()
        if current is None or id(current) in seen:
            continue
        seen.add(id(current))
        message = str(current).lower()
        daily_markers = (
            "per day limit exceeded",
            "requests_per_day",
            "daily quota",
            "daily request limit",
            "resets in ",
        )
        if any(marker in message for marker in daily_markers):
            return True
        cause = getattr(current, "__cause__", None)
        context = getattr(current, "__context__", None)
        if cause is not None:
            pending.append(cause)
        if context is not None:
            pending.append(context)
    return False
