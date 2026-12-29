import os
import time
import datetime
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

CLIENT_ID = os.environ.get("YT_CLIENT_ID")
CLIENT_SECRET = os.environ.get("YT_CLIENT_SECRET")
REFRESH_TOKEN = os.environ.get("YT_REFRESH_TOKEN")


def get_youtube_services():
    creds = Credentials(
        token=None,
        refresh_token=REFRESH_TOKEN,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=CLIENT_ID,
        client_secret=CLIENT_SECRET,
        scopes=[
            "https://www.googleapis.com/auth/youtube.upload",
            "https://www.googleapis.com/auth/youtube.readonly",
            "https://www.googleapis.com/auth/yt-analytics.readonly",
        ],
    )
    creds.refresh(Request())
    youtube = build("youtube", "v3", credentials=creds)
    analytics = build("youtubeAnalytics", "v2", credentials=creds)
    return youtube, analytics


def get_best_publish_time_utc(analytics):
    """
    Uses the last 14 days of YouTube Analytics to choose a publish-time
    heuristic. Fails closed if Analytics cannot be read, rather than silently
    scheduling at an arbitrary fallback time.
    """
    end_date = datetime.datetime.now(datetime.timezone.utc).date()
    start_date = end_date - datetime.timedelta(days=14)

    try:
        youtube, analytics = get_youtube_services()
        report = analytics.reports().query(
            ids="channel==MINE",
            startDate=start_date.isoformat(),
            endDate=end_date.isoformat(),
            metrics="views,estimatedMinutesWatched",
            dimensions="day",
            sort="-estimatedMinutesWatched",
        ).execute()
    except Exception as exc:
        raise RuntimeError(
            "YouTube Analytics could not be read. Check that YT_REFRESH_TOKEN "
            "was created with the required YouTube Analytics authorization "
            "and that the channel has report data. Refusing to use a silent "
            "fallback publish time."
        ) from exc

    rows = report.get("rows", [])
    if not rows:
        raise RuntimeError(
            "YouTube Analytics returned no daily report rows for the last 14 "
            "days. Refusing to guess a publish time; check channel analytics "
            "availability and authorization."
        )

    top_day = rows[0][0]
    weekday = datetime.date.fromisoformat(top_day).weekday()
    best_hour_utc = 15 if weekday in (5, 6) else 17
    print(
        f"[Analytics] Highest watch-time day in the last 14 days: "
        f"{top_day}. Applying {best_hour_utc}:00 UTC publish-time heuristic."
    )

    now = datetime.datetime.now(datetime.timezone.utc)
    target = now.replace(hour=best_hour_utc, minute=0, second=0, microsecond=0)
    if target <= now + datetime.timedelta(minutes=30):
        target += datetime.timedelta(days=1)
    return target.strftime("%Y-%m-%dT%H:%M:%SZ")


def upload_and_schedule_movie(video_path, title, description, tags):
    youtube, analytics = get_youtube_services()
    publish_at = get_best_publish_time_utc(analytics)

    body = {
        "snippet": {
            "title": title[:100],
            "description": description[:5000],
            "tags": tags,
            "categoryId": "27",
            "defaultLanguage": "en",
            "defaultAudioLanguage": "en",
        },
        "status": {
            "privacyStatus": "private",
            "publishAt": publish_at,
            "selfDeclaredMadeForKids": False,
        },
    }

    media = MediaFileUpload(video_path, chunksize=50 * 1024 * 1024, resumable=True)
    request = youtube.videos().insert(part="snippet,status", body=body, media_body=media)

    print(f"[Upload] Starting upload for: {title}")
    response = None
    retries = 0
    while response is None:
        try:
            status, response = request.next_chunk()
            if status:
                print(f"[Upload] Progress: {int(status.progress() * 100)}%")
            retries = 0
        except Exception as e:
            retries += 1
            if retries > 8:
                raise e
            print(f"[Upload Retry {retries}/8] Network hiccup: {e}. Retrying in 15s...")
            time.sleep(15)

    video_id = response.get("id")
    print(f"[Success] Video ID {video_id} uploaded and scheduled for {publish_at}!")
    return video_id

def get_recent_video_performance(days=90, limit=50):
    """
    Read existing channel Analytics for individual videos. Uses the same
    YouTube OAuth credentials/scopes already required by this project.
    Returns an empty dataset when the channel has no report rows yet.
    """
    end_date = datetime.datetime.now(datetime.timezone.utc).date()
    start_date = end_date - datetime.timedelta(days=days)
    metrics = (
        "views,estimatedMinutesWatched,averageViewDuration,"
        "averageViewPercentage,likes,comments,shares,subscribersGained"
    )

    try:
        youtube, analytics = get_youtube_services()
        report = analytics.reports().query(
            ids="channel==MINE",
            startDate=start_date.isoformat(),
            endDate=end_date.isoformat(),
            metrics=metrics,
            dimensions="video",
            sort="-estimatedMinutesWatched",
            maxResults=limit,
        ).execute()
        headers = [column.get("name") for column in report.get("columnHeaders", [])]
        rows = report.get("rows", []) or []
        raw_records = [dict(zip(headers, row)) for row in rows]
        video_ids = [str(row.get("video")) for row in raw_records if row.get("video")]

        details = {}
        for offset in range(0, len(video_ids), 50):
            batch = video_ids[offset:offset + 50]
            if not batch:
                continue
            response = youtube.videos().list(
                part="snippet,statistics",
                id=",".join(batch),
                maxResults=len(batch),
            ).execute()
            for item in response.get("items", []):
                details[item["id"]] = item

        videos = []
        for row in raw_records:
            video_id = str(row.get("video") or "")
            item = details.get(video_id, {})
            snippet = item.get("snippet", {})
            record = {"videoId": video_id, "title": snippet.get("title", video_id)}
            for metric in (
                "views", "estimatedMinutesWatched", "averageViewDuration",
                "averageViewPercentage", "likes", "comments", "shares", "subscribersGained",
            ):
                try:
                    record[metric] = float(row.get(metric, 0) or 0)
                except (TypeError, ValueError):
                    record[metric] = 0
            record["publishedAt"] = snippet.get("publishedAt")
            videos.append(record)

        print(
            f"[Learning] Retrieved {len(videos)} video-level Analytics rows "
            f"from {start_date.isoformat()} through {end_date.isoformat()}."
        )
        return {
            "period_start": start_date.isoformat(),
            "period_end": end_date.isoformat(),
            "videos": videos,
        }
    except Exception as exc:
        print(
            "[Learning] Video-level Analytics unavailable; the pipeline will "
            f"use its last saved snapshot or a neutral baseline. Details: {exc}"
        )
        return {
            "period_start": start_date.isoformat(),
            "period_end": end_date.isoformat(),
            "videos": [],
        }
