import os
import json
import time
import random
import urllib.parse
import asyncio
import subprocess
from io import BytesIO
from datetime import datetime, timedelta, timezone
import requests
import edge_tts
from PIL import Image, ImageDraw, ImageFont, ImageEnhance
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

HISTORY_FILE = "uploaded_topics.json"
if os.path.exists(HISTORY_FILE):
    with open(HISTORY_FILE, "r", encoding="utf-8") as f:
        past_topics = json.load(f)
else:
    past_topics = list()


def call_gemini_with_retry(prompt, use_json=True, max_retries=6):
    for attempt in range(max_retries):
        try:
            config = types.GenerateContentConfig(response_mime_type="application/json") if use_json else None
            res = client.models.generate_content(
                model="gemini-2.5-flash",
                contents=prompt,
                config=config
            )
            return res.text
        except Exception as e:
            wait_sec = 15 * (attempt + 1)
            print(f"Gemini API busy (attempt {attempt + 1}/{max_retries}): {e} -> waiting {wait_sec}s...")
            time.sleep(wait_sec)
    raise RuntimeError("Gemini API failed after maximum retries.")


def analyze_channel_performance():
    try:
        ch_res = youtube.channels().list(part="contentDetails,snippet", mine=True).execute()
        uploads_id = ch_res["items"][0]["contentDetails"]["relatedPlaylists"]["uploads"]
        pl_res = youtube.playlistItems().list(part="snippet", playlistId=uploads_id, maxResults=20).execute()
        items = pl_res.get("items", list())
        vid_ids = [it["snippet"]["resourceId"]["videoId"] for it in items if "resourceId" in it["snippet"]]

        stats_list = list()
        if vid_ids:
            v_res = youtube.videos().list(part="snippet,statistics", id=",".join(vid_ids)).execute()
            for v in v_res.get("items", list()):
                st = v.get("statistics", {})
                views = int(st.get("viewCount", 0))
                likes = int(st.get("likeCount", 0))
                stats_list.append({
                    "title": v["snippet"]["title"],
                    "views": views,
                    "likes": likes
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
    approx_hours = round((num_chapters * 4.8) / 60, 1)
    prompt = (
        f"You are a Hollywood thriller trailer director and viral YouTube documentary strategist (like LEMMiNO, MagnatesMedia, Kurzgesagt).\n"
        f"Recent channel videos: {recent_titles}\n"
        f"Already covered topics (DO NOT REPEAT): {past_topics}\n"
        f"Highest Performing Videos: {top_performers}\n\n"
        f"Pick ONE massive, multi-layered historical mystery, lost civilization, or geopolitical thriller that genuinely has enough real events, characters, conspiracies, and scientific investigations to fill a {approx_hours}-hour ({num_chapters} chapters) documentary WITHOUT repeating facts.\n"
        f"Divide the {num_chapters} chapters into 4 distinct cinematic ACTS:\n"
        f"- Act 1 (First 25%): The Cold Open & The Core Mystery\n"
        f"- Act 2 (Next 25%): Deep Historical Context, Betrayals & Rival Empires\n"
        f"- Act 3 (Next 25%): Forgotten Clues, Eyewitnesses & Cover-ups\n"
        f"- Act 4 (Final 25%): Modern Science, DNA/Satellite Evidence & Shocking Theories\n"
        f"CRITICAL FOR THUMBNAIL: 'thumb_prompt' MUST describe a dramatic close-up of ONE shocked/mysterious main character or glowing ancient artifact on the LEFT/CENTER, dark moody background on the RIGHT, movie poster lighting, high contrast, vibrant colors, NO TEXT.\n"
        f"Return ONLY valid JSON:\n"
        "{\n"
        '  "topic": "Epic Topic Name",\n'
        '  "yt_title": "High-CTR Curiosity-Gap English YouTube Title",\n'
        '  "thumb_text_top": "2-3 HOOK WORDS",\n'
        '  "thumb_text_bottom": "2-3 SHOCK WORDS",\n'
        '  "thumb_prompt": "Cinematic 2D graphic novel movie poster art, dramatic lighting, close up of mysterious figure...",\n'
        '  "yt_description": "Detailed SEO description in English",\n'
        '  "pinned_question": "An intriguing English question about this story to spark viewer comments",\n'
        '  "chapters": ["Chapter 1: ...", "Chapter 2: ..."]\n'
        "}\n"
        f"Generate all {num_chapters} unique, chronological chapter titles."
    )
    for _ in range(4):
        try:
            raw = call_gemini_with_retry(prompt, use_json=True)
            data = json.loads(raw)
            if len(data.get("chapters", list())) >= 30:
                return data
        except Exception as e:
            print("Plan parse retry:", e)
    raise RuntimeError("Failed to plan mega-documentary")


def generate_chapter_scenes(topic, chapter_title, ch_num, total_chapters, story_so_far):
    pacing_rule = (
        "MOVIE TRAILER RETENTION RULES:\n"
        "- Split into 24 FAST-PACED micro-scenes (~26 words per scene, 9-11 seconds each) so visuals change constantly and viewers never get bored.\n"
        "- NEVER repeat facts, dates, or events already covered in 'Story Covered So Far'. Advance the plot with new twists, characters, and evidence.\n"
        "- Use punchy, dramatic thriller narration. Write abbreviations in full (miles instead of mi, B.C. instead of BC) and spell tricky names phonetically so TTS pronounces them accurately.\n"
    )
    if ch_num == 1:
        hook_instruction = "START WITH A 45-SECOND HOLLYWOOD TRAILER COLD OPEN: Drop the viewer straight into the deadliest climax or shocking discovery before rewinding to how it began."
    elif ch_num < total_chapters:
        hook_instruction = "END SCENE 24 WITH A GRIPPING CLIFFHANGER or unanswered mystery that forces the viewer to keep watching."
    else:
        hook_instruction = "END WITH A HAUNTING FINAL TWIST that leaves a lasting impression."

    prompt = (
        f"Topic: {topic}\n"
        f"Chapter {ch_num} of {total_chapters}: {chapter_title}\n"
        f"Story Covered So Far (DO NOT REPEAT THIS): {story_so_far[-1800:]}\n"
        f"{hook_instruction}\n"
        f"{pacing_rule}\n"
        "Do NOT use double quotes inside narration text.\n"
        "Return ONLY valid JSON object:\n"
        "{\n"
        '  "chapter_summary": "2-sentence summary of new plot points covered in this chapter",\n'
        '  "scenes": [\n'
        '    {"narration": "Short punchy trailer-style narration...", "visual_desc": "Dramatic 2D graphic novel scene, dynamic camera angle, cinematic shadows, vibrant colors, 16:9"}\n'
        "  ]\n"
        "}"
    )
    for _ in range(4):
        try:
            raw = call_gemini_with_retry(prompt, use_json=True)
            parsed = json.loads(raw)
            if "scenes" in parsed and len(parsed["scenes"]) >= 12:
                return parsed["scenes"], parsed.get("chapter_summary", chapter_title)
        except Exception as e:
            print(f"Scene JSON retry on ch {ch_num}:", e)
    raise RuntimeError(f"Failed scenes for chapter {ch_num}")


async def make_audio(text, out_mp3):
    communicate = edge_tts.Communicate(text, "en-US-ChristopherNeural", rate="+6%")
    await communicate.save(out_mp3)


def get_duration(file_path):
    cmd = [
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", file_path
    ]
    return float(subprocess.check_output(cmd).decode().strip())


def format_timestamp(seconds):
    total_sec = int(seconds)
    hrs = total_sec // 3600
    mins = (total_sec % 3600) // 60
    secs = total_sec % 60
    if hrs > 0:
        return f"{hrs}:{mins:02d}:{secs:02d}"
    return f"{mins}:{secs:02d}"


def create_cinematic_bgm(bgm_path):
    print("Generating cinematic dark-thriller BGM...")
    filter_complex = (
        "sine=f=55:d=18000[s1];"
        "sine=f=82.41:d=18000[s2];"
        "sine=f=110:d=18000,tremolo=f=0.4:d=0.7[s3];"
        "[s1][s2][s3]amix=inputs=3:weights=1.0 0.6 0.4,lowpass=f=180,aecho=0.8:0.9:120:0.5,volume=0.14[out]"
    )
    cmd = [
        "ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo",
        "-filter_complex", filter_complex, "-map", "[out]",
        "-t", "18000", "-c:a", "aac", "-b:a", "96k", bgm_path
    ]
    subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)


def download_cartoon_image(prompt, out_jpg):
    clean_prompt = urllib.parse.quote(
        f"{prompt}, 2D graphic novel animation style, dramatic chiaroscuro lighting, "
        "expressive characters, rich vibrant colors, clean bold outlines, widescreen 16:9, no text"
    )
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
    }

    models = ["flux", "turbo", "flux"]
    for attempt, mdl in enumerate(models):
        try:
            seed = random.randint(1, 9999999)
