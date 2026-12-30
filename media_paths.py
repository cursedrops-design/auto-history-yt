"""Shared media path resolution for checkpointed audio files."""
import os


def resolve_audio_path(path, allow_missing=False):
    """Resolve audio across .mp3/.wav; missing TTS output always targets MP3."""
    root, ext = os.path.splitext(path)
    candidates = [path]
    if ext.lower() in {".mp3", ".wav"}:
        other = ".wav" if ext.lower() == ".mp3" else ".mp3"
        candidates.append(root + other)
    for candidate in candidates:
        if os.path.isfile(candidate) and os.path.getsize(candidate) > 1000:
            return candidate
    if allow_missing:
        return root + ".mp3" if ext.lower() in {".mp3", ".wav"} else path
    raise FileNotFoundError(f"Audio file is missing or empty (.mp3/.wav checked): {path}")
