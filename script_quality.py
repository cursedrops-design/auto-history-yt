"""Narration-length checks to make the 2.5–3 hour runtime achievable by design."""

MIN_SEGMENT_WORDS = 58
MAX_SEGMENT_WORDS = 60


def validate_narration_length(narration, context="narration"):
    """Reject underwritten/overwritten narration before expensive rendering."""
    words = len(str(narration or "").split())
    if not MIN_SEGMENT_WORDS <= words <= MAX_SEGMENT_WORDS:
        raise ValueError(
            f"{context} must contain {MIN_SEGMENT_WORDS}–{MAX_SEGMENT_WORDS} words; "
            f"received {words}."
        )
    return words
