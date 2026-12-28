import os
import json
import asyncio
import subprocess
import edge_tts
from gtts import gTTS
from PIL import Image, ImageDraw, ImageFont
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload
from googleapiclient.errors import HttpError

USED_TOPICS_FILE = "used_topics.json"


def load_used_topics():
    if not os.path.exists(USED_TOPICS_FILE):
        with open(USED_TOPICS_FILE, "w", encoding="utf-8") as f:
            json.dump([], f)
        return []
    with open(USED_TOPICS_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def mark_topic_used(topic_id):
    used = load_used_topics()
    if topic_id not in used:
        used.append(topic_id)
        with open(USED_TOPICS_FILE, "w", encoding="utf-8") as f:
            json.dump(used, f, indent=2)


async def _edge_tts_save(text, out_path, voice):
    communicate = edge_tts.Communicate(text, voice, rate="+5%")
    await communicate.save(out_path)


def generate_expressive_voice(text, out_mp3, voice="en-US-BrianMultilingualNeural"):
    if os.path.exists(out_mp3) and os.path.getsize(out_mp3) > 2000:
        return out_mp3
    try:
        asyncio.run(_edge_tts_save(text, out_mp3, voice))
    except Exception:
        tts = gTTS(text=text, lang="en")
        tts.save(out_mp3)
    return out_mp3


def add_rhythmic_sub_bass_and_ducking(video_mp4, final_mp4):
    res = subprocess.run([
        "ffmpeg", "-y",
        "-i", video_mp4,
        "-f", "lavfi", "-i", "sine=frequency=55:sample_rate=44100",
        "-filter_complex",
        "[1:a]volume=0.06,tremolo=f=1.8:d=0.7[bg];[0:a][bg]amix=inputs=2:duration=first:dropout_transition=2[aout]",
        "-map", "0:v", "-map", "[aout]",
        "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
        final_mp4
    ], capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"FFmpeg sub-bass mix failed:\n{res.stderr}")
    return final_mp4


def concat_videos(mp4_list, output_mp4, work_dir):
    if not mp4_list:
        raise ValueError("concat_videos received an empty mp4_list!")
    list_file = os.path.join(work_dir, "concat_list.txt")
    with open(list_file, "w", encoding="utf-8") as f:
        for mp4 in mp4_list:
            f.write(f"file '{os.path.abspath(mp4)}'\n")
    res = subprocess.run([
        "ffmpeg", "-y", "-f", "concat", "-safe", "0",
        "-i", list_file, "-c", "copy", output_mp4
    ], capture_output=True, text=True)
    if res.returncode != 0:
        print(f"[Concat] Stream copy failed, retrying with re-encode: {res.stderr[:250]}")
        res2 = subprocess.run([
            "ffmpeg", "-y", "-f", "concat", "-safe", "0",
            "-i", list_file,
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "fast",
            "-c:a", "aac", "-b:a", "192k",
            output_mp4
        ], capture_output=True, text=True)
        if res2.returncode != 0:
            raise RuntimeError(f"FFmpeg concat failed:\n{res2.stderr}")
    return output_mp4


def generate_high_ctr_thumbnail(title_text, out_jpg, is_short=False):
    w, h = (1080, 1920) if is_short else (1280, 720)
    img = Image.new("RGB", (w, h), (14, 16, 26))
    draw = ImageDraw.Draw(img)

    draw.ellipse([w // 2 - 420, h // 2 - 420, w // 2 + 420, h // 2 + 420], fill=(140, 18, 28))
    draw.rectangle([25, 25, w - 25, h - 25], outline=(255, 215, 0), width=12)

    try:
        font_big = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 78 if not is_short else 90)
        font_tag = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 44)
    except Exception:
        font_big = font_tag = ImageFont.load_default()

    draw.rectangle([60, 60, 480, 130], fill=(255, 215, 0))
    draw.text((80, 72), "CLASSIFIED FILE", font=font_tag, fill=(10, 10, 10))

    words = title_text.upper().split()
    lines, cur = [], []
    for word in words:
        cur.append(word)
        if len(" ".join(cur)) > 16:
            lines.append(" ".join(cur))
            cur = []
    if cur:
        lines.append(" ".join(cur))

    y_pos = int(h * 0.34)
    for line in lines[:4]:
        for dx in [-4, 4]:
            for dy in [-4, 4]:
                draw.text((70 + dx, y_pos + dy), line, font=font_big, fill=(0, 0, 0))
        draw.text((70, y_pos), line, font=font_big, fill=(255, 255, 255))
        y_pos += 95

    img.save(out_jpg, "JPEG", quality=95)
    return out_jpg


def get_channel_performance_summary(max_videos=15):
    """Fetch recent channel uploads & view counts via YouTube Data API so Gemini learns winning topics."""
    client_id = os.environ.get("YOUTUBE_CLIENT_ID") or os.environ.get("YT_CLIENT_ID")
    client_secret = os.environ.get("YOUTUBE_CLIENT_SECRET") or os.environ.get("YT_CLIENT_SECRET")
    refresh_token = os.environ.get("YOUTUBE_REFRESH_TOKEN") or os.environ.get("YT_REFRESH_TOKEN")

    if not all([client_id, client_secret, refresh_token]):
        return ""

    try:
        creds = Credentials(
            token=None,
            refresh_token=refresh_token,
            token_uri="https://oauth2.googleapis.com/token",
            client_id=client_id,
            client_secret=client_secret,
        )
        youtube = build("youtube", "v3", credentials=creds)

        ch_res = youtube.channels().list(part="contentDetails,snippet", mine=True).execute()
        items = ch_res.get("items", [])
        if not items:
            return ""

        uploads_playlist = items[0]["contentDetails"]["relatedPlaylists"]["uploads"]
        pl_res = youtube.playlistItems().list(
            part="contentDetails", playlistId=uploads_playlist, maxResults=max_videos
        ).execute()
        video_ids = [it["contentDetails"]["videoId"] for it in pl_res.get("items", [])]
        if not video_ids:
            return ""

        v_res = youtube.videos().list(part="snippet,statistics", id=",".join(video_ids)).execute()
        ranked = []
        for v in v_res.get("items", []):
            title = v["snippet"].get("title", "")
            stats = v.get("statistics", {})
            views = int(stats.get("viewCount", 0))
            likes = int(stats.get("likeCount", 0))
            ranked.append((views, likes, title))

        ranked.sort(reverse=True, key=lambda x: x[0])
        top_lines = [f"- '{t}' ({vw} views, {lk} likes)" for vw, lk, t in ranked[:5]]
        low_lines = [f"- '{t}' ({vw} views)" for vw, lk, t in ranked[-3:]] if len(ranked) > 5 else []

        summary = "TOP PERFORMING VIDEOS ON THIS CHANNEL:\n" + "\n".join(top_lines)
        if low_lines:
            summary += "\n\nLOWER PERFORMING TOPICS TO AVOID REPEATING STYLE OF:\n" + "\n".join(low_lines)
        print("[Analytics] Loaded YouTube channel performance insights for AI prompt.")
        return summary
    except Exception as e:
        print(f"[Analytics] Channel stats skip (check youtube.readonly scope if needed): {e}")
        return ""


def upload_to_youtube(video_path, thumbnail_path, title, description, tags):
    client_id = os.environ.get("YOUTUBE_CLIENT_ID") or os.environ.get("YT_CLIENT_ID")
    client_secret = os.environ.get("YOUTUBE_CLIENT_SECRET") or os.environ.get("YT_CLIENT_SECRET")
    refresh_token = os.environ.get("YOUTUBE_REFRESH_TOKEN") or os.environ.get("YT_REFRESH_TOKEN")

    if not all([client_id, client_secret, refresh_token]):
        print("YouTube secrets not found (YOUTUBE_* or YT_*). Saved video locally in output_deliverables/.")
        return None

    try:
        creds = Credentials(
            token=None,
            refresh_token=refresh_token,
            token_uri="https://oauth2.googleapis.com/token",
            client_id=client_id,
            client_secret=client_secret,
        )
        youtube = build("youtube", "v3", credentials=creds)

        body = {
            "snippet": {
                "title": title[:95],
                "description": description,
                "tags": tags,
                "categoryId": "27"
            },
            "status": {
                "privacyStatus": "public",
                "selfDeclaredMadeForKids": False
            }
        }

        media = MediaFileUpload(video_path, chunksize=-1, resumable=True, mimetype="video/mp4")
        request = youtube.videos().insert(part="snippet,status", body=body, media_body=media)
        response = request.execute()
        video_id = response.get("id")

        if video_id and thumbnail_path and os.path.exists(thumbnail_path):
            try:
                youtube.thumbnails().set(
                    videoId=video_id,
                    media_body=MediaFileUpload(thumbnail_path, mimetype="image/jpeg")
                ).execute()
            except Exception as e:
                print(f"[YouTube] Thumbnail upload warning: {e}")

        print(f"Uploaded successfully: https://youtu.be/{video_id}")
        return video_id

    except HttpError as e:
        error_str = str(e)
        if "uploadLimitExceeded" in error_str or "quotaExceeded" in error_str:
            print(f"[WARNING] YouTube daily upload limit reached ({e.resp.status}).")
            print(f"[SAFEGUARD] Video preserved in {video_path} so GitHub Artifacts can save it.")
            return None
        raise
