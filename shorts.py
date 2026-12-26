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
from PIL import Image
from google import genai
from google.genai import types
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

GEMINI_KEY = os.environ["GEMINI_API_KEY"]
client = genai.Client(api_key=GEMINI_KEY)

GEMINI_MODELS = ["gemini-3.5-flash-lite", "gemini-2.5-flash-lite", "gemini-2.0-flash"]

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
    past_shorts = []


def generate_gemini_json(prompt):
    last_err = None
    for attempt in range(6):
        mdl = GEMINI_MODELS[attempt % len(GEMINI_MODELS)]
        try:
            res = client.models.generate_content(
                model=mdl,
                contents=prompt,
                config=types.GenerateContentConfig(response_mime_type="application/json")
            )
            return json.loads(res.text)
        except Exception as e:
            last_err = e
            wait_sec = 8 * (attempt + 1)
            print(f"Retrying Gemini ({mdl}, attempt {attempt + 1}): {e} -> waiting {wait_sec}s...")
            time.sleep(wait_sec)
    raise RuntimeError(f"Failed Gemini JSON generation: {last_err}")


def analyze_channel_performance():
    try:
        ch_res = youtube.channels().list(part="contentDetails", mine=True).execute()
        uploads_id = ch_res["items"][0]["contentDetails"]["relatedPlaylists"]["uploads"]
        pl_res = youtube.playlistItems().list(part="snippet", playlistId=uploads_id, maxResults=20).execute()
        vid_ids = [item["snippet"]["resourceId"]["videoId"] for item in pl_res.get("items", [])]
        if not vid_ids:
            return "Focus on jaw-dropping historical and mythological mysteries."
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
        return "Focus on high-curiosity global history and epic mystery hooks."


def post_first_comment(video_id, comment_text):
    try:
        body = {
            "snippet": {
                "videoId": video_id,
                "topLevelComment": {
                    "snippet": {"textOriginal": comment_text}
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
            "description": description + "\n\n#Shorts #History #Mystery #Mythology #Cinema",
            "tags": ["shorts", "history facts", "historical mystery", "epic story", "documentary"],
            "categoryId": "27",
            "defaultLanguage": "en",
            "defaultAudioLanguage": "en"
        },
        "status": {
            "privacyStatus": "public",
            "selfDeclaredMadeForKids": False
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
        "You are a viral global English YouTube Shorts creator making ultra-engaging 3D cinematic history and mythology mystery stories.\n"
        f"Channel Analytics Feedback: {perf_insights}\n"
        f"Already covered Shorts (DO NOT REPEAT): {past_shorts[-40:]}\n\n"
        "Create ONE high-retention 42-second English YouTube Short split into 10 FAST-PACED scenes (~115 words total, ~11 words per scene).\n"
        "STYLE RULES:\n"
        "1. Scene 1 MUST be a shocking 3-second first-person or curiosity-gap hook (e.g., 'I ate your grandfather's meal... and the reason is darker than you think').\n"
        "2. Mix 'narrator' and expressive 'character' voices so it feels like a live movie scene, never boring.\n"
        "3. Write out all abbreviations in full words (write miles instead of mi, B.C. instead of BC). Do NOT use double quotes inside text.\n"
        "Return ONLY valid JSON:\n"
        "{\n"
        '  "topic": "Short topic name",\n'
        '  "yt_title": "Viral Curiosity English Title #Shorts",\n'
        '  "yt_description": "Engaging 2-line English description",\n'
        '  "hook_comment": "A short intriguing question for viewers to debate in the comments",\n'
        '  "scenes": [\n'
        '    {"speaker": "narrator", "text": "Short punchy line (10-12 words)...", "visual_desc": "Epic 3D cinematic movie still, colossal scale, dramatic lighting, volumetric fog, photorealistic textures, vertical 9:16"}\n'
        "  ]\n"
        "}\n"
        "Generate exactly 10 scenes. Speaker must be 'narrator', 'hero', or 'villain'."
    )
    return generate_gemini_json(prompt)


async def make_expressive_audio(text, speaker, out_mp3):
    voice_map = {
        "narrator": ("en-US-ChristopherNeural", "+8%", "+0Hz"),
        "hero": ("en-US-GuyNeural", "+6%", "+4Hz"),
        "villain": ("en-US-EricNeural", "+4%", "-8Hz"),
    }
    voice, rate, pitch = voice_map.get(speaker, ("en-US-ChristopherNeural", "+8%", "+0Hz"))
    communicate = edge_tts.Communicate(text, voice, rate=rate, pitch=pitch)
    await communicate.save(out_mp3)


def get_duration(file_path):
    cmd = [
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", file_path
    ]
    return float(subprocess.check_output(cmd).decode().strip())


def format_srt_time(seconds):
    hrs = int(seconds // 3600)
    mins = int((seconds % 3600) // 60)
    secs = int(seconds % 60)
    millis = int((seconds - int(seconds)) * 1000)
    return f"{hrs:02d}:{mins:02d}:{secs:02d},{millis:03d}"


def build_subtitles(scenes_with_times, srt_path):
    with open(srt_path, "w", encoding="utf-8") as f:
        idx = 1
        for start_t, end_t, text in scenes_with_times:
            words = text.split()
            chunks = [" ".join(words[i:i + 4]) for i in range(0, len(words), 4)]
            if not chunks:
                continue
            step = (end_t - start_t) / len(chunks)
            for c_i, chunk in enumerate(chunks):
                c_start = start_t + c_i * step
                c_end = start_t + (c_i + 1) * step
                f.write(f"{idx}\n{format_srt_time(c_start)} --> {format_srt_time(c_end)}\n{chunk.upper()}\n\n")
                idx += 1


def download_cinematic_image(prompt, out_jpg):
    clean_prompt = urllib.parse.quote(
        f"{prompt}, IMAX 3D cinematic movie frame, Unreal Engine 5 hyper-detailed render, "
        "dramatic rim lighting, atmospheric mist, epic scale, vertical 9:16, no text, no watermark"
    )
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
    }
    models = ["flux", "turbo", "flux"]
    for attempt, mdl in enumerate(models):
        try:
            seed = random.randint(1, 9999999)
            url = f"https://image.pollinations.ai/prompt/{clean_prompt}?width=720&height=1280&model={mdl}&nologo=true&seed={seed}"
            r = requests.get(url, headers=headers, timeout=55)
            if r.status_code == 200 and len(r.content) > 5000 and "image" in r.headers.get("Content-Type", ""):
                img = Image.open(BytesIO(r.content)).convert("RGB")
                img = img.resize((720, 1280), Image.Resampling.LANCZOS)
                img.save(out_jpg, "JPEG", quality=92)
                return True
        except Exception as e:
            print(f"Pollinations ({mdl}) retry {attempt + 1}:", e)
        time.sleep(3)
    return False


def create_sound_design(bgm_path, whoosh_path):
    subprocess.run([
        "ffmpeg", "-y", "-f", "lavfi",
        "-i", "anoisesrc=d=70:c=pink:r=44100:a=0.06",
        "-af", "lowpass=f=180,aecho=0.8:0.88:80:0.45,volume=0.5",
        "-c:a", "aac", "-b:a", "96k", bgm_path
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)

    subprocess.run([
        "ffmpeg", "-y", "-f", "lavfi",
        "-i", "anoisesrc=d=0.35:c=brown:r=44100:a=0.35",
        "-af", "afade=t=in:ss=0:d=0.05,afade=t=out:st=0.12:d=0.23,lowpass=f=450",
        "-c:a", "aac", "-b:a", "96k", whoosh_path
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)


def render_vertical_vfx(img_path, duration, out_mp4, scene_idx=0):
    frames = int(duration * 25)
    effects = [
        f"zoompan=z='min(zoom+0.0035,1.38)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s=1080x1920:fps=25",
        f"zoompan=z='1.28':x='if(eq(on,1),0,min(x+3,iw-iw/zoom))':y='ih/2-(ih/zoom/2)':d={frames}:s=1080x1920:fps=25",
        f"zoompan=z='1.28':x='if(eq(on,1),iw-iw/zoom,max(x-3,0))':y='ih/2-(ih/zoom/2)':d={frames}:s=1080x1920:fps=25",
        f"zoompan=z='max(1.38-0.0035*on,1.0)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s=1080x1920:fps=25",
    ]
    motion = effects[scene_idx % len(effects)]
    vfx_filter = f"scale=1440:2560,{motion},eq=contrast=1.12:saturation=1.25,format=yuv420p"
    cmd = [
        "ffmpeg", "-y", "-loop", "1", "-i", img_path,
        "-vf", vfx_filter, "-t", str(duration),
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-an", out_mp4
    ]
    subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)


def main():
    meta_file = "latest_long_meta.json"
    trailer_file = "latest_trailer_short.mp4"

    if os.path.exists(meta_file) and os.path.exists(trailer_file):
        with open(meta_file, "r", encoding="utf-8") as f:
            meta = json.load(f)
        if not meta.get("trailer_used", True):
            print("Uploading Trailer Short for Latest Long Documentary:", meta["topic"])
            title = f"{meta['yt_title'][:70]} (Movie Trailer) #Shorts"
            desc = (
                f"Watch the full 3+ hour cinematic documentary on our channel: https://youtu.be/{meta['video_id']}\n\n"
                f"Discover the full untold story of {meta['topic']}."
            )
            hook_c = f"Would you survive {meta['topic']}? Watch the full movie-length documentary on our channel!"
            upload_short_video(trailer_file, title, desc, hook_c)
            meta["trailer_used"] = True
            with open(meta_file, "w", encoding="utf-8") as f:
                json.dump(meta, f, ensure_ascii=False, indent=2)
            return

    os.makedirs("work_short", exist_ok=True)
    perf_insights = analyze_channel_performance()
    plan = plan_short(perf_insights)
    print("Building 3D Cinematic English Short:", plan["topic"])

    bgm_file = "work_short/bgm.m4a"
    whoosh_file = "work_short/whoosh.m4a"
    create_sound_design(bgm_file, whoosh_file)

    clip_files = []
    scenes_timeline = []
    current_time = 0.0
    last_good_img = "work_short/last_good.jpg"

    for idx, sc in enumerate(plan["scenes"][:10]):
        aud_f = f"work_short/aud_{idx}.mp3"
        aud_sfx_f = f"work_short/aud_sfx_{idx}.m4a"
        img_f = f"work_short/img_{idx}.jpg"
        vid_f = f"work_short/vid_{idx}.mp4"
        clp_f = f"work_short/clp_{idx}.mp4"

        text_line = sc.get("text", sc.get("narration", ""))
        speaker = sc.get("speaker", "narrator")
        asyncio.run(make_expressive_audio(text_line, speaker, aud_f))
        dur = get_duration(aud_f) + 0.15

        subprocess.run([
            "ffmpeg", "-y", "-i", aud_f, "-i", whoosh_file,
            "-filter_complex", "[0:a][1:a]amix=inputs=2:duration=first[aout]",
            "-map", "[aout]", "-c:a", "aac", "-b:a", "128k", aud_sfx_f
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)

        if download_cinematic_image(sc["visual_desc"], img_f):
            Image.open(img_f).save(last_good_img, "JPEG")
        elif os.path.exists(last_good_img):
            Image.open(last_good_img).save(img_f, "JPEG")
        else:
            Image.new("RGB", (720, 1280), (15, 20, 35)).save(img_f, "JPEG")

        render_vertical_vfx(img_f, dur, vid_f, scene_idx=idx)
        subprocess.run([
            "ffmpeg", "-y", "-i", vid_f, "-i", aud_sfx_f,
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
            "-c:a", "aac", "-b:a", "128k", "-shortest", clp_f
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)

        clip_files.append(clp_f)
        scenes_timeline.append((current_time, current_time + dur, text_line))
        current_time += dur

    srt_file = "work_short/captions.srt"
    build_subtitles(scenes_timeline, srt_file)

    with open("work_short/list.txt", "w") as f:
        for cf in clip_files:
            f.write(f"file '{os.path.abspath(cf)}'\n")

    merged = "work_short/merged.mp4"
    subprocess.run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", "work_short/list.txt", "-c", "copy", merged], check=True)

    final_short = "final_short.mp4"
    sub_style = "FontName=DejaVu Sans,FontSize=18,Bold=1,PrimaryColour=&H0000FFFF,OutlineColour=&H00000000,BorderStyle=1,Outline=3,Shadow=2,Alignment=2,MarginV=380"
    subprocess.run([
        "ffmpeg", "-y", "-i", merged, "-i", bgm_file,
        "-filter_complex",
        f"[0:v]subtitles={srt_file}:force_style='{sub_style}'[vout];"
        "[1:a][0:a]sidechaincompress=threshold=0.02:ratio=6:attack=50:release=300[ducked];"
        "[0:a][ducked]amix=inputs=2:duration=first[aout]",
        "-map", "[vout]", "-map", "[aout]",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
        "-c:a", "aac", "-b:a", "128k", "-t", "58", final_short
    ], check=True)

    hook_comment = plan.get("hook_comment", "What shocked you most about this story? Drop your thoughts below!")
    upload_short_video(final_short, plan["yt_title"], plan["yt_description"], hook_comment)

    past_shorts.append(plan["topic"])
    with open(SHORTS_HISTORY, "w", encoding="utf-8") as f:
        json.dump(past_shorts, f, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
