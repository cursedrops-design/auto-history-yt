import time
import random
from pathlib import Path
from googleapiclient.http import MediaFileUpload
from googleapiclient.errors import HttpError
from src.youtube.auth import get_youtube_service

# Strictly strip any accidental AI tags/branding
BANNED_TOKENS = {"#ai", "ai generated", "ai-generated", "#aivideo", "made with ai"}

def sanitize_text(text: str) -> str:
    cleaned = text
    for token in BANNED_TOKENS:
        cleaned = cleaned.replace(token, "").replace(token.upper(), "")
    return " ".join(cleaned.split()).strip()

def upload_video(
    video_path: Path,
    title: str,
    description: str,
    tags: list[str] | None = None,
    category_id: str = "27",  # Education / History & Folklore
    publish_at_iso: str | None = None,
    privacy_status: str = "private",
    max_retries: int = 5,
) -> str:
    youtube = get_youtube_service()
    safe_title = sanitize_text(title)[:100]
    safe_desc = sanitize_text(description)[:4900]
    safe_tags = [sanitize_text(t) for t in (tags or []) if sanitize_text(t)][:15]

    status_body = {
        "privacyStatus": "private" if publish_at_iso else privacy_status,
        "selfDeclaredMadeForKids": False,
    }
    if publish_at_iso:
        status_body["publishAt"] = publish_at_iso

    body = {
        "snippet": {
            "title": safe_title,
            "description": safe_desc,
            "tags": safe_tags,
            "categoryId": category_id,
            "defaultLanguage": "en",
            "defaultAudioLanguage": "en",
        },
        "status": status_body,
    }

    media = MediaFileUpload(str(video_path), chunksize=8 * 1024 * 1024, resumable=True, mimetype="video/mp4")
    request = youtube.videos().insert(part="snippet,status", body=body, media_body=media)

    response = None
    retry = 0
    while response is None:
        try:
            _, response = request.next_chunk()
        except HttpError as e:
            if e.resp.status in (500, 502, 503, 504) and retry < max_retries:
                retry += 1
                time.sleep((2 ** retry) + random.random())
            else:
                raise
    return response["id"]
