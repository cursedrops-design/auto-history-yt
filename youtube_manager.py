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
        ],
    )
    creds.refresh(Request())
    youtube = build("youtube", "v3", credentials=creds)
    return youtube


def get_scheduled_publish_time_utc():
    """Use one fixed daily publish time without performance-based scheduling."""
    now = datetime.datetime.now(datetime.timezone.utc)
    target = now.replace(hour=17, minute=0, second=0, microsecond=0)
    if target <= now + datetime.timedelta(minutes=30):
        target += datetime.timedelta(days=1)
    return target.strftime("%Y-%m-%dT%H:%M:%SZ")


def _find_existing_run_upload(youtube, run_marker):
    """Find a previously accepted upload by its private run marker to prevent duplicates."""
    if not run_marker:
        return None
    try:
        channel = youtube.channels().list(part="contentDetails", mine=True).execute()
        items = channel.get("items", [])
        if not items:
            return None
        uploads_playlist = items[0].get("contentDetails", {}).get("relatedPlaylists", {}).get("uploads")
        if not uploads_playlist:
            return None
        playlist = youtube.playlistItems().list(
            part="contentDetails", playlistId=uploads_playlist, maxResults=50
        ).execute()
        ids = [
            item.get("contentDetails", {}).get("videoId")
            for item in playlist.get("items", [])
            if item.get("contentDetails", {}).get("videoId")
        ]
        for offset in range(0, len(ids), 50):
            response = youtube.videos().list(
                part="snippet,status", id=",".join(ids[offset:offset + 50])
            ).execute()
            for video in response.get("items", []):
                description = video.get("snippet", {}).get("description", "")
                if run_marker in description:
                    print(f"[Upload Recovery] Found existing upload for this run: {video['id']}")
                    return video["id"]
    except Exception as exc:
        raise RuntimeError(
            "Could not safely check for an existing upload for this run. "
            "Refusing to start a second upload until duplicate status is known."
        ) from exc
    return None


def _verify_scheduled_video(youtube, video_id, publish_at):
    last_error = None
    for attempt in range(1, 6):
        try:
            result = youtube.videos().list(part="snippet,status", id=video_id).execute()
            items = result.get("items", [])
            if not items:
                raise RuntimeError(f"YouTube did not return video {video_id} for verification.")
            status = items[0].get("status", {})
            actual_publish_at = status.get("publishAt")
            if status.get("privacyStatus") != "private" or not actual_publish_at:
                raise RuntimeError(
                    f"Video {video_id} exists but is not confirmed as privately scheduled "
                    f"(privacyStatus={status.get('privacyStatus')}, publishAt={actual_publish_at})."
                )
            print(f"[Verified] Video {video_id} is private and scheduled for {actual_publish_at}.")
            return actual_publish_at
        except Exception as exc:
            last_error = exc
            if attempt < 5:
                wait_seconds = min(60, 5 * attempt)
                print(f"[Verification Retry {attempt}/5] {exc}; retrying in {wait_seconds}s.")
                time.sleep(wait_seconds)
    raise RuntimeError(f"YouTube upload could not be verified as scheduled: {last_error}") from last_error

def upload_and_schedule_movie(video_path, title, description, tags, run_marker=None):
    youtube = get_youtube_services()
    publish_at = get_scheduled_publish_time_utc()
    marker = f"<!-- auto-history-yt-run:{run_marker} -->" if run_marker else ""
    full_description = (description or "").strip()
    if marker and marker not in full_description:
        available = max(0, 5000 - len(marker) - 2)
        full_description = full_description[:available].rstrip() + "\n\n" + marker

    existing_video_id = _find_existing_run_upload(youtube, marker)
    if existing_video_id:
        _verify_scheduled_video(youtube, existing_video_id, publish_at)
        return existing_video_id

    body = {
        "snippet": {
            "title": title[:100],
            "description": full_description[:5000],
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

    media = MediaFileUpload(video_path, chunksize=8 * 1024 * 1024, resumable=True)
    request = youtube.videos().insert(part="snippet,status", body=body, media_body=media)
    print(f"[Upload] Starting resumable upload for: {title}")
    response = None
    retries = 0
    while response is None:
        try:
            status, response = request.next_chunk()
            if status:
                print(f"[Upload] Progress: {int(status.progress() * 100)}%")
            retries = 0
        except Exception as exc:
            retries += 1
            # Permanent client-side errors should not be retried blindly.
            status_code = getattr(getattr(exc, "resp", None), "status", None)
            if status_code and 400 <= int(status_code) < 500 and int(status_code) != 429:
                raise RuntimeError(
                    f"YouTube rejected the upload with HTTP {status_code}; "
                    "this is not a transient network error."
                ) from exc
            if retries > 12:
                raise RuntimeError(
                    f"YouTube resumable upload failed after 12 recovery attempts: {exc}"
                ) from exc
            wait_seconds = min(180, 10 * (2 ** min(retries - 1, 4)))
            print(
                f"[Upload Retry {retries}/12] Transient upload error: {exc}. "
                f"Retrying in {wait_seconds}s using the same resumable session."
            )
            time.sleep(wait_seconds)

    video_id = response.get("id") if isinstance(response, dict) else None
    if not video_id:
        raise RuntimeError("YouTube upload response did not contain a video ID.")
    _verify_scheduled_video(youtube, video_id, publish_at)
    print(f"[Success] Video ID {video_id} uploaded and its scheduled status verified.")
    return video_id
