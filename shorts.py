import os
import json
import time
import random
import urllib.parse
import asyncio
import subprocess
from io import BytesIO
import requests
import edge_tts
from PIL import Image, ImageDraw
from google import genai
from google.genai import types
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

GEMINI_KEY = os.environ["GEMINI_API_KEY"]
client = genai.Client(api_key=GEMINI_KEY)

TOKEN_URL = "https://googleapis.com"
creds = Credentials(
    token=None,
    refresh_token=os.environ["YT_REFRESH_TOKEN"],
    token_uri=TOKEN_URL,
    client_id=os.environ["YT_CLIENT_ID"],
    client_secret=os.environ["YT_CLIENT_SECRET"],
)
youtube = build("youtube", "v3", credentials=creds)

SHORTS_HISTORY = "uploaded_shorts.json"
if os.path.exists(SHORTS_HISTORY):
    with open(SHORTS_HISTORY, "r", encoding="utf-8") as f:
        past_shorts = json.load(f)
else:
    past_shorts = []


def analyze_channel_performance():
    try:
        ch_res = youtube.channels().list(part="contentDetails", mine=True).execute()
        uploads_id = ch_res["items"][0]["contentDetails"]["relatedPlaylists"]["uploads"]
        pl_res = youtube.playlistItems().list(part="snippet", playlistId=uploads_id, maxResults=20).execute()
        vid_ids = [item["snippet"]["resourceId"]["videoId"] for item in pl_res.get("items", [])]
        if not vid_ids:
            return "No past videos yet."
        stats_res = youtube.videos().list(part="snippet,statistics", id=",".join(vid_ids)).execute()
        perf_list = []
        for v in stats_res.get("items", []):
            title = v["snippet"]["title"]
            views = int(v.get("statistics", {}).get("viewCount", 0))
            likes = int(v.get("statistics", {}).get("likeCount", 0))
            perf_list.append((views, likes, title))
        perf_list.sort(reverse=True)
        return f"Top performing titles (views, likes, title): {perf_list[:5]}"
    except Exception as e:
        print("Analytics read note:", e)
        return "Focus on high-curiosity global history hooks."


def post_first_comment(video_id, comment_text):
    try:
        body = {
            "snippet": {
                "videoId": video_id,
                "topLevelComment": {
                    "snippet": {
                        "textOriginal": comment_text
                    }
                }
            }
        }
        youtube.commentThreads().insert(part="snippet", body=body).execute()
        print("Posted first engagement comment successfully!")
    except Exception as e:
        print("Comment note (skipped safely):", e)


def upload_short_video(video_path, title, description, hook_comment):
    body = {
        "snippet": {
            "title": title[:95],
            "description": description + "\n\n#Shorts #History #Mystery #WorldHistory #Animation",
            "tags": ["shorts", "history facts", "historical mystery", "animated history", "documentary"],
            "categoryId": "27",
            "defaultLanguage": "en",
            "defaultAudioLanguage": "en"
        },
        "status": {
            "privacyStatus": "public",
            "selfDeclaredMadeForKids": False,
            "containsSyntheticMedia": True
        }
    }
    media = MediaFileUpload(video_path, chunksize=1024 * 1024 * 5, resumable=True)
    req = youtube.videos().insert(part="snippet,status", body=body, media_body=media)
    response = None
    while response is None:
        status, response = req.next_chunk()
    vid_id = response["id"]
    print("Short Published Live! Video ID:", vid_id)
    post_first_comment(vid_id, hook_comment)


def plan_short(perf_insights):
    prompt = (
        f"You are a viral global English YouTube Shorts creator making 2D animated history and mystery storytelling videos (like Kurzgesagt, Infographics Show, Oversimplified).\n"
        f"Channel Analytics Feedback: {perf_insights}\n"
        f"Already covered Shorts (DO NOT REPEAT): {past_shorts[-40:]}\n\n"
        "Create ONE high-retention 45-second English YouTube Short script split into 5 fast-paced visual scenes (~115 words total).\n"
        "Start with an instant 3-second shock hook. End with a mind-blowing twist.\n"
        "Write out all abbreviations in full words (write miles instead of mi, B.C. instead of BC).\n"
        "Do NOT use double quotes inside narration or hook_comment.\n"
        "Return ONLY valid JSON:\n"
        "{\n"
        '  "topic": "Short topic name",\n'
        '  "yt_title": "Viral Curiosity English Title #Shorts",\n'
        '  "yt_description": "Engaging 2-line English description",\n'
        '  "hook_comment": "A short intriguing question for viewers to debate in the comments",\n'
        '  "scenes": [\n'
        '    {"narration": "Fast-paced English narration...", "visual_desc": "2D animated cartoon illustration of specific character or scene, bold outlines, vibrant colors, expressive characters, vertical 9:16"}\n'
        "  ]\n"
        "}\n"
        "Generate exactly 5 scenes with clear characters and actions in visual_desc."
    )
    for attempt in range(5):
        try:
            res = client.models.generate_content(
                model="gemini-2.5-flash",
                contents=prompt,
                config=types.GenerateContentConfig(response_mime_type="application/json")
            )
            return json.loads(res.text)
        except Exception as e:
            wait_sec = 20 * (attempt + 1)
            print(f"Retrying Short plan (attempt {attempt + 1}): {e} -> waiting {wait_sec}s...")
            time.sleep(wait_sec)
    raise RuntimeError("Failed to plan Short after 5 attempts (Check Gemini API Quota).")


async def make_audio(text, out_mp3):
    for attempt in range(3):
        try:
            communicate = edge_tts.Communicate(text, "en-US-ChristopherNeural", rate="+4%")
            await communicate.save(out_mp3)
            if os.path.exists(out_mp3) and os.path.getsize(out_mp3) > 1000:
                return
        except Exception as e:
            print(f"TTS retry {attempt + 1}:", e)
            await asyncio.sleep(3)
    raise RuntimeError("Failed to generate TTS audio.")


def get_duration(file_path):
    cmd = [
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", file_path
    ]
    return float(subprocess.check_output(cmd).decode().strip())


def generate_imagen_fallback(prompt, out_jpg):
    """Backup image generator using Google Imagen 3 via Gemini API"""
    try:
        result = client.models.generate_images(
            model="imagen-3.0-generate-002",
            prompt=f"{prompt}, 2D cartoon animation style, flat shaded vector illustration, vibrant colors, vertical 9:16, no text",
            config=types.GenerateImagesConfig(
                number_of_images=1,
                output_mime_type="image/jpeg",
                aspect_ratio="9:16"
            )
        )
        for generated_image in result.generated_images:
            img = Image.open(BytesIO(generated_image.image.image_bytes)).convert("RGB")
            img = img.resize((720, 1280), Image.Resampling.LANCZOS)
            img.save(out_jpg, "JPEG", quality=92)
            print("Generated backup image via Google Imagen 3!")
            return True
    except Exception as e:
        print("Imagen fallback note:", e)
    return False


def download_vertical_image(prompt, out_jpg):
    clean_prompt = urllib.parse.quote(
        f"{prompt}, 2D cartoon animation style, flat shaded vector illustration, "
        "expressive characters, vibrant colors, clean line art, vertical 9:16, no text"
    )
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
    }

    models = ["flux", "turbo"]
    for attempt, mdl in enumerate(models):
        try:
            seed = random.randint(1, 9999999)
            url = f"https://pollinations.ai{clean_prompt}?width=720&height=1280&model={mdl}&nologo=true&seed={seed}"
            r = requests.get(url, headers=headers, timeout=45)
            if r.status_code == 200 and len(r.content) > 5000 and "image" in r.headers.get("Content-Type", ""):
                img = Image.open(BytesIO(r.content)).convert("RGB")
                img = img.resize((720, 1280), Image.Resampling.LANCZOS)
                img.save(out_jpg, "JPEG", quality=92)
                print(f"Downloaded 2D Cartoon image successfully ({mdl})!")
                return True
        except Exception as e:
            print(f"Pollinations ({mdl}) retry {attempt + 1}:", e)
        time.sleep(3)

    # Try Google Imagen 3 if Pollinations fails
    if generate_imagen_fallback(prompt, out_jpg):
        return True

    return False


def create_styled_gradient_fallback(out_jpg, scene_idx):
    """Creates a clean dark gradient background instead of a plain flat box"""
    img = Image.new("RGB", (720, 1280), (15, 23, 42))
    draw = ImageDraw.Draw(img)
    for y in range(1280):
        r = int(15 + (y / 1280) * 25)
        g = int(23 + (y / 1280) * 35)
        b = int(42 + (y / 1280) * 60)
        draw.line([(0, y), (720, y)], fill=(r, g, b))
    img.save(out_jpg, "JPEG", quality=90)


def render_vertical_vfx(img_path, duration, out_mp4, scene_idx=0):
    frames = int(duration * 25)
    effects = [
        f"zoompan=z='min(zoom+0.0025,1.35)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s=1080x1920:fps=25",
        f"zoompan=z='1.25':x='if(eq(on,1),0,min(x+2,iw-iw/zoom))':y='ih/2-(ih/zoom/2)':d={frames}:s=1080x1920:fps=25",
        f"zoompan=z='1.25':x='if(eq(on,1),iw-iw/zoom,max(x-2,0))':y='ih/2-(ih/zoom/2)':d={frames}:s=1080x1920:fps=25",
        f"zoompan=z='max(1.35-0.0025*on,1.0)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s=1080x1920:fps=25",
    ]
    motion = effects[scene_idx % len(effects)]
