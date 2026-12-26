import os
import json
import time
import random
import urllib.parse
import asyncio
import subprocess
import requests
import edge_tts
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

SHORTS_HISTORY = "uploaded_shorts.json"
if os.path.exists(SHORTS_HISTORY):
    with open(SHORTS_HISTORY, "r", encoding="utf-8") as f:
        past_shorts = json.load(f)
else:
    past_shorts = list()

def analyze_shorts_performance():
    try:
        ch_res = youtube.channels().list(part="contentDetails", mine=True).execute()
        uploads_id = ch_res["items"][0]["contentDetails"]["relatedPlaylists"]["uploads"]
        pl_res = youtube.playlistItems().list(part="snippet", playlistId=uploads_id, maxResults=25).execute()
        items = pl_res.get("items", list())
        vid_ids = [it["snippet"]["resourceId"]["videoId"] for it in items if "resourceId" in it["snippet"]]
        
        shorts_stats = list()
        if vid_ids:
            v_res = youtube.videos().list(part="snippet,statistics", id=",".join(vid_ids)).execute()
            for v in v_res.get("items", list()):
                title = v["snippet"]["title"]
                if "#short" in title.lower():
                    views = int(v.get("statistics", {}).get("viewCount", 0))
                    shorts_stats.append({"title": title, "views": views})
        shorts_stats.sort(key=lambda x: x["views"], reverse=True)
        return shorts_stats[:5], shorts_stats[-3:] if len(shorts_stats) > 5 else list()
    except Exception as e:
        print("Shorts analytics note:", e)
        return list(), list()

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
        print("Posted engagement comment on Short!")
    except Exception as e:
        print("Short comment note:", e)

def upload_short_video(video_path, title, description, question_text=""):
    body = {
        "snippet": {
            "title": title[:95],
            "description": description + "\n\n#Shorts #History #Mystery #WorldHistory #Documentary",
            "tags": ["shorts", "history facts", "historical mystery", "world history", "documentary"],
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
    if question_text:
        post_engagement_comment(vid_id, question_text)

def plan_short(top_shorts, low_shorts):
    prompt = f"""
    You are a viral global English YouTube Shorts creator and SEO strategist (history, mysteries, dark secrets, lost civilizations).
    Already covered Shorts (DO NOT REPEAT): {past_shorts[-40:]}
    
    SELF-LEARNING ANALYTICS FROM THIS CHANNEL:
    - Top Performing Shorts (Replicate this curiosity hook & pacing): {top_shorts}
    - Lowest Performing Shorts (Avoid these weak styles): {low_shorts}
    
    Create ONE high-retention 45-second English YouTube Short script split into 5 fast-paced visual scenes (~115 words total).
    Start with an instant 3-second shock hook. End with a mind-blowing twist.
    Do NOT use double quotes inside narration.
    Return ONLY valid JSON:
    {{
        "topic": "Short topic name",
        "yt_title": "Viral Curiosity English Title #Shorts",
        "yt_description": "Engaging 2-line English description",
        "pinned_question": "Short engaging English question to boost comments",
        "scenes": [
            {{
                "narration": "Fast-paced English narration...",
                "visual_desc": "Vertical 9:16 dramatic historical movie still, high contrast, 4k lighting"
            }}
        ]
    }}
    Generate exactly 5 scenes.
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
            print("Retrying Short plan:", e)
            time.sleep(2)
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
    encoded = urllib.parse.quote(prompt + ", vertical 9:16 movie frame, dramatic lighting, ultra detailed, 4k")
    base_img_url = "https://image." + "pollinations.ai" + "/prompt/"
    url = f"{base_img_url}{encoded}?width=720&height=1280&nologo=true&seed={random.randint(1, 99999)}"
    for _ in range(3):
        try:
            r = requests.get(url, timeout=45)
            if r.status_code == 200 and len(r.content) > 4000:
                with open(out_jpg, "wb") as f:
                    f.write(r.content)
                return True
        except Exception:
            time.sleep(2)
    return False

def render_vertical_vfx(img_path, duration, out_mp4):
    frames = int(duration * 25)
    motion = f"zoompan=z='min(zoom+0.002,1.35)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s=1080x1920:fps=25"
    vfx_filter = f"scale=1080:1920,{motion},vignette=PI/4,eq=contrast=1.1:saturation=1.18,format=yuv420p"
    cmd = [
        "ffmpeg", "-y", "-loop", "1", "-i", img_path,
        "-vf", vfx_filter, "-t", str(duration),
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-an", out_mp4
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
            q_text = f"Full movie documentary is live on our channel! Would you survive {meta['topic']}?"
            upload_short_video(trailer_file, title, desc, q_text)
            meta["trailer_used"] = True
            with open(meta_file, "w", encoding="utf-8") as f:
                json.dump(meta, f, ensure_ascii=False, indent=2)
            return

    os.makedirs("work_short", exist_ok=True)
    top_shorts, low_shorts = analyze_shorts_performance()
    plan = plan_short(top_shorts, low_shorts)
    print("Building Standalone English Short:", plan["topic"])

    bgm_file = "work_short/bgm.m4a"
    subprocess.run([
        "ffmpeg", "-y", "-f", "lavfi", "-i", "anoisesrc=d=70:c=pink:r=44100:a=0.04",
        "-af", "lowpass=f=220,volume=0.35", "-c:a", "aac", "-b:a", "96k", bgm_file
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)

    clip_files = list()
    for idx, sc in enumerate(plan["scenes"][:5]):
        aud_f = f"work_short/aud_{idx}.mp3"
        img_f = f"work_short/img_{idx}.jpg"
        vid_f = f"work_short/vid_{idx}.mp4"
        clp_f = f"work_short/clp_{idx}.mp4"

        asyncio.run(make_audio(sc["narration"], aud_f))
        dur = get_duration(aud_f) + 0.2

        if download_vertical_image(sc["visual_desc"], img_f):
            render_vertical_vfx(img_f, dur, vid_f)
            subprocess.run([
                "ffmpeg", "-y", "-i", vid_f, "-i", aud_f,
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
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

    q_text = plan.get("pinned_question", "Did you know this hidden piece of history? Comment below!")
    upload_short_video(final_short, plan["yt_title"], plan["yt_description"], q_text)

    past_shorts.append(plan["topic"])
    with open(SHORTS_HISTORY, "w", encoding="utf-8") as f:
        json.dump(past_shorts, f, ensure_ascii=False, indent=2)

main()
