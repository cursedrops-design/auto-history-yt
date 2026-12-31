"""Narration-length checks and deterministic normalization for generated scripts."""

import re

MIN_SEGMENT_WORDS = 58
MAX_SEGMENT_WORDS = 60


def normalize_narration_length(narration, context="narration"):
    """Trim overlong model output to the 60-word ceiling; never pad short output."""
    text = " ".join(str(narration or "").split())
    words = text.split()
    if len(words) > MAX_SEGMENT_WORDS:
        words = words[:MAX_SEGMENT_WORDS]
        text = " ".join(words).rstrip(" ,;:-")
        if text and text[-1] not in ".!?":
            text += "."
    count = len(text.split())
    if count < MIN_SEGMENT_WORDS:
        raise ValueError(
            f"{context} must contain {MIN_SEGMENT_WORDS}–{MAX_SEGMENT_WORDS} words "
            f"after normalization; received {count}."
        )
    return text


def validate_narration_length(narration, context="narration"):
    """Reject underwritten narration before expensive rendering."""
    words = len(str(narration or "").split())
    if not MIN_SEGMENT_WORDS <= words <= MAX_SEGMENT_WORDS:
        raise ValueError(
            f"{context} must contain {MIN_SEGMENT_WORDS}–{MAX_SEGMENT_WORDS} words; "
            f"received {words}."
        )
    return words
