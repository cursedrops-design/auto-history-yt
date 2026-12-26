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


def run_ffmpeg(cmd, step_name="FFmpeg"):
    res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if res.returncode != 0:
        print(f"[{step_name} Error]: {res.stderr[-600:]}")
        raise RuntimeError(f"{step_name} failed with exit code {res.returncode}")


def analyze_channel_performance():
    try:
        ch_res = youtube.channels().list(part="contentDetails", mine=True).execute()
        uploads_id = ch_res["items"][0]["contentDetails"]["relatedPlaylists"]["uploads"]
        pl_res = youtube.playlistItems().list(part="snippet", playlistId=uploads_id, maxResults=25).execute()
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
            "description": description + "\n\n#Shorts #History #Mystery #WorldHistory #Thriller",
            "tags": ["shorts", "history facts", "historical mystery", "dark history", "thriller"],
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
    angles = [
        "unsolved historical disappearance",
        "forbidden ancient invention or secret",
        "deadly royal betrayal or assassination",
        "bizarre wartime deception or ghost army",
        "cursed artifact or archaeological mystery"
    ]
    chosen_angle = random.choice(angles)

    prompt = (
        f"You are a Hollywood trailer editor and viral English YouTube Shorts creator (like LEMMiNO, Zack D. Films, Kurzgesagt).\n"
        f"Channel Analytics Feedback: {perf_insights}\n"
        f"Focus Angle for this Short: {chosen_angle}\n"
        f"Already covered Shorts (STRICTLY DO NOT REPEAT ANY OF THESE): {past_shorts[-100:]}\n\n"
        "Create ONE high-retention, fast-paced 45-second English YouTube Short script split into 10 rapid visual scenes (~120 words total, ~12 words per scene).\n"
        "RETENTION RULES:\n"
        "- Scene 1 MUST be an explosive 3-second shock hook that stops viewers from scrolling.\n"
        "- Every scene (4-5 seconds) must advance the mystery rapidly like a movie trailer.\n"
        "- Scene 10 MUST end with a jaw-dropping twist.\n"
        "- Write out all abbreviations in full words (write miles instead of mi, B.C. instead of BC) and spell tricky names phonetically.\n"
        "- Do NOT use double quotes inside narration or hook_comment.\n"
        "Return ONLY valid JSON:\n"
        "{\n"
        '  "topic": "Unique short topic name",\n'
        '  "yt_title": "High-CTR Curiosity English Title #Shorts",\n'
        '  "yt_description": "Engaging 2-line English description",\n'
        '  "hook_comment": "A short intriguing question for viewers to debate in the comments",\n'
        '  "scenes": [\n'
        '    {"narration": "Punchy 10-12 word thriller sentence...", "visual_desc": "Dramatic 2D graphic novel illustration, bold outlines, chiaroscuro lighting, vibrant colors, vertical 9:16"}\n'
        "  ]\n"
        "}\n"
        "Generate exactly 10 scenes."
    )
    models_to_try = ["gemini-2.5-flash", "gemini-2.0-flash", "gemini-1.5-flash"]
    for attempt in range(6):
        mdl = models_to_try[attempt % len(models_to_try)]
        try:
            res = client.models.generate_content(
                model=mdl,
                contents=prompt,
                config=types.GenerateContentConfig(response_mime_type="application/json")
            )
            raw_text = res.text.strip()
            if raw_text.startswith("```"):
                raw_text = raw_text.strip("`").replace("json\n", "", 1).strip()
            data = json.loads(raw_text)
            if len(data.get("scenes", [])) >= 8:
                print(f"Planned Short successfully using {mdl}")
                return data
        except Exception as e:
            wait_sec = 10 * (attempt + 1)
            print(f"Retrying Short plan ({mdl}, attempt {attempt + 1}): {e} -> waiting {wait_sec}s...")
            time.sleep(wait_sec)
    raise RuntimeError("Failed to plan Short after all retries")


def fmt_srt_time(seconds):
    ms = int((seconds - int(seconds)) * 1000)
    total_s = int(seconds)
    hrs = total_s // 3600
    mins = (total_s % 3600) // 60
    secs = total_s % 60
    return f"{hrs:02d}:{mins:02d}:{secs:02d},{ms:03d}"


async def make_audio_and_subs(text, out_mp3, out_srt):
    communicate = edge_tts.Communicate(text, "en-US-ChristopherNeural", rate="+8%")
    word_events = []

    with open(out_mp3, "wb") as f:
        async for chunk in communicate.stream():
            if chunk["type"] == "audio":
                f.write(chunk["data"])
            elif chunk["type"] == "WordBoundary":
                start_sec = chunk["offset"] / 10_000_000
                dur_sec = chunk["duration"] / 10_000_000
                word_events.append((start_sec, start_sec + dur_sec, chunk["text"]))

    srt_lines = []
    idx = 1
    for i in range(0, len(word_events), 3):
        group = word_events[i:i + 3]
        if not group:
            continue
        st = group[0][0]
        en = group[-1][1]
        phrase = " ".join(w[2] for w in group).upper()
        srt_lines.append(f"{idx}\n{fmt_srt_time(st)} --> {fmt_srt_time(en)}\n{phrase}\n")
        idx += 1

    if not srt_lines:
        srt_lines.append(f"1\n00:00:00,000 --> 00:00:05,000\n{text.upper()}\n")

    with open(out_srt, "w", encoding="utf-8") as sf:
        sf.write("\n".join(srt_lines))


def get_duration(file_path):
    cmd = [
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", file_path
    ]
    return float(subprocess.check_output(cmd).decode().strip())


def create_trailer_bgm(bgm_path):
    filter_complex = (
        "sine=f=55:d=70[s1];"
        "sine=f=82.41:d=70[s2];"
        "sine=f=110:d=70,tremolo=f=0.5:d=0.75[s3];"
        "[s1][s2][s3]amix=inputs=3:weights=1.0 0.6 0.4,lowpass=f=190,aecho=0.8:0.9:100:0.45,volume=0.16[out]"
    )
    run_ffmpeg([
        "ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo",
        "-filter_complex", filter_complex, "-map", "[out]",
        "-t", "70", "-ar", "44100", "-ac", "2", "-c:a", "aac", "-b:a", "96k", bgm_path
    ], "Create BGM")


def download_vertical_image(prompt, out_jpg):
    clean_prompt = urllib.parse.quote(
        f"{prompt}, 2D graphic novel animation style, dramatic chiaroscuro lighting, "
        "expressive characters, vibrant colors, bold clean outlines, vertical 9:16, no text"
    )
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
    }
    base_host = "https://image.pollinations.ai/prompt/"

    models = ["flux", "turbo", "flux"]
    for attempt, mdl in enumerate(models):
        try:
            seed = random.randint(1, 9999999)
            url = base_host + clean_prompt + f"?width=720&height=1280&model={mdl}&nologo=true&seed={seed}"
            r = requests.get(url, headers=headers, timeout=60)
            if r.status_code == 200 and len(r.content) > 5000 and "image" in r.headers.get("Content-Type", ""):
                img = Image.open(BytesIO(r.content)).convert("RGB")
                img = img.resize((720, 1280), Image.Resampling.LANCZOS)
                img.save(out_jpg, "JPEG", quality=92)
                print(f"Downloaded 2D Thriller image ({mdl}, attempt {attempt + 1})!")
                return True
        except Exception as e:
            print(f"Pollinations ({mdl}) retry {attempt + 1}:", e)
        time.sleep(3)

    return False


def render_vertical_vfx_with_subs(img_path, srt_path, duration, out_mp4, scene_idx=0):
    frames = max(int(duration * 25), 25)
    effects = [
        f"zoompan=z='min(zoom+0.004,1.38)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s=1080x1920:fps=25",
        f"zoompan=z='1.28':x='if(eq(on,1),0,min(x+3.5,iw-iw/zoom))':y='ih/2-(ih/zoom/2)':d={frames}:s=1080x1920:fps=25",
        f"zoompan=z='1.28':x='if(eq(on,1),iw-iw/zoom,max(x-3.5,0))':y='ih/2-(ih/zoom/2)':d={frames}:s=1080x1920:fps=25",
        f"zoompan=z='max(1.38-0.004*on,1.0)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s=1080x1920:fps=25",
    ]
    motion = effects[scene_idx % len(effects)]
    safe_srt = os.path.abspath(srt_path).replace("\\", "/").replace(":", "\\:")
    sub_style = (
        "FontSize=20,Bold=1,"
        "PrimaryColour=&H0000D7FF,OutlineColour=&H00000000,BackColour=&H80000000,"
        "BorderStyle=1,Outline=3,Shadow=2,Alignment=2,MarginV=360"
    )
    vfx_with_subs = (
        f"scale=1440:2560,{motion},eq=contrast=1.10:saturation=1.24,"
        f"subtitles='{safe_srt}':force_style='{sub_style}',format=yuv420p"
    )
    cmd_subs = [
        "ffmpeg", "-y", "-loop", "1", "-i", img_path,
        "-vf", vfx_with_subs, "-t", str(duration),
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-an", out_mp4
    ]
    try:
        run_ffmpeg(cmd_subs, f"Render Scene {scene_idx} (with subs)")
    except Exception:
        print(f"Subtitle render fallback triggered for scene {scene_idx}...")
        vfx_no_subs = f"scale=1440:2560,{motion},eq=contrast=1.10:saturation=1.24,format=yuv420p"
        cmd_no_subs = [
            "ffmpeg", "-y", "-loop", "1", "-i", img_path,
            "-vf", vfx_no_subs, "-t", str(duration),
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-an", out_mp4
        ]
        run_ffmpeg(cmd_no_subs, f"Render Scene {scene_idx} (fallback)")


def main():
    meta_file = "latest_long_meta.json"
    trailer_file = "latest_trailer_short.mp4"
    yt_prefix = "https://youtu.be/"

    if os.path.exists(meta_file) and os.path.exists(trailer_file):
        with open(meta_file, "r", encoding="utf-8") as f:
            meta = json.load(f)
        if not meta.get("trailer_used", True):
            print("Uploading Trailer Short for Latest Long Documentary:", meta["topic"])
            title = f"{meta['yt_title'][:70]} (Trailer) #Shorts"
            desc = (
                f"Watch the full movie-length documentary on our channel: {yt_prefix}{meta['video_id']}\n\n"
                f"Discover the full untold story of {meta['topic']}."
            )
            hook_c = f"Would you survive this chapter of {meta['topic']}? Watch the full documentary on our channel!"
            upload_short_video(trailer_file, title, desc, hook_c)
            meta["trailer_used"] = True
            with open(meta_file, "w", encoding="utf-8") as f:
                json.dump(meta, f, ensure_ascii=False, indent=2)
            return

    os.makedirs("work_short", exist_ok=True)
    perf_insights = analyze_channel_performance()
    plan = plan_short(perf_insights)
    print("Building High-Retention Trailer Short:", plan["topic"])

    bgm_file = "work_short/bgm.m4a"
    create_trailer_bgm(bgm_file)

    clip_files = []
    last_good_img = "work_short/last_good.jpg"
    for idx, sc in enumerate(plan["scenes"][:10]):
        aud_f = f"work_short/aud_{idx}.mp3"
        srt_f = f"work_short/sub_{idx}.srt"
        img_f = f"work_short/img_{idx}.jpg"
        vid_f = f"work_short/vid_{idx}.mp4"
        clp_f = f"work_short/clp_{idx}.mp4"

        asyncio.run(make_audio_and_subs(sc["narration"], aud_f, srt_f))
        dur = get_duration(aud_f) + 0.12

        if download_vertical_image(sc["visual_desc"], img_f):
            Image.open(img_f).save(last_good_img, "JPEG")
        elif os.path.exists(last_good_img):
            Image.open(last_good_img).save(img_f, "JPEG")
        else:
            Image.new("RGB", (720, 1280), (20, 25, 45)).save(img_f, "JPEG")

        render_vertical_vfx_with_subs(img_f, srt_f, dur, vid_f, scene_idx=idx)
        run_ffmpeg([
            "ffmpeg", "-y", "-i", vid_f, "-i", aud_f,
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
            "-ar", "44100", "-ac", "2", "-c:a", "aac", "-b:a", "128k",
            "-shortest", clp_f
        ], f"Mux Clip {idx}")
        clip_files.append(clp_f)

    with open("work_short/list.txt", "w", encoding="utf-8") as f:
        for cf in clip_files:
            f.write(f"file '{os.path.abspath(cf)}'\n")

    merged = "work_short/merged.mp4"
    run_ffmpeg(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", "work_short/list.txt", "-c", "copy", merged], "Concat Clips")

    final_short = "final_short.mp4"
    run_ffmpeg([
        "ffmpeg", "-y", "-i", merged, "-i", bgm_file,
        "-filter_complex", "[0:a][1:a]amix=inputs=2:duration=first:dropout_transition=2[aout]",
        "-map", "0:v", "-map", "[aout]", "-c:v", "copy",
        "-ar", "44100", "-ac", "2", "-c:a", "aac", "-b:a", "128k",
        "-t", "58", final_short
    ], "Mix Final Short")

    hook_comment = plan.get("hook_comment", "What do you think really happened here? Drop your thoughts below!")
    upload_short_video(final_short, plan["yt_title"], plan["yt_description"], hook_comment)

    past_shorts.append(plan["topic"])
    with open(SHORTS_HISTORY, "w", encoding="utf-8") as f:
        json.dump(past_shorts, f, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
