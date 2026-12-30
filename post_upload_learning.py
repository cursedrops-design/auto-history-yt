"""Post-upload Analytics refresh; deliberately separate from the core video renderer."""
import json
from pathlib import Path

from youtube_manager import get_recent_video_performance
from learning_engine import load_learning_history, append_learning_run


def main():
    checkpoint_path = Path("build_cache/checkpoint.json")
    if not checkpoint_path.is_file():
        raise SystemExit("Post-upload learning skipped: checkpoint artifact is missing.")
    checkpoint = json.loads(checkpoint_path.read_text(encoding="utf-8"))
    if checkpoint.get("state") != "complete" or not checkpoint.get("run_succeeded"):
        raise SystemExit("Post-upload learning skipped: production run is not marked successful.")
    if checkpoint.get("learning_refreshed"):
        print("[Learning] This upload already has a saved analytics refresh; skipping duplicate.")
        return
    performance = get_recent_video_performance()
    videos = performance.get("videos", []) if isinstance(performance, dict) else []
    if not videos:
        print("[Learning] Analytics returned no usable rows. Core production remains successful; saved history is unchanged.")
        return
    history = load_learning_history()
    video_id = checkpoint.get("video_id")
    already_saved = any(
        (run.get("next_video") or {}).get("video_id") == video_id
        for run in history.get("runs", [])
    )
    if already_saved:
        print(f"[Learning] Analytics for video {video_id} are already in learning_history.json.")
        return
    append_learning_run(
        history, performance,
        {
            "video_id": video_id,
            "topic": (checkpoint.get("blueprint") or {}).get("topic"),
            "title": (checkpoint.get("blueprint") or {}).get("youtube_title"),
            "chapter_count": len((checkpoint.get("blueprint") or {}).get("chapters", [])),
        },
    )
    checkpoint["learning_refreshed"] = True
    checkpoint_path.write_text(json.dumps(checkpoint, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[Learning] Saved {len(videos)} measured Analytics rows for the next documentary.")


if __name__ == "__main__":
    main()
