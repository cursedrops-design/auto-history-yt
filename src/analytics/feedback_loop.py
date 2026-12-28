from datetime import datetime, timedelta, timezone
from src.youtube.auth import get_analytics_service
from src.utils.db import get_conn

def run_performance_review() -> dict:
    """Pulls last 7 days metrics and stores prompt/pacing optimization rules."""
    summary = {"reviewed": 0, "rules_updated": []}
    try:
        analytics = get_analytics_service()
        end_date = datetime.now(timezone.utc).date()
        start_date = end_date - timedelta(days=7)
        resp = analytics.reports().query(
            ids="channel==MINE",
            startDate=start_date.isoformat(),
            endDate=end_date.isoformat(),
            metrics="views,averageViewPercentage",
            dimensions="video",
            sort="-views",
            maxResults=25,
        ).execute()
        rows = resp.get("rows", [])
        summary["reviewed"] = len(rows)

        with get_conn() as conn:
            avg_apv = sum(r[2] for r in rows) / len(rows) if rows else 0.0
            for video_id, views, apv in rows:
                conn.execute(
                    "INSERT INTO performance_logs (video_id, views, avg_percentage_viewed) VALUES (?, ?, ?)",
                    (video_id, int(views), float(apv)),
                )
            if rows and avg_apv < 65.0:
                rule = "Open immediately with a sharper conflict in the first 1.8 seconds. Cut scene duration to 2.5 seconds."
                conn.execute(
                    "INSERT OR REPLACE INTO prompt_overrides (rule_key, rule_text, updated_at) VALUES ('hook_pacing', ?, CURRENT_TIMESTAMP)",
                    (rule,),
                )
                summary["rules_updated"].append("hook_pacing")
    except Exception as e:
        summary["error"] = str(e)
    return summary

def get_active_overrides() -> str:
    with get_conn() as conn:
        rows = conn.execute("SELECT rule_text FROM prompt_overrides").fetchall()
    return " ".join(r["rule_text"] for r in rows)
