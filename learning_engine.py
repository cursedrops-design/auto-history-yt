import json
import os
from datetime import datetime, timezone
from statistics import median

HISTORY_FILE = "learning_history.json"
MAX_RUNS = 30


def load_learning_history():
    if not os.path.exists(HISTORY_FILE):
        return {"runs": []}
    try:
        with open(HISTORY_FILE, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        if isinstance(data, dict) and isinstance(data.get("runs"), list):
            return data
    except (OSError, json.JSONDecodeError) as exc:
        print(f"[Learning] Could not read prior learning history: {exc}")
    return {"runs": []}


def _number(item, key):
    try:
        return float(item.get(key, 0) or 0)
    except (TypeError, ValueError, AttributeError):
        return 0.0


def build_learning_brief(performance, history):
    """Turn real YouTube Analytics measurements into cautious, evidence-based creative guidance."""
    videos = performance.get("videos", []) if isinstance(performance, dict) else []
    source = "live YouTube Analytics (last 90 days)"

    if not videos:
        previous_runs = history.get("runs", []) if isinstance(history, dict) else []
        for run in reversed(previous_runs):
            snapshot = run.get("analytics_snapshot", {})
            saved_videos = snapshot.get("videos", []) if isinstance(snapshot, dict) else []
            if saved_videos:
                videos = saved_videos
                source = "last saved YouTube Analytics snapshot"
                break

    if not videos:
        return (
            "No usable per-video Analytics rows are available yet. Do not pretend to know "
            "which topics performed best. Use a balanced, high-quality documentary baseline, "
            "avoid topics in the used-topic exclusion list, and begin collecting evidence."
        )

    eligible = [v for v in videos if _number(v, "views") >= 5]
    if not eligible:
        eligible = videos

    watch_values = [_number(v, "averageViewDuration") for v in eligible]
    retention_values = [_number(v, "averageViewPercentage") for v in eligible]
    engagement_values = [
        ((_number(v, "likes") + _number(v, "comments") + _number(v, "shares")) /
         max(_number(v, "views"), 1)) * 100
        for v in eligible
    ]

    ranked = sorted(eligible, key=lambda v: _number(v, "estimatedMinutesWatched"), reverse=True)
    top = ranked[:5]
    weak = sorted(
        eligible,
        key=lambda v: (_number(v, "averageViewPercentage"), _number(v, "averageViewDuration"))
    )[:3]

    def describe(video):
        views = int(_number(video, "views"))
        engagement = (
            (_number(video, "likes") + _number(video, "comments") + _number(video, "shares")) /
            max(views, 1)
        ) * 100
        return {
            "title": str(video.get("title") or video.get("videoId") or "Untitled video")[:110],
            "views": views,
            "watch_minutes": round(_number(video, "estimatedMinutesWatched"), 1),
            "average_view_duration_seconds": round(_number(video, "averageViewDuration"), 1),
            "average_view_percentage": round(_number(video, "averageViewPercentage"), 1),
            "engagement_percent": round(engagement, 2),
        }

    summary = {
        "data_source": source,
        "videos_analyzed": len(eligible),
        "median_average_view_duration_seconds": round(median(watch_values), 1),
        "median_average_view_percentage": round(median(retention_values), 1),
        "median_engagement_percent": round(median(engagement_values), 2),
        "top_by_total_watch_time": [describe(v) for v in top],
        "lowest_retention_examples": [describe(v) for v in weak],
    }

    return (
        "Measured channel performance summary (not guesses):\n"
        + json.dumps(summary, ensure_ascii=False, indent=2)
        + "\nUse these measurements carefully. Total watch minutes favor videos with more views, "
          "so compare retention and engagement as well. Treat small-view samples as weak evidence. "
          "Carry forward storytelling/topic patterns only when supported by multiple metrics. "
          "Improve weak retention with a clearer opening, earlier context and stakes, tighter "
          "transitions, varied visuals and meaningful chapter payoffs. Do not use clickbait, "
          "invent facts, repeat a prior topic, or claim a causal lesson from correlation."
    )


def append_learning_run(history, analytics_snapshot, next_video):
    runs = history.get("runs", []) if isinstance(history, dict) else []
    runs.append({
        "analyzed_at": datetime.now(timezone.utc).isoformat(),
        "analytics_snapshot": analytics_snapshot if isinstance(analytics_snapshot, dict) else {"videos": []},
        "next_video": next_video,
    })
    with open(HISTORY_FILE, "w", encoding="utf-8") as handle:
        json.dump({"runs": runs[-MAX_RUNS:]}, handle, ensure_ascii=False, indent=2)
