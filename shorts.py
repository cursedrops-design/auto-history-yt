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
            return "Focus on deep, mind-blowing real historical and mythological secrets."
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
        return "Focus on deep, mind-blowing real historical and mythological secrets."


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
            "description": description + "\n\n#Shorts #History #Mystery #Mythology #UntoldStory",
            "tags": ["shorts", "history facts", "historical mystery", "mythology secrets", "documentary"],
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
        "You are an elite viral storyteller creating 3D cinematic YouTube Shorts that keep viewers glued until the final frame.\n"
        f"Channel Analytics Feedback: {perf_insights}\n"
        f"Already covered Shorts (DO NOT REPEAT): {past_shorts[-50:]}\n\n"
        "Create ONE high-retention 45-second English YouTube Short split into 11 FAST-PACED scenes (~120 words total, ~10-12 words per scene).\n"
        "CRITICAL STORYTELLING RULES (LIKE TOP VIRAL REELS):\n"
        "1. REAL DEEP MYSTERY: Pick a genuinely fascinating, lesser-known historical event, ancient ritual, or mythological secret with REAL names, dates, or specific facts—NO generic fluff!\n"
        "2. SHOCKING CURIOSITY HOOK (Scene 1): Start with a bold, mysterious first-person or second-person claim that creates an immediate 'Why?' in the viewer's brain (e.g., 'I steal the food meant for your ancestors... and a cursed king forced me to do it.').\n"
        "3. DRAMATIC PACING & PAUSES: Use ellipses (...) for dramatic suspense pauses in the narration so the voice sounds emotional and gripping, never robotic.\n"
        "4. EMOTION TAGS: Assign each scene an 'emotion': 'suspense' (slow, deep whisper), 'action' (fast, intense), or 'reveal' (epic, resonant).\n"
        "5. Write out all abbreviations in full words (write miles instead of mi, B.C. instead of BC). Capitalize the first letter of every sentence properly. Do NOT use double quotes inside text.\n"
        "Return ONLY valid JSON:\n"
        "{\n"
        '  "topic": "Specific real mystery or myth name",\n'
        '  "yt_title": "High-Curiosity English Title #Shorts",\n'
        '  "yt_description": "Intriguing 2-line description about this real mystery",\n'
        '  "hook_comment": "A thought-provoking question for viewers to debate in comments",\n'
        '  "scenes": [\n'
        '    {"speaker": "narrator", "emotion": "suspense", "text": "Properly capitalized dramatic line with pauses...", "visual_desc": "IMAX 3D animated movie still, specific historical/mythological character and setting, dramatic rim lighting, volumetric fog, colossal scale, vertical 9:16"}\n'
        "  ]\n"
        "}\n"
        "Generate exactly 11 scenes. Speaker must be 'narrator', 'hero', or 'villain'."
    )
    return generate_gemini_json(prompt)


async def make_dramatic_audio(text, speaker, emotion, out_mp3):
    base_voices = {
        "narrator": "en-US-ChristopherNeural",
        "hero": "en-US-GuyNeural",
        "villain": "en-US-EricNeural",
    }
    emotion_tuning = {
        "suspense": ("-3%", "-6Hz"),
        "action": ("+12%", "+3Hz"),
        "reveal": ("+2%", "-3Hz"),
    }
    voice = base_voices.get(speaker, "en-US-ChristopherNeural")
    rate, pitch = emotion_tuning.get(emotion, ("+4%", "-2Hz"))
    if speaker == "villain":
        pitch = "-10Hz"
    elif speaker == "hero":
        pitch = "+4Hz"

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


def build_viral_popup_subtitles(scenes_with_times, srt_path):
    # Hormozi / Viral Reel style: 1 to 2 bold words popping up rapidly in sync with speech
    with open(srt_path, "w", encoding="utf-8") as f:
        idx = 1
        for start_t, end_t, text in scenes_with_times:
            words = text.replace("...", " ").split()
            chunks = [" ".join(words[i:i + 2]) for i in range(0, len(words), 2)]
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
        f"{prompt}, 3D animated cinema movie frame, Unreal Engine 5 stylized render, "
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


def create_epic_orchestral_audio(bgm_path, whoosh_path, boom_path):
    # Synthesize a deep dark-cinematic harmonic drone chord (D1 + A1 + F2) with slow pulsing tension
    subprocess.run([
        "ffmpeg", "-y", "-f", "lavfi",
        "-i", "aevalsrc=0.18*sin(2*PI*36.71*t)+0.14*sin(2*PI*55.00*t)+0.10*sin(2*PI*87.31*t)*(0.6+0.4*sin(2*PI*0.35*t)):s=44100:d=70",
        "-af", "lowpass=f=320,aecho=0.8:0.88:90:0.5,volume=0.55",
        "-c:a", "aac", "-b:a", "128k", bgm_path
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)

    # Crisp air whoosh transition
    subprocess.run([
        "ffmpeg", "-y", "-f", "lavfi",
        "-i", "anoisesrc=d=0.35:c=pink:r=44100:a=0.4",
        "-af", "bandpass=f=800:width_type=h:w=600,afade=t=in:ss=0:d=0.08,afade=t=out:st=0.14:d=0.21",
        "-c:a", "aac", "-b:a", "96k", whoosh_path
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)

    # Deep sub-bass cinema impact boom for hooks & twists
    subprocess.run([
        "ffmpeg", "-y", "-f", "lavfi",
        "-i", "aevalsrc=0.7*sin(2*PI*(65-40*t)*t)*exp(-4.5*t):s=44100:d=0.8",
        "-af", "lowpass=f=150",
        "-c:a", "aac", "-b:a", "96k", boom_path
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)


def render_vertical_vfx(img_path, duration, out_mp4, scene_idx=0):
    frames = int(duration * 25)
    effects = [
        f"zoompan=z='min(zoom+0.0038,1.40)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s=1080x1920:fps=25",
        f"zoompan=z='1.30':x='if(eq(on,1),0,min(x+3.5,iw-iw/zoom))':y='ih/2-(ih/zoom/2)':d={frames}:s=1080x1920:fps=25",
        f"zoompan=z='1.30':x='if(eq(on,1),iw-iw/zoom,max(x-3.5,0))':y='ih/2-(ih/zoom/2)':d={frames}:s=1080x1920:fps=25",
        f"zoompan=z='max(1.40-0.0038*on,1.0)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s=1080x1920:fps=25",
    ]
    motion = effects[scene_idx % len(effects)]
    # Add subtle flash brightness fade-in on each scene cut for high-energy reel feel
    vfx_filter = f"scale=1440:2560,{motion},eq=contrast=1.14:saturation=1.26,fade=t=in:st=0:d=0.12,format=yuv420p"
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
    print("Building High-Retention 3D Cinematic Short:", plan["topic"])

    bgm_file = "work_short/bgm.m4a"
    whoosh_file = "work_short/whoosh.m4a"
    boom_file = "work_short/boom.m4a"
    create_epic_orchestral_audio(bgm_file, whoosh_file, boom_file)

    clip_files = []
    scenes_timeline = []
    current_time = 0.0
    last_good_img = "work_short/last_good.jpg"
    scenes_list = plan["scenes"][:11]

    for idx, sc in enumerate(scenes_list):
        aud_f = f"work_short/aud_{idx}.mp3"
        aud_sfx_f = f"work_short/aud_sfx_{idx}.m4a"
        img_f = f"work_short/img_{idx}.jpg"
        vid_f = f"work_short/vid_{idx}.mp4"
        clp_f = f"work_short/clp_{idx}.mp4"

        text_line = sc.get("text", sc.get("narration", "")).strip()
        if text_line:
            text_line = text_line[0].upper() + text_line[1:]
        speaker = sc.get("speaker", "narrator")
        emotion = sc.get("emotion", "suspense")

        asyncio.run(make_dramatic_audio(text_line, speaker, emotion, aud_f))
        dur = get_duration(aud_f) + 0.14

        # Use heavy sub-bass boom on Hook (scene 0) and Climax Twist (last scene), whoosh on middle cuts
        sfx_to_use = boom_file if (idx == 0 or idx == len(scenes_list) - 1) else whoosh_file
        subprocess.run([
            "ffmpeg", "-y", "-i", aud_f, "-i", sfx_to_use,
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
    build_viral_popup_subtitles(scenes_timeline, srt_file)

    with open("work_short/list.txt", "w") as f:
        for cf in clip_files:
            f.write(f"file '{os.path.abspath(cf)}'\n")

    merged = "work_short/merged.mp4"
    subprocess.run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", "work_short/list.txt", "-c", "copy", merged], check=True)

    final_short = "final_short.mp4"
    sub_style = "FontName=DejaVu Sans,FontSize=22,Bold=1,PrimaryColour=&H0000FFFF,OutlineColour=&H00000000,BorderStyle=1,Outline=4,Shadow=2,Alignment=2,MarginV=420"
    subprocess.run([
        "ffmpeg", "-y", "-i", merged, "-i", bgm_file,
        "-filter_complex",
        f"[0:v]subtitles={srt_file}:force_style='{sub_style}'[vout];"
        "[1:a][0:a]sidechaincompress=threshold=0.02:ratio=7:attack=40:release=250[ducked];"
        "[0:a][ducked]amix=inputs=2:duration=first[aout]",
        "-map", "[vout]", "-map", "[aout]",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
        "-c:a", "aac", "-b:a", "128k", "-t", "58", final_short
    ], check=True)

    hook_comment = plan.get("hook_comment", "Did you know this hidden truth? Drop your thoughts below!")
    upload_short_video(final_short, plan["yt_title"], plan["yt_description"], hook_comment)

    past_shorts.append(plan["topic"])
    with open(SHORTS_HISTORY, "w", encoding="utf-8") as f:
        json.dump(past_shorts, f, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
