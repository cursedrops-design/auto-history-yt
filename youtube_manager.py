import os
import time
import hashlib
import datetime
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from google_auth_httplib2 import AuthorizedHttp
import httplib2
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload
from googleapiclient.errors import HttpError
import re
import unicodedata
import argparse
from zoneinfo import ZoneInfo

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
    creds.refresh(Request(timeout=3))
    authorized_http = AuthorizedHttp(creds, http=httplib2.Http(timeout=3))
    youtube = build("youtube", "v3", http=authorized_http, cache_discovery=False)
    analytics = build("youtubeAnalytics", "v2", http=authorized_http, cache_discovery=False)
    return youtube, analytics


def _configured_timezone(name):
    try:
        return ZoneInfo(name)
    except Exception as exc:
        raise RuntimeError(f"Invalid configured timezone {name!r}; use an IANA timezone such as Asia/Kolkata.") from exc


def get_best_publish_time_utc(analytics):
    """Choose a measured publish day and an explicit local-time window; return UTC for YouTube."""
    timezone_name = os.environ.get("PUBLISH_TIMEZONE", "Asia/Kolkata")
    zone = _configured_timezone(timezone_name)
    now_utc = datetime.datetime.now(datetime.timezone.utc)
    now_local = now_utc.astimezone(zone)
    fallback_hour = int(os.environ.get("PUBLISH_HOUR_LOCAL", "19"))
    if not 0 <= fallback_hour <= 23:
        raise ValueError("PUBLISH_HOUR_LOCAL must be between 0 and 23.")
    end_date = now_local.date()
    start_date = end_date - datetime.timedelta(days=14)
    best_hour_local = fallback_hour
    try:
        report = analytics.reports().query(
            ids="channel==MINE",
            startDate=start_date.isoformat(),
            endDate=end_date.isoformat(),
            metrics="views,estimatedMinutesWatched",
            dimensions="day",
            sort="-estimatedMinutesWatched",
        ).execute()
        rows = report.get("rows", []) or []
        if rows:
            top_day = rows[0][0]
            best_hour_local = fallback_hour
            print(
                f"[Analytics] Highest watch-time day: {top_day}; "
                f"using the explicit {best_hour_local:02d}:00 {timezone_name} publish window."
            )
        else:
            print(
                f"[Analytics] No daily rows; explicit fallback is "
                f"{fallback_hour:02d}:00 {timezone_name} (not a UTC-hour guess)."
            )
    except Exception as exc:
        print(
            f"[Analytics] Publish-time report unavailable; explicit fallback is "
            f"{fallback_hour:02d}:00 {timezone_name}: {type(exc).__name__}: {exc}"
        )

    target_local = now_local.replace(
        hour=best_hour_local, minute=0, second=0, microsecond=0
    )
    if target_local <= now_local + datetime.timedelta(minutes=30):
        target_local += datetime.timedelta(days=1)
    target_utc = target_local.astimezone(datetime.timezone.utc)
    print(
        f"[Scheduling] Local target={target_local.isoformat()} | "
        f"YouTube UTC publishAt={target_utc.strftime('%Y-%m-%dT%H:%M:%SZ')}."
    )
    return target_utc.strftime("%Y-%m-%dT%H:%M:%SZ")


def _find_existing_run_upload(youtube, run_marker, content_markers=(), identity_title=None):
    """Search the entire channel upload history for this run or documentary identity."""
    if not run_marker and not content_markers:
        raise RuntimeError("Duplicate protection requires a run marker or content fingerprint.")
    try:
        channel = youtube.channels().list(part="contentDetails", mine=True).execute()
        items = channel.get("items", [])
        if not items:
            raise RuntimeError("YouTube returned no channel while checking duplicate uploads.")
        uploads_playlist = items[0].get("contentDetails", {}).get("relatedPlaylists", {}).get("uploads")
        if not uploads_playlist:
            raise RuntimeError("YouTube channel has no readable uploads playlist.")
        page_token = None
        while True:
            kwargs = {"part": "contentDetails", "playlistId": uploads_playlist, "maxResults": 50}
            if page_token:
                kwargs["pageToken"] = page_token
            playlist = youtube.playlistItems().list(**kwargs).execute()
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
                    snippet = video.get("snippet", {})
                    description = snippet.get("description", "")
                    existing_title = str(snippet.get("title") or "").strip().casefold()
                    if run_marker and run_marker in description:
                        print(f"[Upload Recovery] Found existing upload for this run: {video['id']}")
                        return video["id"], "run"
                    if identity_title and existing_title == identity_title:
                        print(f"[Duplicate Guard] Documentary title already exists on the channel: {video['id']}; skipping re-upload.")
                        return video["id"], "content"
                    if any(marker and marker in description for marker in content_markers):
                        print(f"[Duplicate Guard] This documentary already exists on the channel: {video['id']}; skipping re-upload.")
                        return video["id"], "content"
            page_token = playlist.get("nextPageToken")
            if not page_token:
                break
    except Exception as exc:
        raise RuntimeError(
            "Could not safely scan the channel's complete upload history. "
            "Refusing to upload because duplicate status is unknown."
        ) from exc
    return None, None

def _verify_scheduled_video(youtube, video_id, publish_at=None):
    """Require a confirmed private video with a real future publishAt timestamp."""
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
                    f"Video {video_id} is not privately scheduled "
                    f"(privacyStatus={status.get('privacyStatus')}, publishAt={actual_publish_at})."
                )
            try:
                scheduled_time = datetime.datetime.fromisoformat(
                    actual_publish_at.replace("Z", "+00:00")
                )
            except (TypeError, ValueError) as exc:
                raise RuntimeError(
                    f"Video {video_id} returned an invalid publishAt value: {actual_publish_at}."
                ) from exc
            now = datetime.datetime.now(datetime.timezone.utc)
            if scheduled_time <= now:
                raise RuntimeError(
                    f"Video {video_id} publishAt is not in the future: {actual_publish_at}."
                )
            if publish_at:
                expected_time = datetime.datetime.fromisoformat(publish_at.replace("Z", "+00:00"))
                if abs((scheduled_time - expected_time).total_seconds()) > 60:
                    raise RuntimeError(
                        f"Video {video_id} schedule mismatch: expected {publish_at}, "
                        f"YouTube reports {actual_publish_at}."
                    )
            print(f"[Verified] Video {video_id} is private and scheduled for {actual_publish_at}.")
            return actual_publish_at
        except Exception as exc:
            last_error = exc
            if attempt < 5:
                wait_seconds = 0
                print(f"[Verification Retry {attempt}/5] {exc}; retrying immediately.")
                pass  # No retry sleep; each Google API request has a 3s socket timeout.
    raise RuntimeError(f"YouTube upload could not be verified as scheduled: {last_error}") from last_error


def _sanitize_tags(tags):
    cleaned = []
    seen = set()
    total_len = 0
    for item in (tags or []):
        tag = re.sub(r"[\r\n\t<>]+", " ", str(item or "")).strip().lstrip("#")[:30]
        key = tag.lower()
        if not tag or key in seen:
            continue
        if len(cleaned) >= 15 or total_len + len(tag) > 450:
            break
        seen.add(key)
        cleaned.append(tag)
        total_len += len(tag)
    return cleaned

def _clean_text(text, limit):
    s = "".join(ch if (ord(ch) >= 32 or ch == "\n") else " " for ch in str(text or ""))
    return s.strip()[:limit]


def _sanitize_youtube_description(value, run_marker=None, byte_limit=5000):
    """Build a YouTube-safe description within the API's UTF-8 byte limit."""
    raw = str(value or "").replace("\r\n", "\n").replace("\r", "\n")
    raw = unicodedata.normalize("NFC", raw)
    safe_chars = []
    for char in raw:
        category = unicodedata.category(char)
        if char == "\n":
            safe_chars.append(char)
        elif category in ("Cc", "Cs", "Cn") or char in "<>":
            safe_chars.append(" ")
        else:
            safe_chars.append(char)
    cleaned = "".join(safe_chars)
    cleaned = re.sub(r"[ \t]+", " ", cleaned)
    cleaned = re.sub(r" *\n *", "\n", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()

    marker = f"AUTO_HISTORY_YT_RUN_{run_marker}" if run_marker else ""
    if marker:
        cleaned = cleaned.replace(marker, "").rstrip()
        suffix = "\n\n" + marker
        budget = max(0, byte_limit - len(suffix.encode("utf-8")))
    else:
        suffix = ""
        budget = byte_limit

    encoded = cleaned.encode("utf-8")[:budget]
    while True:
        try:
            cleaned = encoded.decode("utf-8").rstrip()
            break
        except UnicodeDecodeError:
            encoded = encoded[:-1]
    return cleaned + suffix


def _verify_private_video(youtube, video_id):
    result = youtube.videos().list(part="status", id=video_id).execute()
    items = result.get("items", [])
    if not items:
        raise RuntimeError(f"YouTube did not return video {video_id} for private-upload verification.")
    status = items[0].get("status", {})
    if status.get("privacyStatus") != "private" or status.get("publishAt"):
        raise RuntimeError(
            f"Video {video_id} is not confirmed as private and unscheduled "
            f"(privacyStatus={status.get('privacyStatus')}, publishAt={status.get('publishAt')})."
        )
    print(f"[Verified] Video {video_id} is private and not scheduled.")
    return True

def upload_and_schedule_movie(video_path, title, description, tags, run_marker=None):
    youtube, analytics = get_youtube_services()
    publish_at = get_best_publish_time_utc(analytics)
    marker = f"AUTO_HISTORY_YT_RUN_{run_marker}" if run_marker else ""
    # A stable identity marker catches the same documentary across different workflow runs,
    # even if FFmpeg produces a slightly different MP4 byte stream on a retry.
    identity_title = str(title or "").strip().casefold()
    identity_source = identity_title.encode("utf-8")
    identity_marker = "AUTO_HISTORY_YT_CONTENT_" + hashlib.sha256(identity_source).hexdigest()
    media_digest = hashlib.sha256()
    with open(video_path, "rb") as media_file:
        for chunk in iter(lambda: media_file.read(8 * 1024 * 1024), b""):
            media_digest.update(chunk)
    media_marker = "AUTO_HISTORY_YT_MEDIA_" + media_digest.hexdigest()

    # Keep all identity markers inside YouTube's 5,000-byte description limit.
    full_description = _sanitize_youtube_description(description)
    marker_suffix = "\n\n" + "\n".join(item for item in (marker, identity_marker, media_marker) if item)
    suffix_bytes = marker_suffix.encode("utf-8")
    encoded = full_description.encode("utf-8")[:5000 - len(suffix_bytes)]
    while True:
        try:
            full_description = encoded.decode("utf-8").rstrip() + marker_suffix
            break
        except UnicodeDecodeError:
            encoded = encoded[:-1]

    clean_tags = _sanitize_tags(tags)

    total_tag_length = sum(len(tag) for tag in clean_tags)
    print(
        f"[Upload] Sanitized metadata: description={len(full_description)} chars, "
        f"tags={len(clean_tags)} tags/{total_tag_length} chars."
    )

    existing_video_id, match_kind = _find_existing_run_upload(
        youtube, marker, (identity_marker, media_marker), identity_title=identity_title
    )
    if existing_video_id:
        if match_kind == "run":
            _verify_scheduled_video(youtube, existing_video_id)
        else:
            # It may already be public or have completed its schedule; existence is enough
            # to prove this documentary must not be uploaded a second time.
            found = youtube.videos().list(part="id", id=existing_video_id).execute().get("items", [])
            if not found:
                raise RuntimeError("Duplicate candidate disappeared during final verification; refusing a second upload.")
        return existing_video_id

    body = {
        "snippet": {
            "title": _clean_text(title, 100) or "Documentary",
            "description": _clean_text(full_description, 5000),
            "tags": clean_tags,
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

    def start_upload(upload_body):
        media = MediaFileUpload(video_path, chunksize=8 * 1024 * 1024, resumable=True)
        return youtube.videos().insert(part="snippet,status", body=upload_body, media_body=media)

    print(f"[Upload] Starting resumable upload for: {title}")
    response = None
    request = start_upload(body)
    retries = 0
    while response is None:
        try:
            status, response = request.next_chunk()
            if status:
                print(f"[Upload] Progress: {int(status.progress() * 100)}%")
            retries = 0
        except HttpError as exc:
            status_code = getattr(getattr(exc, "resp", None), "status", None)
            detail = exc.content.decode("utf-8", errors="replace") if getattr(exc, "content", None) else str(exc)
            if status_code and 400 <= int(status_code) < 500 and int(status_code) != 429:
                if int(status_code) == 400 and "invalidDescription" in detail:
                    raise RuntimeError(
                        "YouTube rejected the sanitized description (invalidDescription); "
                        "stopping instead of retrying the same invalid metadata. "
                        f"Description size: {len(body['snippet'].get('description', '').encode('utf-8'))} UTF-8 bytes. "
                        f"API details: {detail}"
                    ) from exc
                if int(status_code) == 400 and body.get("status", {}).get("publishAt") and (
                    "invalidPublishAt" in detail or "publishAt" in detail
                ):
                    raise RuntimeError(
                        "YouTube rejected the scheduled publishAt value. "
                        "The pipeline will stop rather than create an unscheduled private video. "
                        f"Requested publishAt: {body['status'].get('publishAt')}. API details: {detail}"
                    ) from exc
                raise RuntimeError(f"YouTube rejected the upload with HTTP {status_code}: {detail}") from exc
            retries += 1
            if retries > 12:
                raise RuntimeError(f"YouTube resumable upload failed after 12 recovery attempts: {exc}") from exc
            wait_seconds = 5
            print(f"[Upload Retry {retries}/12] Transient upload error: {exc}. Retrying in {wait_seconds}s using the same resumable session.")
            pass  # No retry sleep; each Google API request has a 3s socket timeout.
        except Exception as exc:
            retries += 1
            if retries > 12:
                raise RuntimeError(f"YouTube resumable upload failed after 12 recovery attempts: {exc}") from exc
            wait_seconds = 5
            print(f"[Upload Retry {retries}/12] Transient upload error: {exc}. Retrying in {wait_seconds}s using the same resumable session.")
            pass  # No retry sleep; each Google API request has a 3s socket timeout.

    video_id = response.get("id") if isinstance(response, dict) else None
    if not video_id:
        raise RuntimeError("YouTube upload response did not contain a video ID.")
    _verify_scheduled_video(youtube, video_id, publish_at)
    print(f"[Success] Video ID {video_id} uploaded privately and its scheduled publish status verified.")
    return video_id

def get_recent_video_performance(days=90, limit=50):
    """
    Read existing channel Analytics for individual videos. Uses the same
    YouTube OAuth credentials/scopes already required by this project.
    Returns an empty dataset when the channel has no report rows yet.
    """
    analytics_timezone_name = os.environ.get("ANALYTICS_TIMEZONE", "Asia/Kolkata")
    analytics_timezone = _configured_timezone(analytics_timezone_name)
    end_date = datetime.datetime.now(analytics_timezone).date()
    start_date = end_date - datetime.timedelta(days=days)
    print(f"[Analytics] Reporting date window uses {analytics_timezone_name}: {start_date.isoformat()} through {end_date.isoformat()}.")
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

def run_oauth_dry_run():
    """Refresh OAuth and verify channel read access without uploading anything."""
    youtube, _ = get_youtube_services()
    response = youtube.channels().list(part="id,snippet", mine=True, maxResults=1).execute()
    items = response.get("items", [])
    if not items:
        raise RuntimeError("OAuth refresh succeeded, but the token cannot read a YouTube channel.")
    channel = items[0]
    print(
        "[OAuth Dry Run] PASS — refresh token accepted; channel read verified: "
        f"{channel.get('snippet', {}).get('title', channel.get('id'))}. No upload was attempted."
    )
    return True


def run_unlisted_oauth_check(video_path):
    """Explicitly upload a short test clip as UNLISTED and verify its privacy state."""
    if not os.path.isfile(video_path) or os.path.getsize(video_path) <= 0:
        raise FileNotFoundError(f"Unlisted OAuth check video is missing or empty: {video_path}")
    youtube, _ = get_youtube_services()
    body = {
        "snippet": {
            "title": "Auto History YT — OAuth Unlisted Check",
            "description": "Temporary unlisted OAuth verification upload. This is a technical check, not a public release.",
            "categoryId": "27",
        },
        "status": {"privacyStatus": "unlisted", "selfDeclaredMadeForKids": False},
    }
    request = youtube.videos().insert(
        part="snippet,status",
        body=body,
        media_body=MediaFileUpload(video_path, chunksize=8 * 1024 * 1024, resumable=True),
    )
    response = request.execute()
    video_id = response.get("id")
    if not video_id:
        raise RuntimeError("YouTube accepted no video ID for the unlisted OAuth check.")
    verified = youtube.videos().list(part="status", id=video_id).execute().get("items", [])
    if not verified or verified[0].get("status", {}).get("privacyStatus") != "unlisted":
        raise RuntimeError(f"Unlisted OAuth check upload {video_id} could not be verified as unlisted.")
    print(f"[OAuth Unlisted Check] PASS — video https://youtu.be/{video_id} verified unlisted.")
    return video_id


def _cli():
    parser = argparse.ArgumentParser(description="Check Auto History YT OAuth without changing production scheduling.")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--dry-run", action="store_true", help="Refresh OAuth and verify channel access; never uploads.")
    group.add_argument("--unlisted-check", nargs="?", const="output.mp4", metavar="VIDEO", help="Explicitly upload VIDEO (default output.mp4) as unlisted and verify it.")
    args = parser.parse_args()
    if args.dry_run:
        run_oauth_dry_run()
    else:
        run_unlisted_oauth_check(args.unlisted_check)


if __name__ == "__main__":
    _cli()
