import os
import json
import time
import random
import urllib.parse
import asyncio
import subprocess
from datetime import datetime, timedelta, timezone
import requests
import edge_tts
from PIL import Image, ImageDraw, ImageFont
from google import genai
from google.genai import types
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

GEMINI_KEY = os.environ["GEMINI_API_KEY"]
client = genai.Client(api_key=GEMINI_KEY)

TOKEN_URL = "https://oauth2." + "googleapis.com" + "/token"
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
    prompt = f"""
    You are a viral global English movie-style documentary director and YouTube SEO strategist (like MagnatesMedia, Lemmino, Dan Carlin).
    Recent channel videos: {recent_titles}
    Already covered topics (DO NOT REPEAT): {past_topics}
    
    SELF-LEARNING ANALYTICS DATA FROM THIS CHANNEL:
    - Highest Performing Videos (Study what worked best in title, curiosity gap & theme): {top_performers}
    - Lowest Performing Videos (Avoid weak angles or boring phrasing): {low_performers}
    
    Using insights from the highest-performing videos above, pick ONE epic, suspenseful historical, geopolitical, or mystery topic for a {approx_hours}-hour ({num_chapters} chapters) worldwide English documentary.
    Structure the chapters like a thrilling cinema screenplay so viewers stay hooked from start to finish.
    Return ONLY valid JSON:
    {{
        "topic": "Topic name",
        "yt_title": "High-CTR Curiosity-Gap English YouTube Title inspired by top performers",
        "thumb_text": "3-4 WORDS IN CAPS FOR THUMBNAIL",
        "thumb_prompt": "Dramatic cinematic movie poster art without text, high contrast, glowing rim light, 16:9",
        "yt_description": "Detailed SEO description in English with chapters overview",
        "pinned_question": "An intriguing, thought-provoking English question about this story to spark viewer comments",
        "chapters": [
            "Chapter 1: The Cold Open & The Spark",
            "Chapter 2 title"
        ]
    }}
    Generate exactly {num_chapters} thrilling chapter titles inside the chapters list.
    """
    for _ in range(3):
        try:
            res = client.models.generate_content(
                model="gemini-3.5-flash-lite",
                contents=prompt,
                config=types.GenerateContentConfig(response_mime_type="application/json")
            )
            data = json.loads(res.text)
            if len(data.get("chapters", list())) >= 10:
                return data
        except Exception as e:
            print("Retrying plan:", e)
            time.sleep(2)
    raise RuntimeError("Failed to plan documentary")

def generate_chapter_scenes(topic, chapter_title, ch_num, total_chapters):
    hook_instruction = ""
    if ch_num == 1:
        hook_instruction = """
        CRITICAL FOR SCENE 1 & 2: Start with a high-tension, dramatic 45-second MOVIE TRAILER COLD OPEN!
        Drop the viewer right into the deadliest battle, darkest secret, or shocking climax before rewinding to how it all began.
        """
    elif ch_num < total_chapters:
        hook_instruction = """
        CRITICAL FOR THE FINAL SCENE (SCENE 15): End this chapter with a gripping MOVIE-STYLE CLIFFHANGER or unanswered mystery that forces the viewer to keep watching the next chapter!
        """

    prompt = f"""
    Topic: {topic}
    Chapter {ch_num} of {total_chapters}: {chapter_title}
    {hook_instruction}
    Write an immersive, thriller-paced, cinematic English narration (~650 words, ~4.8 mins spoken) split into 15 scenes.
    Keep the tone intense, mysterious, and engaging—like a blockbuster historical thriller—never boring or textbook-like.
    Do NOT use double quotes inside narration text.
    For each scene, choose type:
    - "motion": for timelines, battles, strategy, maps, numbers
    - "cinematic": for historical characters, places, mysteries, emotional scenes
    
    Return ONLY valid JSON list:
    [
        {{
            "type": "cinematic",
            "narration": "English thriller storytelling narration...",
            "visual_desc": "Dramatic wide shot of ancient fortress burning under storm clouds, cinematic lighting"
        }},
        {{
            "type": "motion",
            "narration": "English storytelling narration...",
            "visual_desc": "Tactical battle map with glowing red and gold troop movement arrows"
        }}
    ]
    """
    for _ in range(3):
        try:
            res = client.models.generate_content(
                model="gemini-3.5-flash-lite",
                contents=prompt,
                config=types.GenerateContentConfig(response_mime_type="application/json")
            )
            return json.loads(res.text)
        except Exception as e:
            print(f"Retrying chapter {ch_num} JSON:", e)
            time.sleep(2)
    return list()

async def make_audio(text, out_mp3):
    communicate = edge_tts.Communicate(text, "en-US-ChristopherNeural", rate="-3%")
    await communicate.save(out_mp3)

def get_duration(file_path):
    cmd = [
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", file_path
    ]
    return float(subprocess.check_output(cmd).decode().strip())

def create_ambient_bgm(bgm_path):
    cmd = [
        "ffmpeg", "-y", "-f", "lavfi",
        "-i", "anoisesrc=d=15000:c=pink:r=44100:a=0.04",
        "-af", "lowpass=f=210,aecho=0.8:0.88:60:0.4,volume=0.35",
        "-c:a", "aac", "-b:a", "96k", bgm_path
    ]
    subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)

def download_image(prompt, out_jpg):
    encoded = urllib.parse.quote(prompt + ", epic movie still, layered depth, 4k, dramatic chiaroscuro lighting")
    base_img_url = "https://image." + "pollinations.ai" + "/prompt/"
    url = f"{base_img_url}{encoded}?width=1280&height=720&nologo=true&seed={random.randint(1, 99999)}"
    for _ in range(3):
        try:
            r = requests.get(url, timeout=45)
            if r.status_code == 200 and len(r.content) > 5000:
                with open(out_jpg, "wb") as f:
                    f.write(r.content)
                return True
        except Exception:
            time.sleep(2)
    return False

def generate_thumbnail(plan, out_thumb):
    raw_img = "work/raw_thumb.jpg"
    if download_image(plan["thumb_prompt"], raw_img):
        img = Image.open(raw_img).convert("RGBA").resize((1280, 720))
    else:
        img = Image.new("RGBA", (1280, 720), (15, 20, 35, 255))

    overlay = Image.new("RGBA", img.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    draw.rectangle([(0, 520), (1280, 720)], fill=(0, 0, 0, 195))
    img = Image.alpha_composite(img, overlay).convert("RGB")

    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 76)
    except Exception:
        font = ImageFont.load_default()

    text = plan.get("thumb_text", "THE UNTOLD STORY").upper()
    bbox = draw.textbbox((0, 0), text, font=font)
    w = bbox[2] - bbox[0]
    x = max(40, (1280 - w) // 2)
    draw.text((x + 4, 584), text, font=font, fill=(0, 0, 0))
    draw.text((x, 580), text, font=font, fill=(255, 215, 0))
    img.save(out_thumb, "JPEG", quality=95)

def render_manim_animation(visual_desc, duration, out_mp4):
    prompt = f"""
    Write a clean, bug-free Manim Community (v0.18+) Python script for a 16:9 dark documentary motion graphic.
    Visual idea: {visual_desc}
    Total animation duration MUST be around {duration:.1f} seconds using self.wait().
    Use dark navy/black background (#0b0f19), glowing gold/red/cyan shapes, arrows, timelines, or geometric maps.
    Use ONLY English text/numbers inside Text() to avoid font issues. Keep code simple so it never crashes.
    Class name MUST be AutoScene(Scene). Return ONLY raw Python code without markdown backticks.
    """
    try:
        res = client.models.generate_content(model="gemini-3.5-flash-lite", contents=prompt)
        code = res.text.strip().removeprefix("```python").removesuffix("```").strip()
        with open("work/scene_anim.py", "w", encoding="utf-8") as f:
            f.write(code)
        subprocess.run(
            ["manim", "-ql", "--fps", "25", "--media_dir", "work/manim_out", "work/scene_anim.py", "AutoScene"],
            timeout=90, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
        rendered = "work/manim_out/videos/scene_anim/480p15/AutoScene.mp4"
        for root, _, files in os.walk("work/manim_out"):
            for file in files:
                if file == "AutoScene.mp4":
                    rendered = os.path.join(root, file)
        if os.path.exists(rendered):
            subprocess.run(
                ["ffmpeg", "-y", "-i", rendered, "-vf", "scale=1280:720", "-t", str(duration), "-an", out_mp4],
                check=True
            )
            return True
    except Exception as e:
        print("Manim fallback to cinematic:", e)
    return False

def render_cinematic_vfx(img_path, duration, out_mp4):
    frames = int(duration * 25)
    motion = f"zoompan=z='min(zoom+0.0015,1.35)':x='iw/2-(iw/zoom/2)+sin(on/20)*15':y='ih/2-(ih/zoom/2)':d={frames}:s=1280x720:fps=25"
    vfx_filter = f"scale=1920:1080,{motion},vignette=PI/4,noise=alls=6:allf=t+u,eq=contrast=1.08:saturation=1.15,format=yuv420p"
    cmd = [
        "ffmpeg", "-y", "-loop", "1", "-i", img_path,
        "-vf", vfx_filter, "-t", str(duration),
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-an", out_mp4
    ]
    subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)

def create_trailer_short(final_video, out_short):
    print("Extracting 50s vertical trailer Short from Cold Open...")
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
                    "snippet": {
                        "textOriginal": question_text
                    }
                }
            }
        }
        youtube.commentThreads().insert(part="snippet", body=comment_body).execute()
        print("Posted first engagement comment successfully!")
    except Exception as e:
        print("Comment note (may require full youtube.force-ssl scope):", e)

def upload_and_save(final_video, thumb_path, plan):
    publish_time = get_global_prime_schedule()
    body = {
        "snippet": {
            "title": plan["yt_title"][:95],
            "description": plan["yt_description"] + "\n\n#HistoryDocumentary #FullMovie #WorldHistory #Mystery",
            "tags": ["history documentary", "full documentary", "world history", "ancient mystery", "historical thriller"],
            "categoryId": "27",
            "defaultLanguage": "en",
            "defaultAudioLanguage": "en"
        },
        "status": {
            "privacyStatus": "private",
            "publishAt": publish_time,
            "selfDeclaredMadeForKids": False,
            "containsSyntheticMedia": True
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

    q_text = plan.get("pinned_question", "What shocked you the most about this story? Share your thoughts below!")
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

    chapter_options = (15, 24, 32, 40)
    num_chapters = random.choice(chapter_options)
    plan = plan_documentary(recent, top_perf, low_perf, num_chapters)
    chapters = plan["chapters"][:num_chapters]
    total_ch = len(chapters)
    print(f"Selected English Movie-Documentary Topic: {plan['topic']} ({total_ch} Chapters)")

    thumb_file = "work/thumbnail.jpg"
    generate_thumbnail(plan, thumb_file)

    bgm_file = "work/bgm.m4a"
    create_ambient_bgm(bgm_file)

    chapter_videos = list()
    for ch_idx, ch_title in enumerate(chapters, 1):
        print(f"Building Chapter {ch_idx}/{total_ch}: {ch_title}")
        scenes = generate_chapter_scenes(plan["topic"], ch_title, ch_idx, total_ch)
        scene_files = list()
        for s_idx, sc in enumerate(scenes):
            aud_f = f"work/aud_{s_idx}.mp3"
            vid_only = f"work/vid_{s_idx}.mp4"
            clp_f = f"work/clp_{s_idx}.mp4"
            img_f = f"work/img_{s_idx}.jpg"

            asyncio.run(make_audio(sc["narration"], aud_f))
            dur = get_duration(aud_f) + 0.3

            success = False
            if sc.get("type") == "motion":
                success = render_manim_animation(sc["visual_desc"], dur, vid_only)

            if not success:
                if download_image(sc["visual_desc"], img_f):
                    render_cinematic_vfx(img_f, dur, vid_only)
                    os.remove(img_f)
                    success = True

            if success and os.path.exists(vid_only):
                subprocess.run([
                    "ffmpeg", "-y", "-i", vid_only, "-i", aud_f,
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
                    "-c:a", "aac", "-b:a", "128k", "-shortest", clp_f
                ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
                scene_files.append(clp_f)
                os.remove(vid_only)
            os.remove(aud_f)

        list_txt = f"work/ch_{ch_idx}.txt"
        with open(list_txt, "w") as f:
            for sf in scene_files:
                f.write(f"file '{os.path.abspath(sf)}'\n")
        ch_mp4 = f"work/chapter_{ch_idx}.mp4"
        subprocess.run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", list_txt, "-c", "copy", ch_mp4], check=True)
        chapter_videos.append(ch_mp4)
        for sf in scene_files:
            os.remove(sf)

    with open("work/final_list.txt", "w") as f:
        for cv in chapter_videos:
            f.write(f"file '{os.path.abspath(cv)}'\n")
    merged_video = "work/merged_raw.mp4"
    subprocess.run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", "work/final_list.txt", "-c", "copy", merged_video], check=True)

    final_video = "final_documentary.mp4"
    subprocess.run([
        "ffmpeg", "-y", "-i", merged_video, "-i", bgm_file,
        "-filter_complex", "[0:a][1:a]amix=inputs=2:duration=first:dropout_transition=2[aout]",
        "-map", "0:v", "-map", "[aout]", "-c:v", "copy", "-c:a", "aac", "-b:a", "128k", final_video
    ], check=True)

    create_trailer_short(final_video, "latest_trailer_short.mp4")
    upload_and_save(final_video, thumb_file, plan)

main()
