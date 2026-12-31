"""Fail-closed validation for the final long-form documentary MP4."""
import json
import os
import subprocess

MIN_DOCUMENTARY_SECONDS = 150 * 60
MAX_DOCUMENTARY_SECONDS = 180 * 60

MIN_DOCUMENTARY_SECONDS = 150 * 60
MAX_DOCUMENTARY_SECONDS = 180 * 60


def validate_final_documentary(path):
    """Fail closed unless the assembled movie is 2.5–3 hours and contains an audio stream."""
    if not os.path.isfile(path) or os.path.getsize(path) < 1000000:
        raise RuntimeError("[Final Quality Gate] Final MP4 is missing or implausibly small.")
    try:
        probe = subprocess.run(
            [
                "ffprobe", "-v", "error", "-show_entries",
                "format=duration:stream=codec_type", "-of", "json", path,
            ],
            capture_output=True, text=True, check=True, timeout=60,
        )
        metadata = json.loads(probe.stdout or "{}")
        duration = float((metadata.get("format") or {}).get("duration") or 0)
        streams = metadata.get("streams") or []
    except Exception as exc:
        raise RuntimeError(
            f"[Final Quality Gate] ffprobe could not verify duration/audio ({type(exc).__name__})."
        ) from exc
    has_video = any(item.get("codec_type") == "video" for item in streams)
    has_audio = any(item.get("codec_type") == "audio" for item in streams)
    if not has_video or not has_audio:
        raise RuntimeError(
            f"[Final Quality Gate] MP4 must contain video and narration/audio streams "
            f"(video={has_video}, audio={has_audio})."
        )
    if not MIN_DOCUMENTARY_SECONDS <= duration <= MAX_DOCUMENTARY_SECONDS:
        raise RuntimeError(
            f"[Final Quality Gate] Documentary duration {duration / 60:.1f} minutes is outside "
            "the required 150–180 minute range; refusing YouTube upload."
        )
    print(
        f"[Final Quality Gate] Verified duration={duration / 60:.1f} minutes, "
        "video=true, audio=true; upload may proceed."
    )
    return duration
