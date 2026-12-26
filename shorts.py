import asyncio
from io import BytesIO
import json
import os
import random
import subprocess
import time
import urllib.parse
import edge_tts
from google import genai
from google.genai import types
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload
from PIL import Image
import requests

GEMINI_KEY = os.environ["GEMINI_API_KEY"]
client = genai.Client(api_key=GEMINI_KEY)

TOKEN_URL = "https://oauth2.googleapis.com/token"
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
    past_shorts = list()

def analyze_channel_performance():
    try:
        ch_res = (
            youtube.channels().list(part="contentDetails", mine=True).execute()
        )
        uploads_id = ch_res["items"][0]["contentDetails"]["relatedPlaylists"][
            "uploads"
        ]
        pl_res = (
            youtube.playlistItems()
            .list(part="snippet", playlistId=uploads_id, maxResults=20)
            .execute()
        )
        vid_ids = [
            item["snippet"]["resourceId"]["videoId"]
            for item in pl_res.get("items", list())
        ]
        if not vid_ids:
            return "No past videos yet."
        stats_res = (
            youtube.videos()
            .list(part="snippet,statistics", id=",".join(vid_ids))
            .execute()
        )
        perf_list = list()
        for v in stats_res.get("items", list()):
            title = v["snippet"]["title"]
            views = int(v.get("statistics", dict()).get("viewCount", 0))
            likes = int(v.get("statistics", dict()).get("likeCount", 0))
            perf_list.append((views, likes, title))
        perf_list.sort(reverse=True)
        top_5 = perf_list[:5]
        return f"Top performing titles (views, likes, title): {top_5}"
    except Exception as e:
        print("Analytics read note:", e)
        return "Focus on high-curiosity global history hooks."

def post_first_comment(video_id, comment_text):
    try:
        body = {
            "snippet": {
                "videoId": video_id,
                "topLevelComment": {"snippet": {"textOriginal": comment_text}},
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
            "description": description
            + "\n\n#Shorts #History #Mystery #WorldHistory #Animation",
            "tags": [
                "shorts",
                "history facts",
                "historical mystery",
                "animated history",
                "documentary",
            ],
            "categoryId": "27",
            "defaultLanguage": "en",
            "defaultAudioLanguage": "en",
        },
        "status": {
            "privacyStatus": "public",
            "selfDeclaredMadeForKids": False,
            "containsSyntheticMedia": True,
        },
    }
    media = MediaFileUpload(
        video_path, chunksize=1024 * 1024 * 5, resumable=True
    )
    req = youtube.videos().insert(
        part="snippet,status", body=body, media_body=media
    )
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
                config=types.GenerateContentConfig(
                    response_mime_type="application/json"
                ),
            )
            return json.loads(res.text)
        except Exception as e:
            wait_sec = 12 * (attempt + 1)
            print(
                f"Retrying Short plan (attempt {attempt + 1}): {e} -> waiting {wait_sec}s..."
            )
            time.sleep(wait_sec)
    raise RuntimeError("Failed to plan Short")

async def make_audio(text, out_mp3):
    communicate = edge_tts.Communicate(
        text, "en-US-ChristopherNeural", rate="+4%"
    )
    await communicate.save(out_mp3)

def get_duration(file_path):
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        file_path,
    ]
    return float(subprocess.check_output(cmd).decode().strip())

def generate_aihorde_vertical(prompt, out_jpg, width=576, height=1024):
    try:
        headers = {
            "apikey": "0000000000",
            "Client-Agent": "AutoHistoryYTShorts:1.0:github",
            "Content-Type": "application/json",
        }
        payload = {
            "prompt": f"{prompt}, 2D cartoon animation style, flat shaded vector illustration, expressive characters, vibrant colors, clean line art, vertical portrait, no text ### blurry, watermark, text, tv screen, door, low quality",
            "params": {
                "width": width,
                "height": height,
                "steps": 20,
                "n": 1,
                "sampler_name": "k_euler_a",
            },
            "nsfw": False,
            "censor_nsfw": True,
            "models": ["AlbedoBase XL (SDXL)", "Deliberate", "Dreamshaper"],
        }
        r = requests.post(
            "https://aihorde.net/api/v2/generate/async",
            json=payload,
            headers=headers,
            timeout=20,
        )
        if r.status_code != 202:
            return False
        req_id = r.json().get("id")
        if not req_id:
            return False

        for _ in range(25):
            time.sleep(4)
            chk = requests.get(
                f"https://aihorde.net/api/v2/generate/check/{req_id}",
                timeout=15,
            ).json()
            if chk.get("done"):
                st = requests.get(
                    f"https://aihorde.net/api/v2/generate/status/{req_id}",
                    timeout=20,
                ).json()
                gens = st.get("generations", [])
                if gens and gens[0].get("img"):
                    img_url = gens[0]["img"]
                    img_data = requests.get(img_url, timeout=30).content
                    img = Image.open(BytesIO(img_data)).convert("RGB")
                    img = img.resize((720, 1280), Image.Resampling.LANCZOS)
                    img.save(out_jpg, "JPEG", quality=92)
                    print("Generated 2D Cartoon image via AI Horde!")
                    return True
                break
    except Exception as e:
        print("AI Horde note:", e)
    return False

def download_vertical_image(prompt, out_jpg):
    # 1. Primary: Free AI Horde (Real SDXL/Cartoon models, no fake TV/door banners)
    if generate_aihorde_vertical(prompt, out_jpg, width=576, height=1024):
        return True

    # 2. Secondary Fallback: Pollinations
    clean_prompt = urllib.parse.quote(
        f"{prompt}, 2D cartoon animation style, flat shaded vector illustration, expressive characters, vibrant colors, clean line art, vertical 9:16, no text"
    )
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
    }
    for attempt in range(2):
        try:
            seed = random.randint(1, 9999999)
            url = f"https://image.pollinations.ai/prompt/{clean_prompt}?width=720&height=1280&model=flux&nologo=true&seed={seed}"
            r = requests.get(url, headers=headers, timeout=45)
            if (
                r.status_code == 200
                and len(r.content) > 25000
                and "image" in r.headers.get("Content-Type", "")
            ):
