from datetime import datetime, timedelta, timezone
from src.config import DEFAULT_PEAK_UTC_HOURS, DAILY_SHORTS_COUNT
from src.youtube.auth import get_analytics_service

def get_global_peak_utc_slots(count: int = DAILY_SHORTS_COUNT) -> list[str]:
    """
    Computes optimal UTC publishAt ISO timestamps for English-speaking global viewers.
    Falls back to DEFAULT_PEAK_UTC_HOURS until enough analytics data exists.
    """
    hours = list(DEFAULT_PEAK_UTC_HOURS)
    try:
        analytics = get_analytics_service()
        end_date = datetime.now(timezone.utc).date()
        start_date = end_date - timedelta(days=28)
        resp = analytics.reports().query(
            ids="channel==MINE",
            startDate=start_date.isoformat(),
            endDate=end_date.isoformat(),
            metrics="views",
            dimensions="country",
            sort="-views",
            maxResults=10,
        ).execute()
        rows = resp.get("rows", [])
        if rows:
            # Map top English markets to balanced UTC peak windows
            top_countries = [r[0] for r in rows]
            if any(c in ("US", "CA") for c in top_countries):
                hours = [15, 18, 21, 23, 1]
            if any(c in ("GB", "IE") for c in top_countries):
                hours[1] = 17
            if "AU" in top_countries:
                hours[0] = 9
    except Exception:
        pass

    now = datetime.now(timezone.utc)
    slots = []
    for h in sorted(hours[:count]):
        candidate = now.replace(hour=h, minute=0, second=0, microsecond=0)
        if candidate <= now + timedelta(minutes=20):
            candidate += timedelta(days=1)
        slots.append(candidate.strftime("%Y-%m-%dT%H:%M:%SZ"))
    return slots
