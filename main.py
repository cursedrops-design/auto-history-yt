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
    base_host = "https://image.pollinations.ai/prompt/"

    models = ["flux", "turbo", "flux"]
    for attempt, mdl in enumerate(models):
        try:
            seed = random.randint(1, 9999999)
            url = base_host + clean_prompt + f"?width=1280&height=720&model={mdl}&nologo=true&seed={seed}"
            r = requests.get(url, headers=headers, timeout=50)
            if r.status_code == 200 and len(r.content) > 5000 and "image" in r.headers.get("Content-Type", ""):
                img = Image.open(BytesIO(r.content)).convert("RGB")
                img = img.resize((1280, 720), Image.Resampling.LANCZOS)
                img.save(out_jpg, "JPEG", quality=92)
                return True
        except Exception as e:
            print(f"Pollinations ({mdl}) retry {attempt + 1}:", e)
        time.sleep(3)

    try:
        seed = random.randint(1, 9999999)
        url = base_host + clean_prompt + f"?width=1280&height=720&nologo=true&seed={seed}"
        r = requests.get(url, headers=headers, timeout=50)
        if r.status_code == 200 and len(r.content) > 5000:
            img = Image.open(BytesIO(r.content)).convert("RGB")
            img = img.resize((1280, 720), Image.Resampling.LANCZOS)
            img.save(out_jpg, "JPEG", quality=92)
            return True
    except Exception as e:
        print("Default endpoint note:", e)

    return False


def generate_thumbnail(plan, out_thumb):
    raw_img = "work/raw_thumb.jpg"
    if download_cartoon_image(plan["thumb_prompt"], raw_img):
        img = Image.open(raw_img).convert("RGBA").resize((1280, 720))
    else:
        img = Image.new("RGBA", (1280, 720), (15, 20, 35, 255))

    rgb_temp = img.convert("RGB")
    rgb_temp = ImageEnhance.Contrast(rgb_temp).enhance(1.30)
    rgb_temp = ImageEnhance.Color(rgb_temp).enhance(1.35)
    img = rgb_temp.convert("RGBA")

    gradient = Image.new("RGBA", (1280, 720), (0, 0, 0, 0))
    g_draw = ImageDraw.Draw(gradient)
    for y in range(720):
        alpha_y = int(max(0, (y - 340) / 380) * 215)
        g_draw.line([(0, y), (1280, y)], fill=(5, 5, 10, alpha_y))
    for x in range(650):
        alpha_x = int(((650 - x) / 650) * 140)
        g_draw.line([(x, 0), (x, 720)], fill=(5, 5, 10, alpha_x))

    img = Image.alpha_composite(img, gradient)

    border = Image.new("RGBA", (1280, 720), (0, 0, 0, 0))
    b_draw = ImageDraw.Draw(border)
    b_draw.rectangle([(0, 0), (1279, 719)], outline=(220, 20, 40, 220), width=10)
    img = Image.alpha_composite(img, border).convert("RGB")

    draw = ImageDraw.Draw(img)
    try:
        font_big = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 84)
        font_sub = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 64)
    except Exception:
        font_big = ImageFont.load_default()
        font_sub = ImageFont.load_default()

    top_txt = plan.get("thumb_text_top", "THEY VANISHED").upper()
    bot_txt = plan.get("thumb_text_bottom", "WITHOUT A TRACE").upper()

    def draw_stroked_text(pos, text, font, fill_color):
        x, y = pos
        for dx in range(-5, 6):
            for dy in range(-5, 6):
                draw.text((x + dx, y + dy), text, font=font, fill=(0, 0, 0))
        draw.text((x, y), text, font=font, fill=fill_color)

    draw_stroked_text((55, 480), top_txt, font_sub, (255, 255, 255))
    draw_stroked_text((55, 560), bot_txt, font_big, (255, 210, 0))

    img.save(out_thumb, "JPEG", quality=95)


def render_cartoon_vfx(img_path, duration, out_mp4, scene_idx=0):
    frames = int(duration * 25)
    effects = [
        f"zoompan=z='min(zoom+0.0028,1.38)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s=1280x720:fps=25",
        f"zoompan=z='1.26':x='if(eq(on,1),0,min(x+2.4,iw-iw/zoom))':y='ih/2-(ih/zoom/2)':d={frames}:s=1280x720:fps=25",
        f"zoompan=z='1.26':x='if(eq(on,1),iw-iw/zoom,max(x-2.4,0))':y='ih/2-(ih/zoom/2)':d={frames}:s=1280x720:fps=25",
        f"zoompan=z='max(1.38-0.0028*on,1.0)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s=1280x720:fps=25",
    ]
    motion = effects[scene_idx % len(effects)]
    vfx_filter = f"scale=1920:1080,{motion},eq=contrast=1.10:saturation=1.24,format=yuv420p"
    cmd = [
        "ffmpeg", "-y", "-loop", "1", "-i", img_path,
        "-vf", vfx_filter, "-t", str(duration),
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "23", "-an", out_mp4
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
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "23",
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


def upload_and_save(final_video, thumb_path, plan, chapters_text):
    publish_time = get_global_prime_schedule()
    full_desc = (
        f"{plan['yt_description']}\n\n"
        f"CHAPTERS:\n{chapters_text}\n\n"
        "#HistoryDocumentary #FullMovie #WorldHistory #Mystery"
    )
    body = {
        "snippet": {
            "title": plan["yt_title"][:95],
            "description": full_desc[:4900],
            "tags": ["history documentary", "full movie documentary", "world history", "ancient mystery", "historical thriller"],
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
    plan_file = "work/current_plan.json"

    if os.path.exists(plan_file):
        with open(plan_file, "r", encoding="utf-8") as f:
            plan = json.load(f)
        print(f"Resuming saved plan: {plan['topic']}")
    else:
        recent, top_perf, low_perf = analyze_channel_performance()
        chapter_options = (40, 44, 48)
        num_chapters = random.choice(chapter_options)
        plan = plan_documentary(recent, top_perf, low_perf, num_chapters)
        with open(plan_file, "w", encoding="utf-8") as f:
            json.dump(plan, f, ensure_ascii=False, indent=2)

    chapters = plan["chapters"]
    total_ch = len(chapters)
    print(f"Building Mega-Documentary: {plan['topic']} ({total_ch} Chapters)")

    thumb_file = "work/thumbnail.jpg"
    if not os.path.exists(thumb_file):
        generate_thumbnail(plan, thumb_file)

    bgm_file = "work/bgm.m4a"
    if not os.path.exists(bgm_file):
        create_cinematic_bgm(bgm_file)

    chapter_videos = list()
    timestamp_lines = list()
    cumulative_seconds = 0.0
    last_good_img = "work/last_good.jpg"
    story_so_far = "Introduction not started yet."

    for ch_idx, ch_title in enumerate(chapters, 1):
        ch_mp4 = f"work/chapter_{ch_idx}.mp4"
        if os.path.exists(ch_mp4) and os.path.getsize(ch_mp4) > 10000:
            print(f"Chapter {ch_idx}/{total_ch} already rendered, skipping...")
            timestamp_lines.append(f"{format_timestamp(cumulative_seconds)} {ch_title}")
            cumulative_seconds += get_duration(ch_mp4)
            chapter_videos.append(ch_mp4)
            story_so_far += f" | Ch {ch_idx}: {ch_title}"
            continue

        print(f"Building Chapter {ch_idx}/{total_ch}: {ch_title}")
        scenes, ch_summary = generate_chapter_scenes(plan["topic"], ch_title, ch_idx, total_ch, story_so_far)
        story_so_far += f" | Ch {ch_idx}: {ch_summary}"

        scene_files = list()
        for s_idx, sc in enumerate(scenes):
            aud_f = f"work/aud_{s_idx}.mp3"
            vid_only = f"work/vid_{s_idx}.mp4"
            clp_f = f"work/clp_{s_idx}.mp4"
            img_f = f"work/img_{s_idx}.jpg"

            asyncio.run(make_audio(sc["narration"], aud_f))
            dur = get_duration(aud_f) + 0.15

            if download_cartoon_image(sc["visual_desc"], img_f):
                Image.open(img_f).save(last_good_img, "JPEG")
            elif os.path.exists(last_good_img):
                Image.open(last_good_img).save(img_f, "JPEG")
            else:
                Image.new("RGB", (1280, 720), (20, 25, 45)).save(img_f, "JPEG")

            render_cartoon_vfx(img_f, dur, vid_only, scene_idx=s_idx)
            os.remove(img_f)

            subprocess.run([
                "ffmpeg", "-y", "-i", vid_only, "-i", aud_f,
                "-c:v", "libx264", "-preset", "ultrafast", "-crf", "23",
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
        subprocess.run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", list_txt, "-c", "copy", ch_mp4], check=True)

        timestamp_lines.append(f"{format_timestamp(cumulative_seconds)} {ch_title}")
        cumulative_seconds += get_duration(ch_mp4)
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
    chapters_text = "\n".join(timestamp_lines)
    upload_and_save(final_video, thumb_file, plan, chapters_text)

    if os.path.exists(plan_file):
        os.remove(plan_file)


if __name__ == "__main__":
    main()
