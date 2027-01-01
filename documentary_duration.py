"""Automatic documentary runtime planning with a five-minute minimum and no configured maximum."""
import math

MIN_DOCUMENTARY_SECONDS = 5 * 60
WORDS_PER_MINUTE_PLANNING_RATE = 145
WORDS_PER_SEGMENT = 59
SEGMENTS_PER_BATCH = 3


def normalize_target_minutes(value):
    """Validate an AI-selected runtime; enforce only the five-minute minimum."""
    try:
        minutes = int(round(float(value)))
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("AI target runtime must be a numeric minute value.") from exc
    return max(5, minutes)


def calculate_batch_count(target_duration_minutes):
    """Calculate variable internal batches; these never become visible chapters."""
    minutes = normalize_target_minutes(target_duration_minutes)
    required_words = minutes * WORDS_PER_MINUTE_PLANNING_RATE
    words_per_batch = WORDS_PER_SEGMENT * SEGMENTS_PER_BATCH
    return math.ceil(required_words / words_per_batch)


def validate_audio_duration(actual_seconds):
    """Fail before upload only when actual TTS duration is below the five-minute minimum."""
    try:
        duration = float(actual_seconds)
    except (TypeError, ValueError, OverflowError) as exc:
        raise RuntimeError("[Duration Preflight] Narration audio duration is invalid.") from exc
    if not math.isfinite(duration) or duration <= 0:
        raise RuntimeError("[Duration Preflight] Narration audio duration is missing or invalid.")
    if duration < MIN_DOCUMENTARY_SECONDS:
        raise RuntimeError(
            f"[Duration Preflight] Only {duration / 60:.1f} minutes of actual narration audio; "
            "minimum is 5 minutes. Refusing to render/upload an undersized documentary."
        )
    return duration
