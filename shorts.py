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
    past_shorts = list()


def analyze_channel_performance():
    try:
        ch_res = youtube.channels().list(part="contentDetails", mine=True).execute()
        uploads_id = ch_res["items"][0]["contentDetails"]["relatedPlaylists"]["uploads"]
        pl_res = youtube.playlistItems().list(part="snippet", playlistId=uploads_id, maxResults=20).execute()
        vid_ids = [item["snippet"]["resourceId"]["videoId"] for item in pl_res.get("items", list())]
        if not vid_ids:
            return "No past videos yet."
        stats_res = youtube.videos().list(part="snippet,statistics", id=",".join(vid_ids)).execute()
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
            wait_sec = 12 * (attempt + 1)
            print(f"Retrying Short plan (attempt {attempt + 1}): {e} -> waiting {wait_sec}s...")
            time.sleep(wait_sec)
    raise RuntimeError("Failed to plan Short")


async def make_audio(text, out_mp3):
    communicate = edge_tts.Communicate(text, "en-US-ChristopherNeural", rate="+4%")
    await communicate.save(out_mp3)


def get_duration(file_path):
    cmd = [
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", file_path
    ]
    return float(subprocess.check_output(cmd).decode().strip())


def download_vertical_image(prompt, out_jpg):
    clean_prompt = urllib.parse.quote(
        f"{prompt}, 2D cartoon animation style, flat shaded vector illustration, "
        "expressive characters, vibrant colors, clean line art, vertical 9:16, no text"
    )
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
    }

    models = ["flux", "turbo", "flux"]
    for attempt, mdl in enumerate(models):
        try:
            seed = random.randint(1, 9999999)
            url = f"https://image.pollinations.ai/prompt/{clean_prompt}?width=720&height=1280&model={mdl}&nologo=true&seed={seed}"
            r = requests.get(url, headers=headers, timeout=50)
            if r.status_code == 200 and len(r.content) > 5000 and "image" in r.headers.get("Content-Type", ""):
                img = Image.open(BytesIO(r.content)).convert("RGB")
                img = img.resize((720, 1280), Image.Resampling.LANCZOS)
                img.save(out_jpg, "JPEG", quality=92)
                print(f"Downloaded 2D Cartoon image successfully ({mdl}, attempt {attempt + 1})!")
                return True
        except Exception as e:
            print(f"Pollinations ({mdl}) retry {attempt + 1}:", e)
        time.sleep(4)

    try:
        seed = random.randint(1, 9999999)
        url = f"https://image.pollinations.ai/prompt/{clean_prompt}?width=720&height=1280&nologo=true&seed={seed}"
        r = requests.get(url, headers=headers, timeout=50)
        if r.status_code == 200 and len(r.content) > 5000:
            img = Image.open(BytesIO(r.content)).convert("RGB")
            img = img.resize((720, 1280), Image.Resampling.LANCZOS)
            img.save(out_jpg, "JPEG", quality=92)
            print("Downloaded 2D Cartoon image via default endpoint!")
            return True
    except Exception as e:
        print("Default endpoint note:", e)

    return False


def render_vertical_vfx(img_path, duration, out_mp4, scene_idx=0):
    frames = int(duration * 25)
    effects = [
        f"zoompan=z='min(zoom+0.0025,1.35)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s=1080x1920:fps=25",
        f"zoompan=z='1.25':x='if(eq(on,1),0,min(x+2,iw-iw/zoom))':y='ih/2-(ih/zoom/2)':d={frames}:s=1080x1920:fps=25",
        f"zoompan=z='1.25':x='if(eq(on,1),iw-iw/zoom,max(x-2,0))':y='ih/2-(ih/zoom/2)':d={frames}:s=1080x1920:fps=25",
        f"zoompan=z='max(1.35-0.0025*on,1.0)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s=1080x1920:fps=25",
    ]
    motion = effects[scene_idx % len(effects)]
    vfx_filter = f"scale=1440:2560,{motion},eq=contrast=1.08:saturation=1.22,format=yuv420p"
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
            title = f"{meta['yt_title'][:70]} (Trailer) #Shorts"
            desc = (
                f"Watch the full movie-length documentary on our channel: https://youtu.be/{meta['video_id']}\n\n"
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
    print("Building 2D Cartoon English Short:", plan["topic"])

    bgm_file = "work_short/bgm.m4a"
    subprocess.run([
        "ffmpeg", "-y", "-f", "lavfi", "-i", "anoisesrc=d=70:c=pink:r=44100:a=0.04",
        "-af", "lowpass=f=220,volume=0.35", "-c:a", "aac", "-b:a", "96k", bgm_file
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)

    clip_files = list()
    last_good_img = "work_short/last_good.jpg"
    for idx, sc in enumerate(plan["scenes"][:5]):
        aud_f = f"work_short/aud_{idx}.mp3"
        img_f = f"work_short/img_{idx}.jpg"
        vid_f = f"work_short/vid_{idx}.mp4"
        clp_f = f"work_short/clp_{idx}.mp4"

        asyncio.run(make_audio(sc["narration"], aud_f))
        dur = get_duration(aud_f) + 0.2

        if download_vertical_image(sc["visual_desc"], img_f):
            Image.open(img_f).save(last_good_img, "JPEG")
        elif os.path.exists(last_good_img):
            Image.open(last_good_img).save(img_f, "JPEG")
        else:
            Image.new("RGB", (720, 1280), (20, 25, 45)).save(img_f, "JPEG")

        render_vertical_vfx(img_f, dur, vid_f, scene_idx=idx)
        subprocess.run([
            "ffmpeg", "-y", "-i", vid_f, "-i", aud_f,
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
            "-c:a", "aac", "-b:a", "128k", "-shortest", clp_f
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
        clip_files.append(clp_f)

    with open("work_short/list.txt", "w") as f:
        for cf in clip_files:
            f.write(f"file '{os.path.abspath(cf)}'\n")

    merged = "work_short/merged.mp4"
    subprocess.run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", "work_short/list.txt", "-c", "copy", merged], check=True)

    final_short = "final_short.mp4"
    subprocess.run([
        "ffmpeg", "-y", "-i", merged, "-i", bgm_file,
        "-filter_complex", "[0:a][1:a]amix=inputs=2:duration=first:dropout_transition=2[aout]",
        "-map", "0:v", "-map", "[aout]", "-c:v", "copy", "-c:a", "aac", "-b:a", "128k",
        "-t", "58", final_short
    ], check=True)

    hook_comment = plan.get("hook_comment", "What do you think really happened here? Drop your thoughts below!")
    upload_short_video(final_short, plan["yt_title"], plan["yt_description"], hook_comment)

    past_shorts.append(plan["topic"])
    with open(SHORTS_HISTORY, "w", encoding="utf-8") as f:
        json.dump(past_shorts, f, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
