"""Automatic 90-minute to 11-hour runtime planning and fail-closed audio checks."""
import math

MIN_DOCUMENTARY_SECONDS = 90 * 60
MAX_DOCUMENTARY_SECONDS = 11 * 60 * 60
WORDS_PER_MINUTE_PLANNING_RATE = 145
WORDS_PER_SEGMENT = 59
SEGMENTS_PER_BATCH = 3


def normalize_target_minutes(value):
    """Validate/clamp an AI-selected runtime to the allowed documentary window."""
    try:
        minutes = int(round(float(value)))
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("AI target runtime must be a numeric minute value.") from exc
    return max(90, min(660, minutes))


def calculate_batch_count(target_duration_minutes):
    """Calculate variable internal batches; these never become visible chapters."""
    minutes = normalize_target_minutes(target_duration_minutes)
    required_words = minutes * WORDS_PER_MINUTE_PLANNING_RATE
    words_per_batch = WORDS_PER_SEGMENT * SEGMENTS_PER_BATCH
    return math.ceil(required_words / words_per_batch)


def validate_audio_duration(actual_seconds):
    """Fail before visual rendering/upload if actual TTS duration is outside policy."""
    try:
        duration = float(actual_seconds)
    except (TypeError, ValueError, OverflowError) as exc:
        raise RuntimeError("[Duration Preflight] Narration audio duration is invalid.") from exc
    if not math.isfinite(duration) or duration <= 0:
        raise RuntimeError("[Duration Preflight] Narration audio duration is missing or invalid.")
    if duration < MIN_DOCUMENTARY_SECONDS:
        raise RuntimeError(
            f"[Duration Preflight] Only {duration / 60:.1f} minutes of actual narration audio; "
            "minimum is 90 minutes. Refusing to render/upload an undersized documentary."
        )
    if duration > MAX_DOCUMENTARY_SECONDS:
        raise RuntimeError(
            f"[Duration Preflight] Actual narration audio is {duration / 3600:.2f} hours; "
            "maximum is 11 hours. Refusing to render/upload an oversized documentary."
        )
    return duration
