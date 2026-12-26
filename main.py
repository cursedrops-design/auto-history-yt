import asyncio
from datetime import datetime, timedelta, timezone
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
from PIL import Image, ImageDraw, ImageFont
import requests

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

HISTORY_FILE = "uploaded_topics.json"
if os.path.exists(HISTORY_FILE):
    with open(HISTORY_FILE, "r", encoding="utf-8") as f:
        past_topics = json.load(f)
else:
    past_topics = list()

def call_gemini_with_retry(prompt, use_json=True, max_retries=5):
    for attempt in range(max_retries):
        try:
            config = (
                types.GenerateContentConfig(response_mime_type="application/json")
                if use_json
                else None
            )
            res = client.models.generate_content(
                model="gemini-2.5-flash", contents=prompt, config=config
            )
            return res.text
        except Exception as e:
            wait_sec = 15 * (attempt + 1)
            print(
                f"Gemini API busy (attempt {attempt + 1}/{max_retries}): {e} -> waiting {wait_sec}s..."
            )
            time.sleep(wait_sec)
    raise RuntimeError("Gemini API failed after maximum retries.")

def analyze_channel_performance():
    try:
        ch_res = (
            youtube.channels()
            .list(part="contentDetails,snippet", mine=True)
            .execute()
        )
        uploads_id = ch_res["items"][0]["contentDetails"]["relatedPlaylists"][
            "uploads"
        ]
        pl_res = (
            youtube.playlistItems()
            .list(part="snippet", playlistId=uploads_id, maxResults=20)
            .execute()
        )
        items = pl_res.get("items", list())
        vid_ids = [
            it["snippet"]["resourceId"]["videoId"]
            for it in items
            if "resourceId" in it["snippet"]
        ]

        stats_list = list()
        if vid_ids:
            v_res = (
                youtube.videos()
                .list(part="snippet,statistics", id=",".join(vid_ids))
                .execute()
            )
            for v in v_res.get("items", list()):
                st = v.get("statistics", {})
                views = int(st.get("viewCount", 0))
                likes = int(st.get("likeCount", 0))
                stats_list.append({
                    "title": v["snippet"]["title"],
                    "views": views,
                    "likes": likes,
                })
        stats_list.sort(key=lambda x: x["views"], reverse=True)
        recent_titles = [it["snippet"]["title"] for it in items]
        top_performers = stats_list[:5]
        low_performers = stats_list[-3:] if len(stats_list) > 5 else list()
        return recent_titles, top_performers, low_performers
    except Exception as e:
        print("Channel analytics note:", e)
        return list(), list(), list()

def plan_documentary(recent_titles, top_performers, low_performers, num_chapters):
    approx_hours = round((num_chapters * 4.5) / 60, 1)
    prompt = (
        f"You are a viral global English 2D animated documentary director and YouTube SEO strategist (like Kurzgesagt, Oversimplified, The Infographics Show, MagnatesMedia).\n"
        f"Recent channel videos: {recent_titles}\n"
        f"Already covered topics (DO NOT REPEAT): {past_topics}\n"
        f"Highest Performing Videos: {top_performers}\n"
        f"Lowest Performing Videos: {low_performers}\n\n"
        f"Pick ONE epic, suspenseful historical, geopolitical, or mystery topic for a {approx_hours}-hour ({num_chapters} chapters) worldwide English 2D animated documentary.\n"
        f"Structure the chapters like a thrilling cinema screenplay so viewers stay hooked from start to finish.\n"
        f"Return ONLY valid JSON:\n"
        "{\n"
        '  "topic": "Topic name",\n'
        '  "yt_title": "High-CTR Curiosity-Gap English YouTube Title",\n'
        '  "thumb_text": "3-4 WORDS IN CAPS FOR THUMBNAIL",\n'
        '  "thumb_prompt": "2D animated cartoon movie poster art without text, bold outlines, vibrant dramatic lighting, expressive characters, 16:9",\n'
        '  "yt_description": "Detailed SEO description in English with chapters overview",\n'
        '  "pinned_question": "An intriguing, thought-provoking English question about this story to spark viewer comments",\n'
        '  "chapters": ["Chapter 1: The Cold Open & The Spark", "Chapter 2 title"]\n'
        "}\n"
        f"Generate exactly {num_chapters} thrilling chapter titles inside the chapters list."
    )
    for _ in range(3):
        raw = call_gemini_with_retry(prompt, use_json=True)
        data = json.loads(raw)
        if len(data.get("chapters", list())) >= 8:
            return data
    raise RuntimeError("Failed to plan documentary")

def generate_chapter_scenes(topic, chapter_title, ch_num, total_chapters):
    hook_instruction = ""
    if ch_num == 1:
        hook_instruction = (
            "CRITICAL FOR SCENE 1 & 2: Start with a high-tension, dramatic 45-second MOVIE TRAILER COLD OPEN! "
            "Drop the viewer right into the deadliest battle, darkest secret, or shocking climax before rewinding to how it all began."
        )
    elif ch_num < total_chapters:
        hook_instruction = (
            "CRITICAL FOR THE FINAL SCENE (SCENE 15): End this chapter with a gripping MOVIE-STYLE CLIFFHANGER "
            "or unanswered mystery that forces the viewer to keep watching the next chapter!"
        )

    prompt = (
        f"Topic: {topic}\n"
        f"Chapter {ch_num} of {total_chapters}: {chapter_title}\n"
        f"{hook_instruction}\n"
        "Write an immersive, thriller-paced, 2D animated English documentary narration (~620 words, ~4.5 mins spoken) split into 15 scenes.\n"
        "Keep the tone intense, mysterious, and engaging. Write out all abbreviations in full words (write miles instead of mi, B.C. instead of BC).\n"
        "Do NOT use double quotes inside narration text.\n"
        "Return ONLY valid JSON list of 15 objects:\n"
        '[{"narration": "English thriller storytelling narration...", "visual_desc": "2D animated cartoon illustration of specific character, map, or dramatic action, bold clean outlines, vibrant colors, graphic novel animation style, 16:9"}]'
    )
    raw = call_gemini_with_retry(prompt, use_json=True)
    return json.loads(raw)

async def make_audio(text, out_mp3):
    communicate = edge_tts.Communicate(
        text, "en-US-ChristopherNeural", rate="-2%"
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

def create_ambient_bgm(bgm_path):
    cmd = [
        "ffmpeg",
        "-y",
        "-f",
        "lavfi",
        "-i",
        "anoisesrc=d=18000:c=pink:r=44100:a=0.04",
        "-af",
        "lowpass=f=210,aecho=0.8:0.88:60:0.4,volume=0.35",
        "-c:a",
        "aac",
        "-b:a",
        "96k",
        bgm_path,
    ]
    subprocess.run(
        cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True
    )

def generate_aihorde_image(prompt, out_jpg, width=1024, height=576):
    try:
        headers = {
            "apikey": "0000000000",
            "Client-Agent": "AutoHistoryYT:1.0:github",
            "Content-Type": "application/json",
        }
        payload = {
            "prompt": f"{prompt}, 2D cartoon animation style, flat shaded vector illustration, expressive characters, vibrant colors, clean line art, no text ### blurry, watermark, text, tv screen, door, low quality",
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
            "https://aihorde.net",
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
                f"https://aihorde.net{req_id}",
                timeout=15,
            ).json()
            if chk.get("done"):
                st = requests.get(
                    f"https://aihorde.net{req_id}",
                    timeout=20,
                ).json()
                gens = st.get("generations", [])
                if gens and gens[0].get("img"):
                    img_url = gens[0]["img"]
                    img_data = requests.get(img_url, timeout=30).content
                    img = Image.open(BytesIO(img_data)).convert("RGB")
                    img = img.resize((1280, 720), Image.Resampling.LANCZOS)
                    img.save(out_jpg, "JPEG", quality=92)
                    return True
                break
    except Exception as e:
        print("AI Horde note:", e)
    return False
    
