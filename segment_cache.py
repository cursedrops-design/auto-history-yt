"""Content-addressed cache validation for narration and rendered segments."""
import hashlib
import json


def _signature(payload):
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def voice_cache_signature(narration, emotion):
    return _signature({
        "narration": " ".join(str(narration or "").split()),
        "emotion": str(emotion or "solemn"),
        "voice_profile_version": 1,
    })


def segment_cache_signature(segment, topic, documentary_title):
    return _signature({
        "topic": str(topic or ""),
        "documentary_title": str(documentary_title or ""),
        "narration": " ".join(str((segment or {}).get("narration") or "").split()),
        "emotion": str((segment or {}).get("emotion") or "solemn"),
        "visual_type": str((segment or {}).get("visual_type") or "VFX_SCENE"),
        "visual_query": str((segment or {}).get("visual_query") or ""),
        "render_profile_version": 3,
    })


def cache_metadata_matches(metadata_path, expected_signature):
    try:
        with open(metadata_path, "r", encoding="utf-8") as handle:
            metadata = json.load(handle)
        return metadata.get("signature") == expected_signature
    except (OSError, ValueError, TypeError, AttributeError):
        return False
