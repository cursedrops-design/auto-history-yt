"""Fail-closed validation for the final continuous documentary MP4."""
import json
import math
import os
import subprocess

MIN_DOCUMENTARY_SECONDS = 90 * 60
MAX_DOCUMENTARY_SECONDS = 11 * 60 * 60


def validate_final_documentary(path):
    """Require a valid 90-minute to 11-hour MP4 with both video and audio streams."""
    if not os.path.isfile(path) or os.path.getsize(path) < 1_000_000:
        raise RuntimeError("[Final Quality Gate] Final MP4 is missing or implausibly small.")
    try:
        probe = subprocess.run(
            [
                "ffprobe", "-v", "error", "-show_entries",
                "format=duration:stream=codec_type", "-of", "json", path,
            ],
            capture_output=True, text=True, check=True, timeout=90,
        )
        metadata = json.loads(probe.stdout or "{}")
        duration = float((metadata.get("format") or {}).get("duration") or 0)
        streams = metadata.get("streams") or []
    except Exception as exc:
        raise RuntimeError(
            f"[Final Quality Gate] ffprobe could not verify duration/audio/video ({type(exc).__name__})."
        ) from exc
    if not math.isfinite(duration) or duration <= 0:
        raise RuntimeError("[Final Quality Gate] MP4 duration is missing or invalid.")
    has_video = any(item.get("codec_type") == "video" for item in streams)
    has_audio = any(item.get("codec_type") == "audio" for item in streams)
    if not has_video or not has_audio:
        raise RuntimeError(
            f"[Final Quality Gate] MP4 must contain video and audio streams "
            f"(video={has_video}, audio={has_audio})."
        )
    if not MIN_DOCUMENTARY_SECONDS <= duration <= MAX_DOCUMENTARY_SECONDS:
        raise RuntimeError(
            f"[Final Quality Gate] Documentary duration {duration / 60:.1f} minutes is outside "
            "the required 90–660 minute range; refusing YouTube upload."
        )
    print(
        f"[Final Quality Gate] Verified duration={duration / 60:.1f} minutes, "
        "video=true, audio=true; upload may proceed."
    )
    return duration
