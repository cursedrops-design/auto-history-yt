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
from gtts import gTTS
from PIL import Image, ImageDraw, ImageFont
from huggingface_hub import InferenceClient
from google import genai
from google.genai import types
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

GEMINI_KEY = os.environ["GEMINI_API_KEY"]
client = genai.Client(api_key=GEMINI_KEY)

HF_TOKEN = os.environ.get("HF_TOKEN", "").strip()
hf_client = InferenceClient(token=HF_TOKEN) if HF_TOKEN else None

GEMINI_MODELS = ["gemini-3.5-flash-lite", "gemini-2.5-flash-lite", "gemini-2.0-flash"]
HF_VIDEO_MODELS = [
    "Wan-AI/Wan2.2-TI2V-5B",
    "Lightricks/LTX-Video"
]

TOKEN_URL = "https://oauth2.googleapis.com/token"
creds = Credentials(
    token=None,
    refresh_token=os.environ["YT_REFRESH_TOKEN"],
    token_uri=TOKEN_URL,
    client_id=os.environ["YT_CLIENT_ID"],
    client_secret=os.environ["YT_CLIENT_SECRET"],
)
youtube = build("youtube", "v3", credentials=creds)

HISTORY_FILE = "uploaded_topics.json"
CHECKPOINT_FILE = "work/checkpoint.json"

if os.path.exists(HISTORY_FILE):
    with open(HISTORY_FILE, "r", encoding="utf-8") as f:
        past_topics = json.load(f)
else:
    past_topics = []


def call_gemini_with_retry(prompt, use_json=True, max_retries=6):
    last_err = None
    for attempt in range(max_retries):
        mdl = GEMINI_MODELS[attempt % len(GEMINI_MODELS)]
        try:
            config = types.GenerateContentConfig(response_mime_type="application/json") if use_json else None
            res = client.models.generate_content(
                model=mdl,
                contents=prompt,
                config=config
            )
            return res.text
        except Exception as e:
            last_err = e
            wait_sec = 10 * (attempt + 1)
            print(f"Gemini API busy ({mdl}, attempt {attempt + 1}/{max_retries}): {e} -> waiting {wait_sec}s...")
            time.sleep(wait_sec)
    raise RuntimeError(f"Gemini API failed after maximum retries: {last_err}")


def analyze_channel_performance():
    try:
        ch_res = youtube.channels().list(part="contentDetails,snippet", mine=True).execute()
        uploads_id = ch_res["items"][0]["contentDetails"]["relatedPlaylists"]["uploads"]
        pl_res = youtube.playlistItems().list(part="snippet", playlistId=uploads_id, maxResults=20).execute()
        items = pl_res.get("items", [])
        vid_ids = [it["snippet"]["resourceId"]["videoId"] for it in items if "resourceId" in it["snippet"]]

        stats_list = []
        if vid_ids:
            v_res = youtube.videos().list(part="snippet,statistics", id=",".join(vid_ids)).execute()
            for v in v_res.get("items", []):
                st = v.get("statistics", {})
                stats_list.append({
                    "title": v["snippet"]["title"],
                    "views": int(st.get("viewCount", 0)),
                    "likes": int(st.get("likeCount", 0))
                })
        stats_list.sort(key=lambda x: x["views"], reverse=True)
        recent_titles = [it["snippet"]["title"] for it in items]
        return recent_titles, stats_list[:5], (stats_list[-3:] if len(stats_list) > 5 else [])
    except Exception as e:
        print("Channel analytics note:", e)
        return [], [], []


def plan_movie_documentary(recent_titles, top_performers, low_performers, num_chapters):
    approx_hours = round((num_chapters * 4.8) / 60, 1)
    prompt = (
        "You are an Academy-Award-level English 3D cinematic documentary movie director and YouTube retention strategist.\n"
        f"Recent channel videos: {recent_titles}\n"
        f"Already covered topics (DO NOT REPEAT): {past_topics}\n"
        f"Highest Performing Videos: {top_performers}\n"
        f"Lowest Performing Videos: {low_performers}\n\n"
        f"Pick ONE colossal, deeply researched, OBSCURE historical conspiracy, forbidden ancient mystery, or untold geopolitical epic for a {approx_hours}-hour ({num_chapters}-chapter) 4-ACT MOVIE DOCUMENTARY.\n"
        "NEVER pick overdone topics like Titanic, Cleopatra, or King Midas. Include real historical names, dates, and shocking twists.\n"
        "Structure the chapters across 4 dramatic cinema acts:\n"
        "- Act 1 (Chapters 1-10): The Cold Open & The Hidden Spark\n"
        "- Act 2 (Chapters 11-22): Escalation, Betrayal & Secret Alliances\n"
        "- Act 3 (Chapters 23-34): The Darkest Hour & Cataclysm\n"
        "- Act 4 (Chapters 35+): The Shocking Truth & Immortal Legacy\n"
        "Return ONLY valid JSON:\n"
        "{\n"
        '  "topic": "Epic Obscure Topic Name",\n'
        '  "yt_title": "High-CTR Curiosity-Gap English Movie Title",\n'
        '  "thumb_text": "3-4 WORDS IN CAPS",\n'
        '  "thumb_prompt": "IMAX 3D cinematic movie poster art without text, colossal scale, dramatic lighting, volumetric fog, 16:9",\n'
        '  "yt_description": "Compelling movie synopsis in English (chapters will be appended automatically)",\n'
        '  "pinned_question": "Thought-provoking question about this movie to spark debate in comments",\n'
        '  "visual_anchor": "Consistent 3D animated movie art style, dramatic rim lighting, volumetric mist, rich textures",\n'
        '  "chapters": ["Act I - Chapter 1: Title", "Act I - Chapter 2: Title"]\n'
        "}\n"
        f"Generate all {num_chapters} thrilling chapter titles."
    )
    for _ in range(3):
        raw = call_gemini_with_retry(prompt, use_json=True)
        data = json.loads(raw)
        if len(data.get("chapters", [])) >= 20:
            return data
    raise RuntimeError("Failed to plan movie documentary")


def generate_chapter_scenes(topic, chapter_title, ch_num, total_chapters):
    hook_instruction = ""
    if ch_num == 1:
        hook_instruction = (
            "CRITICAL FOR SCENES 1-4: Start with an explosive 60-second MOVIE TRAILER COLD OPEN! "
            "Drop the viewer straight into the deadliest clash or darkest betrayal before rewinding."
        )
    elif ch_num < total_chapters:
        hook_instruction = (
            "CRITICAL FOR SCENE 20: End this chapter with a spine-chilling MOVIE CLIFFHANGER "
            "so the viewer cannot stop watching!"
        )

    prompt = (
        f"Movie Topic: {topic}\n"
        f"Chapter {ch_num} of {total_chapters}: {chapter_title}\n"
        f"{hook_instruction}\n"
        "Write an intense, fast-paced, cinema-style English movie script (~650 words, ~4.8 mins spoken) split into 20 punchy visual scenes.\n"
        "RULES:\n"
        "1. Keep a 100 percent consistent narrative POV—never confuse 'I' and 'he' for the same person.\n"
        "2. Use real historical/mythological details, natural dramatic pauses (...), and zero fluff.\n"
        "3. Tag each scene's 'emotion' as 'suspense', 'action', or 'reveal'.\n"
        "4. Write out all abbreviations in full words (miles, B.C.). Capitalize sentences properly. Do NOT use double quotes inside text.\n"
        "Return ONLY valid JSON list of 20 objects:\n"
        '[{"emotion": "suspense", "text": "Punchy cinema line...", "visual_desc": "IMAX 3D animated movie frame, colossal scale, dramatic rim lighting, atmospheric mist, stylized Unreal Engine 5 art, 16:9"}]'
    )
    raw = call_gemini_with_retry(prompt, use_json=True)
    return json.loads(raw)


async def make_human_audio(text, emotion, out_mp3):
    clean_text = text.strip() or "The mystery only deepened from that moment."
    if emotion == "action":
        voices = ["en-US-AndrewMultilingualNeural", "en-US-GuyNeural", "en-GB-RyanNeural", "en-US-ChristopherNeural"]
        rate, pitch = "+5%", "+1Hz"
    elif emotion == "reveal":
        voices = ["en-US-BrianMultilingualNeural", "en-US-ChristopherNeural", "en-US-SteffanNeural", "en-US-EricNeural"]
        rate, pitch = "+0%", "-2Hz"
    else:
        voices = ["en-US-BrianMultilingualNeural", "en-US-ChristopherNeural", "en-GB-RyanNeural", "en-US-EricNeural"]
        rate, pitch = "-2%", "-2Hz"

    for attempt in range(8):
        v = voices[attempt % len(voices)]
        try:
            comm = edge_tts.Communicate(clean_text, v, rate=rate, pitch=pitch, max_retries=3, retry_delay=2.0)
            await comm.save(out_mp3)
            if os.path.exists(out_mp3) and os.path.getsize(out_mp3) > 500:
                await asyncio.sleep(0.45)
                return
        except Exception as e:
            wait_s = min(2 * (attempt + 1), 12)
            print(f"TTS retry ({v}, attempt {attempt + 1}): {e} -> waiting {wait_s}s...")
            await asyncio.sleep(wait_s)

    print("Switching to gTTS fallback for this line...")
    tts = gTTS(text=clean_text, lang="en", slow=False)
    tts.save(out_mp3)


def get_duration(file_path):
    cmd = [
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", file_path
    ]
    return float(subprocess.check_output(cmd).decode().strip())


def format_yt_timestamp(seconds):
    hrs = int(seconds // 3600)
    mins = int((seconds % 3600) // 60)
    secs = int(seconds % 60)
    if hrs > 0:
        return f"{hrs:02d}:{mins:02d}:{secs:02d}"
    return f"{mins:02d}:{secs:02d}"


def get_cinematic_bgm(bgm_path, whoosh_path, boom_path):
    if os.path.exists("bgm.mp3"):
        subprocess.run(["ffmpeg", "-y", "-stream_loop", "-1", "-i", "bgm.mp3", "-t", "18000", "-c:a", "aac", "-b:a", "96k", bgm_path],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
    else:
        music_urls = [
            "https://upload.wikimedia.org/wikipedia/commons/c/c8/Gustav_Holst_-_The_Planets%2C_Op._32_-_I._Mars%2C_the_Bringer_of_War.ogg",
            "https://upload.wikimedia.org/wikipedia/commons/5/5b/Modest_Mussorgsky_-_Night_on_Bald_Mountain.ogg",
            "https://upload.wikimedia.org/wikipedia/commons/4/4e/In_the_Hall_of_the_Mountain_King_%28Grieg%29.ogg"
        ]
        downloaded = False
        for m_url in random.sample(music_urls, len(music_urls)):
            try:
                r = requests.get(m_url, headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
                if r.status_code == 200 and len(r.content) > 50000:
                    raw_music = "work/raw_music.ogg"
                    with open(raw_music, "wb") as f:
                        f.write(r.content)
                    subprocess.run([
                        "ffmpeg", "-y", "-stream_loop", "-1", "-i", raw_music, "-t", "18000",
                        "-af", "volume=0.28",
                        "-c:a", "aac", "-b:a", "96k", bgm_path
                    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
                    downloaded = True
                    print("Loaded real orchestral thriller score for full movie!")
                    break
            except Exception as e:
                print("Music fetch note:", e)

        if not downloaded:
            subprocess.run([
                "ffmpeg", "-y", "-f", "lavfi",
                "-i", "aevalsrc=0.16*sin(2*PI*36.71*t)+0.12*sin(2*PI*55.00*t)+0.09*sin(2*PI*87.31*t)*(0.6+0.4*sin(2*PI*0.25*t)):s=44100:d=18000",
                "-af", "lowpass=f=300,aecho=0.8:0.88:90:0.5,volume=0.45",
                "-c:a", "aac", "-b:a", "96k", bgm_path
            ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)

    subprocess.run([
        "ffmpeg", "-y", "-f", "lavfi",
        "-i", "anoisesrc=d=0.38:c=pink:r=44100:a=0.38",
        "-af", "bandpass=f=780:width_type=h:w=550,afade=t=in:ss=0:d=0.07,afade=t=out:st=0.14:d=0.24",
        "-c:a", "aac", "-b:a", "96k", whoosh_path
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)

    subprocess.run([
        "ffmpeg", "-y", "-f", "lavfi",
        "-i", "aevalsrc=0.68*sin(2*PI*(65-40*t)*t)*exp(-4.0*t):s=44100:d=0.9",
        "-af", "lowpass=f=150",
        "-c:a", "aac", "-b:a", "96k", boom_path
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)


def generate_ai_video_clip(prompt, duration, out_mp4, scene_idx=0):
    if hf_client is not None:
        full_prompt = (
            f"{prompt}, 3D animated cinema movie scene, Unreal Engine 5 stylized render, "
            "smooth cinematic camera motion, dramatic rim lighting, volumetric fog, widescreen 16:9"
        )
        for mdl in HF_VIDEO_MODELS:
            try:
                video_bytes = hf_client.text_to_video(full_prompt, model=mdl)
                raw_ai_vid = f"work/raw_ai_{scene_idx}.mp4"
                with open(raw_ai_vid, "wb") as f:
                    f.write(video_bytes)
                subprocess.run([
                    "ffmpeg", "-y", "-stream_loop", "-1", "-i", raw_ai_vid,
                    "-t", str(duration),
                    "-vf", "scale=1280:720:force_original_aspect_ratio=increase,crop=1280:720,fps=25,eq=contrast=1.12:saturation=1.22,format=yuv420p",
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-an", out_mp4
                ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
                os.remove(raw_ai_vid)
                return True
            except Exception:
                pass
    return False


def download_cinematic_image(prompt, out_jpg):
    clean_prompt = urllib.parse.quote(
        f"{prompt}, 3D animated cinema movie still, Unreal Engine 5 stylized render, "
        "dramatic rim lighting, volumetric fog, epic scale, widescreen 16:9, no text, no watermark"
    )
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
    }
    models = ["flux", "turbo", "flux"]
    for attempt, mdl in enumerate(models):
        try:
            seed = random.randint(1, 9999999)
            url = f"https://image.pollinations.ai/prompt/{clean_prompt}?width=1280&height=720&model={mdl}&nologo=true&seed={seed}"
            r = requests.get(url, headers=headers, timeout=55)
            if r.status_code == 200 and len(r.content) > 5000 and "image" in r.headers.get("Content-Type", ""):
                img = Image.open(BytesIO(r.content)).convert("RGB")
                img = img.resize((1280, 720), Image.Resampling.LANCZOS)
                img.save(out_jpg, "JPEG", quality=92)
                return True
        except Exception as e:
            print(f"Pollinations ({mdl}) retry {attempt + 1}:", e)
        time.sleep(3)
    return False


def generate_thumbnail(plan, out_thumb):
    raw_img = "work/raw_thumb.jpg"
    if download_cinematic_image(plan["thumb_prompt"], raw_img):
        img = Image.open(raw_img).convert("RGBA").resize((1280, 720))
    else:
        img = Image.new("RGBA", (1280, 720), (15, 20, 35, 255))

    overlay = Image.new("RGBA", img.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    draw.rectangle([(0, 515), (1280, 720)], fill=(0, 0, 0, 205))
    img = Image.alpha_composite(img, overlay).convert("RGB")

    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 78)
    except Exception:
        font = ImageFont.load_default()

    text = plan.get("thumb_text", "THE UNTOLD EPIC").upper()
    left, top, right, bottom = draw.textbbox((0, 0), text, font=font)
    text_width = right - left
    x = max(40, (1280 - text_width) // 2)
    draw.text((x + 4, 580), text, font=font, fill=(0, 0, 0))
    draw.text((x, 576), text, font=font, fill=(255, 215, 0))
    img.save(out_thumb, "JPEG", quality=95)


def render_cinematic_vfx(img_path, duration, out_mp4, scene_idx=0):
    frames = int(duration * 25)
    effects = [
        f"zoompan=z='min(zoom+0.0024,1.36)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s=1280x720:fps=25",
        f"zoompan=z='1.25':x='if(eq(on,1),0,min(x+2.0,iw-iw/zoom))':y='ih/2-(ih/zoom/2)':d={frames}:s=1280x720:fps=25",
        f"zoompan=z='1.25':x='if(eq(on,1),iw-iw/zoom,max(x-2.0,0))':y='ih/2-(ih/zoom/2)':d={frames}:s=1280x720:fps=25",
        f"zoompan=z='max(1.36-0.0024*on,1.0)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s=1280x720:fps=25",
    ]
    motion = effects[scene_idx % len(effects)]
    vfx_filter = f"scale=1920:1080,{motion},eq=contrast=1.14:saturation=1.26,fade=t=in:st=0:d=0.14,format=yuv420p"
    cmd = [
        "ffmpeg", "-y", "-loop", "1", "-i", img_path,
        "-vf", vfx_filter, "-t", str(duration),
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-an", out_mp4
    ]
    subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)


def create_trailer_short(final_video, out_short):
    print("Extracting 50s vertical Movie Trailer Short from Cold Open...")
    vf_filter = (
        "split[original][copy];"
        "[copy]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,boxblur=20:10[bg];"
        "[original]scale=1080:-2[fg];"
        "[bg][fg]overlay=(W-w)/2:(H-h)/2"
    )
    subprocess.run([
        "ffmpeg", "-y", "-ss", "00:00:02", "-i", final_video,
        "-t", "50", "-filter_complex", vf_filter,
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
        "-c:a", "aac", "-b:a", "128k", out_short
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)


def get_global_prime_schedule():
    now_utc = datetime.now(timezone.utc)
    target = now_utc.replace(hour=14, minute=30, second=0, microsecond=0)
    if now_utc >= target - timedelta(minutes=15):
        target += timedelta(days=1)
    return target.strftime("%Y-%m-%dT%H:%M:%SZ")


def post_engagement_comment(video_id, question_text):
    try:
        comment_body = {
            "snippet": {
                "videoId": video_id,
                "topLevelComment": {
                    "snippet": {"textOriginal": question_text}
                }
            }
        }
        youtube.commentThreads().insert(part="snippet", body=comment_body).execute()
        print("Posted first engagement comment successfully!")
    except Exception as e:
        print("Comment note:", e)


def upload_and_save(final_video, thumb_path, plan, chapter_timestamps):
    publish_time = get_global_prime_schedule()
    chapters_block = "\n".join(chapter_timestamps)
    full_description = (
        f"{plan['yt_description']}\n\n"
        f"MOVIE CHAPTERS:\n{chapters_block}\n\n"
        "#HistoryDocumentary #CinematicHistory #WorldHistory #AncientMystery #FullMovie"
    )
    body = {
        "snippet": {
            "title": plan["yt_title"][:95],
            "description": full_description[:4900],
            "tags": ["history documentary", "cinematic history", "world history", "ancient mystery", "full documentary movie"],
            "categoryId": "27",
            "defaultLanguage": "en",
            "defaultAudioLanguage": "en"
        },
        "status": {
            "privacyStatus": "private",
            "publishAt": publish_time,
            "selfDeclaredMadeForKids": False
        }
    }
    media = MediaFileUpload(final_video, chunksize=1024 * 1024 * 5, resumable=True)
    req = youtube.videos().insert(part="snippet,status", body=body, media_body=media)
    response = None
    while response is None:
        status, response = req.next_chunk()
    vid_id = response["id"]
    print(f"Uploaded and Scheduled for Global Prime Time ({publish_time})! Video ID:", vid_id)

    try:
        youtube.thumbnails().set(videoId=vid_id, media_body=MediaFileUpload(thumb_path)).execute()
        print("Custom Thumbnail Uploaded Successfully!")
    except Exception as e:
        print("Thumbnail upload note:", e)

    q_text = plan.get("pinned_question", "What shocked you the most in this movie? Share your thoughts below!")
    post_engagement_comment(vid_id, q_text)

    past_topics.append(plan["topic"])
    with open(HISTORY_FILE, "w", encoding="utf-8") as f:
        json.dump(past_topics, f, ensure_ascii=False, indent=2)

    latest_meta = {
        "video_id": vid_id,
        "topic": plan["topic"],
        "yt_title": plan["yt_title"],
        "trailer_used": False,
        "created_at": datetime.now(timezone.utc).isoformat()
    }
    with open("latest_long_meta.json", "w", encoding="utf-8") as f:
        json.dump(latest_meta, f, ensure_ascii=False, indent=2)


def main():
    os.makedirs("work", exist_ok=True)
    recent, top_perf, low_perf = analyze_channel_performance()

    if os.path.exists(CHECKPOINT_FILE):
        with open(CHECKPOINT_FILE, "r", encoding="utf-8") as f:
            state = json.load(f)
        plan = state["plan"]
        completed_chapters = state["completed_chapters"]
        chapter_timestamps = state["chapter_timestamps"]
        elapsed_seconds = state["elapsed_seconds"]
        print(f"Resuming Movie Documentary from Checkpoint: {plan['topic']} ({len(completed_chapters)} chapters done)")
    else:
        num_chapters = random.choice((40, 42, 44))
        plan = plan_movie_documentary(recent, top_perf, low_perf, num_chapters)
        completed_chapters = []
        chapter_timestamps = []
        elapsed_seconds = 0.0
        with open(CHECKPOINT_FILE, "w", encoding="utf-8") as f:
            json.dump({
                "plan": plan,
                "completed_chapters": completed_chapters,
                "chapter_timestamps": chapter_timestamps,
                "elapsed_seconds": elapsed_seconds
            }, f, ensure_ascii=False, indent=2)

    chapters = plan["chapters"]
    total_ch = len(chapters)
    print(f"Building High-Retention 3D Cinematic Movie: {plan['topic']} ({total_ch} Chapters)")

    thumb_file = "work/thumbnail.jpg"
    if not os.path.exists(thumb_file):
        generate_thumbnail(plan, thumb_file)

    bgm_file = "work/bgm.m4a"
    whoosh_file = "work/whoosh.m4a"
    boom_file = "work/boom.m4a"
    if not os.path.exists(bgm_file) or not os.path.exists(whoosh_file) or not os.path.exists(boom_file):
        get_cinematic_bgm(bgm_file, whoosh_file, boom_file)

    last_good_img = "work/last_good.jpg"
    visual_anchor = plan.get("visual_anchor", "3D animated cinema movie style, dramatic lighting, volumetric fog")

    for ch_idx, ch_title in enumerate(chapters, 1):
        ch_mp4 = f"work/chapter_{ch_idx}.mp4"
        if ch_mp4 in completed_chapters and os.path.exists(ch_mp4):
            continue

        print(f"Building Chapter {ch_idx}/{total_ch}: {ch_title}")
        scenes = generate_chapter_scenes(plan["topic"], ch_title, ch_idx, total_ch)
        scene_files = []
        chapter_duration = 0.0

        for s_idx, sc in enumerate(scenes):
            aud_f = f"work/aud_{s_idx}.mp3"
            aud_sfx_f = f"work/aud_sfx_{s_idx}.m4a"
            vid_only = f"work/vid_{s_idx}.mp4"
            clp_f = f"work/clp_{s_idx}.mp4"
            img_f = f"work/img_{s_idx}.jpg"

            text_line = sc.get("text", sc.get("narration", "")).strip()
            if text_line:
                text_line = text_line[0].upper() + text_line[1:]
            emotion = sc.get("emotion", "action" if s_idx == 0 else "suspense")

            asyncio.run(make_human_audio(text_line, emotion, aud_f))
            dur = get_duration(aud_f) + 0.22

            if s_idx == 0 or s_idx == len(scenes) - 1:
                subprocess.run([
                    "ffmpeg", "-y", "-i", aud_f, "-i", boom_file,
                    "-filter_complex", "[0:a][1:a]amix=inputs=2:duration=first[aout]",
                    "-map", "[aout]", "-c:a", "aac", "-b:a", "128k", aud_sfx_f
                ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
            elif s_idx % 3 == 0:
                subprocess.run([
                    "ffmpeg", "-y", "-i", aud_f, "-i", whoosh_file,
                    "-filter_complex", "[0:a][1:a]amix=inputs=2:duration=first[aout]",
                    "-map", "[aout]", "-c:a", "aac", "-b:a", "128k", aud_sfx_f
                ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
            else:
                subprocess.run([
                    "ffmpeg", "-y", "-i", aud_f, "-c:a", "aac", "-b:a", "128k", aud_sfx_f
                ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)

            scene_prompt = f"{visual_anchor}. {sc['visual_desc']}"
            use_ai_video = (s_idx in (0, 1, len(scenes) - 1))
            if not (use_ai_video and generate_ai_video_clip(scene_prompt, dur, vid_only, scene_idx=s_idx)):
                if download_cinematic_image(scene_prompt, img_f):
                    Image.open(img_f).save(last_good_img, "JPEG")
                elif os.path.exists(last_good_img):
                    Image.open(last_good_img).save(img_f, "JPEG")
                else:
                    Image.new("RGB", (1280, 720), (15, 20, 35)).save(img_f, "JPEG")
                render_cinematic_vfx(img_f, dur, vid_only, scene_idx=s_idx)
                if os.path.exists(img_f):
                    os.remove(img_f)

            subprocess.run([
                "ffmpeg", "-y", "-i", vid_only, "-i", aud_sfx_f,
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
                "-c:a", "aac", "-b:a", "128k", "-shortest", clp_f
            ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)

            scene_files.append(clp_f)
            chapter_duration += dur
            os.remove(vid_only)
            os.remove(aud_f)
            os.remove(aud_sfx_f)

        if not scene_files:
            continue

        list_txt = f"work/ch_{ch_idx}.txt"
        with open(list_txt, "w") as f:
            for sf in scene_files:
                f.write(f"file '{os.path.abspath(sf)}'\n")
        subprocess.run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", list_txt, "-c", "copy", ch_mp4], check=True)

        for sf in scene_files:
            os.remove(sf)

        ts_label = format_yt_timestamp(elapsed_seconds)
        chapter_timestamps.append(f"{ts_label} {ch_title}")
        elapsed_seconds += chapter_duration
        completed_chapters.append(ch_mp4)

        with open(CHECKPOINT_FILE, "w", encoding="utf-8") as f:
            json.dump({
                "plan": plan,
                "completed_chapters": completed_chapters,
                "chapter_timestamps": chapter_timestamps,
                "elapsed_seconds": elapsed_seconds
            }, f, ensure_ascii=False, indent=2)

    with open("work/final_list.txt", "w") as f:
        for cv in completed_chapters:
            f.write(f"file '{os.path.abspath(cv)}'\n")
    merged_video = "work/merged_raw.mp4"
    subprocess.run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", "work/final_list.txt", "-c", "copy", merged_video], check=True)

    final_video = "final_documentary.mp4"
    subprocess.run([
        "ffmpeg", "-y", "-i", merged_video, "-i", bgm_file,
        "-filter_complex",
        "[1:a][0:a]sidechaincompress=threshold=0.02:ratio=7:attack=40:release=250[ducked];"
        "[0:a][ducked]amix=inputs=2:duration=first[aout]",
        "-map", "0:v", "-map", "[aout]", "-c:v", "copy", "-c:a", "aac", "-b:a", "128k", final_video
    ], check=True)

    create_trailer_short(final_video, "latest_trailer_short.mp4")
    upload_and_save(final_video, thumb_file, plan, chapter_timestamps)

    if os.path.exists(CHECKPOINT_FILE):
        os.remove(CHECKPOINT_FILE)


if __name__ == "__main__":
    main()
