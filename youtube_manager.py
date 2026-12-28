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
    Analyzes last 14 days of audience activity to find peak viewing hour.
    Falls back to 16:00 UTC (Peak US Morning + Europe Evening for Global English audience).
    """
    best_hour_utc = 16
    try:
        end_date = datetime.date.today().isoformat()
        start_date = (datetime.date.today() - datetime.timedelta(days=14)).isoformat()
        report = analytics.reports().query(
            ids="channel==MINE",
            startDate=start_date,
            endDate=end_date,
            metrics="views,estimatedMinutesWatched",
            dimensions="day",
            sort="-estimatedMinutesWatched",
        ).execute()
        rows = report.get("rows", [])
        if rows:
            top_day = rows[0][0]
            weekday = datetime.date.fromisoformat(top_day).weekday()
            best_hour_utc = 15 if weekday in (5, 6) else 17
            print(f"[Analytics] Peak engagement detected on {top_day}. Scheduling for {best_hour_utc}:00 UTC.")
    except Exception as e:
        print(f"[Analytics Fallback] Using Global English Prime Time ({best_hour_utc}:00 UTC). Reason: {e}")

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
