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
from PIL import Image, ImageDraw, ImageFont
from google import genai
from google.genai import types
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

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

HISTORY_FILE = "uploaded_topics.json"
if os.path.exists(HISTORY_FILE):
    with open(HISTORY_FILE, "r", encoding="utf-8") as f:
        past_topics = json.load(f)
else:
    past_topics = list()


def call_gemini_with_retry(prompt, use_json=True, max_retries=5):
    for attempt in range(max_retries):
        try:
            config = types.GenerateContentConfig(response_mime_type="application/json") if use_json else None
            res = client.models.generate_content(
                model="gemini-3.5-flash-lite",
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
        if len(data.get("chapters", list())) >= 10:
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
    communicate = edge_tts.Communicate(text, "en-US-ChristopherNeural", rate="-2%")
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
        "-i", "anoisesrc=d=18000:c=pink:r=44100:a=0.04",
        "-af", "lowpass=f=210,aecho=0.8:0.88:60:0.4,volume=0.35",
        "-c:a", "aac", "-b:a", "96k", bgm_path
    ]
    subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)


def generate_gemini_cartoon_16x9(prompt, out_jpg):
    try:
        res = client.models.generate_content(
            model="gemini-2.5-flash-image",
            contents=prompt + ", 2D vector cartoon animation style, vibrant colors, crisp clean line art, widescreen 16:9, no text",
            config=types.GenerateContentConfig(
                response_modalities=["IMAGE"],
            )
        )
        for part in res.candidates[0].content.parts:
            if part.inline_data is not None:
                img = Image.open(BytesIO(part.inline_data.data)).convert("RGB")
                img = img.resize((1280, 720), Image.Resampling.LANCZOS)
                img.save(out_jpg, "JPEG", quality=92)
                return True
    except Exception as e:
        print("Gemini Image note:", e)
    return False


def download_cartoon_image(prompt, out_jpg):
    cartoon_prompt = (
        f"{prompt}, 2D cartoon animation style, flat shaded vector illustration, "
        "expressive characters, vibrant colors, clean line art, widescreen 16:9, no text"
    )
    encoded = urllib.parse.quote(cartoon_prompt)
    url = f"https://image.pollinations.ai/prompt/{encoded}?width=1280&height=720&model=flux&nologo=true&seed={random.randint(1, 999999)}"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
    }

    for attempt in range(3):
        try:
            r = requests.get(url, headers=headers, timeout=45)
            if r.status_code == 200 and len(r.content) > 15000 and "image" in r.headers.get("Content-Type", ""):
                img = Image.open(BytesIO(r.content)).convert("RGB")
                img = img.resize((1280, 720), Image.Resampling.LANCZOS)
                img.save(out_jpg, "JPEG", quality=92)
                return True
        except Exception:
            time.sleep(3)

    if generate_gemini_cartoon_16x9(prompt, out_jpg):
        return True

    return False


def generate_thumbnail(plan, out_thumb):
    raw_img = "work/raw_thumb.jpg"
    if download_cartoon_image(plan["thumb_prompt"], raw_img):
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
    left, top, right, bottom = draw.textbbox((0, 0), text, font=font)
    text_width = right - left
    x = max(40, (1280 - text_width) // 2)
    draw.text((x + 4, 584), text, font=font, fill=(0, 0, 0))
    draw.text((x, 580), text, font=font, fill=(255, 215, 0))
    img.save(out_thumb, "JPEG", quality=95)


def render_cartoon_vfx(img_path, duration, out_mp4, scene_idx=0):
    frames = int(duration * 25)
    effects = [
        f"zoompan=z='min(zoom+0.0018,1.32)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s=1280x720:fps=25",
        f"zoompan=z='1.22':x='if(eq(on,1),0,min(x+1.5,iw-iw/zoom))':y='ih/2-(ih/zoom/2)':d={frames}:s=1280x720:fps=25",
        f"zoompan=z='1.22':x='if(eq(on,1),iw-iw/zoom,max(x-1.5,0))':y='ih/2-(ih/zoom/2)':d={frames}:s=1280x720:fps=25",
        f"zoompan=z='max(1.32-0.0018*on,1.0)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s=1280x720:fps=25",
    ]
    motion = effects[scene_idx % len(effects)]
    vfx_filter = f"scale=1920:1080,{motion},eq=contrast=1.08:saturation=1.22,format=yuv420p"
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
        print("Comment note:", e)


def upload_and_save(final_video, thumb_path, plan):
    publish_time = get_global_prime_schedule()
    body = {
        "snippet": {
            "title": plan["yt_title"][:95],
            "description": plan["yt_description"] + "\n\n#HistoryDocumentary #AnimatedHistory #WorldHistory #Mystery",
            "tags": ["history documentary", "animated history", "world history", "ancient mystery", "historical thriller"],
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

    chapter_options = (15, 20, 24)
    num_chapters = random.choice(chapter_options)
    plan = plan_documentary(recent, top_perf, low_perf, num_chapters)
    chapters = plan["chapters"][:num_chapters]
    total_ch = len(chapters)
    print(f"Selected 2D Animated Documentary Topic: {plan['topic']} ({total_ch} Chapters)")

    thumb_file = "work/thumbnail.jpg"
    generate_thumbnail(plan, thumb_file)

    bgm_file = "work/bgm.m4a"
    create_ambient_bgm(bgm_file)

    chapter_videos = list()
    last_good_img = "work/last_good.jpg"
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

            if download_cartoon_image(sc["visual_desc"], img_f):
                Image.open(img_f).save(last_good_img, "JPEG")
            elif os.path.exists(last_good_img):
                Image.open(last_good_img).save(img_f, "JPEG")
            else:
                os.remove(aud_f)
                continue

            render_cartoon_vfx(img_f, dur, vid_only, scene_idx=s_idx)
            os.remove(img_f)

            subprocess.run([
                "ffmpeg", "-y", "-i", vid_only, "-i", aud_f,
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
                "-c:a", "aac", "-b:a", "128k", "-shortest", clp_f
            ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
            scene_files.append(clp_f)
            os.remove(vid_only)
            os.remove(aud_f)

        if not scene_files:
            continue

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


if __name__ == "__main__":
    main()
