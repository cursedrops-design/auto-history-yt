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
from gtts import gTTS
from PIL import Image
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
    "Lightricks/LTX-Video",
    "tencent/HunyuanVideo"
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
        pl_res = youtube.playlistItems().list(part="snippet", playlistId=uploads_id, maxResults=30).execute()
        items = pl_res.get("items", [])
        vid_ids = [item["snippet"]["resourceId"]["videoId"] for item in items]
        recent_titles = [item["snippet"]["title"] for item in items]
        if not vid_ids:
            return "Focus on obscure, mind-blowing real historical and mythological mysteries.", recent_titles
        stats_res = youtube.videos().list(part="snippet,statistics", id=",".join(vid_ids)).execute()
        perf_list = []
        for v in stats_res.get("items", []):
            title = v["snippet"]["title"]
            views = int(v.get("statistics", {}).get("viewCount", 0))
            likes = int(v.get("statistics", {}).get("likeCount", 0))
            perf_list.append((views, likes, title))
        perf_list.sort(reverse=True)
        return f"Top performing titles (views, likes, title): {perf_list[:5]}", recent_titles
    except Exception as e:
        print("Analytics read note:", e)
        return "Focus on obscure, mind-blowing real historical and mythological mysteries.", []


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
            "tags": ["shorts", "history facts", "historical mystery", "mythology secrets", "storytelling"],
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


def plan_short(perf_insights, recent_yt_titles):
    prompt = (
        "You are an elite viral storyteller whose Shorts achieve 100 percent watch retention, styled like the viral first-person mythological/historical mystery reels.\n"
        f"Channel Analytics Feedback: {perf_insights}\n"
        f"RECENT YOUTUBE CHANNEL TITLES (STRICTLY BANNED - NEVER REPEAT ANY SIMILAR SUBJECT OR EVENT): {recent_yt_titles}\n"
        f"Already covered Shorts (DO NOT REPEAT): {past_shorts[-80:]}\n\n"
        "Create ONE gripping 42-second English YouTube Short split into 10 FAST-PACED scenes (~100 words total, 8 to 11 words per scene).\n"
        "STRICT QUALITY RULES (INSPIRED BY VIRAL FIRST-PERSON MYTH/HISTORY REELS):\n"
        "1. BANNED CLICHE & REPEATED TOPICS: NEVER pick Dancing Plague of 1518, Voynich Manuscript, Bell Witch, King Midas, Titanic, Cleopatra, Medusa, or ANY topic similar to RECENT YOUTUBE CHANNEL TITLES above! Pick a brand-new, obscure historical mystery, forbidden ancient ritual, or lesser-known dark myth.\n"
        "2. FIRST-PERSON DIRECT CHALLENGE HOOK (Scene 1): Start immediately with a shocking, personal first-person claim or direct challenge to the viewer (e.g. 'I am the reason your ancestors feared the dark... and here is why')—NEVER start with 'In the year...' or 'What happens when...'.\n"
        "3. 100 PERCENT CONSISTENT POV: Keep the ENTIRE script in that exact same first-person or tightly locked narrator voice from Scene 1 to Scene 10. Never confuse 'I' and 'he' for the same person.\n"
        "4. DYNAMIC ACTION & VISUAL ANCHOR: Define a consistent 'visual_anchor' and describe explicit character movement (eyes glowing, turning around slowly, ancient scroll burning, storm lightning striking) in every scene's 'visual_desc'.\n"
        "5. NATURAL HUMAN PACING: Use commas and ellipses (...) naturally so the voice pauses dramatically before reveals. Write out abbreviations in full words (miles, B.C.). Do NOT use double quotes inside text.\n"
        "Return ONLY valid JSON:\n"
        "{\n"
        '  "topic": "Specific brand-new obscure mystery name",\n'
        '  "yt_title": "Curiosity-Gap First-Person English Title #Shorts",\n'
        '  "yt_description": "2-line intriguing description of this real mystery",\n'
        '  "hook_comment": "A short intriguing question for comments",\n'
        '  "visual_anchor": "Consistent 3D animated character and environment style description",\n'
        '  "scenes": [\n'
        '    {"emotion": "suspense", "text": "Eight to eleven punchy words with natural pause...", "visual_desc": "Specific dynamic action, camera tracking shot, matching visual_anchor, vertical 9:16"}\n'
        "  ]\n"
        "}\n"
        "Generate exactly 10 scenes. Emotion must be 'suspense', 'action', or 'reveal'."
    )
    return generate_gemini_json(prompt)


async def make_human_audio(text, emotion, out_mp3):
    clean_text = text.strip() or "Listen closely to what happened next."
    if emotion == "action":
        voices = ["en-US-AndrewMultilingualNeural", "en-US-GuyNeural", "en-GB-RyanNeural", "en-US-ChristopherNeural"]
        rate, pitch = "+7%", "+2Hz"
    elif emotion == "reveal":
        voices = ["en-US-BrianMultilingualNeural", "en-US-ChristopherNeural", "en-US-SteffanNeural", "en-US-EricNeural"]
        rate, pitch = "+0%", "-3Hz"
    else:
        voices = ["en-US-BrianMultilingualNeural", "en-US-ChristopherNeural", "en-GB-RyanNeural", "en-US-EricNeural"]
        rate, pitch = "-2%", "-2Hz"

    for attempt in range(8):
        v = voices[attempt % len(voices)]
        try:
            comm = edge_tts.Communicate(clean_text, v, rate=rate, pitch=pitch, max_retries=3, retry_delay=2.0)
            await comm.save(out_mp3)
            if os.path.exists(out_mp3) and os.path.getsize(out_mp3) > 500:
                await asyncio.sleep(0.4)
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


def format_srt_time(seconds):
    hrs = int(seconds // 3600)
    mins = int((seconds % 3600) // 60)
    secs = int(seconds % 60)
    millis = int((seconds - int(seconds)) * 1000)
    return f"{hrs:02d}:{mins:02d}:{secs:02d},{millis:03d}"


def build_viral_popup_subtitles(scenes_with_times, srt_path):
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


def generate_ai_video_clip(prompt, duration, out_mp4, scene_idx=0):
    if hf_client is not None:
        full_prompt = (
            f"{prompt}, 3D animated cinema movie scene, Unreal Engine 5 stylized render, "
            "dynamic character movement, cinematic camera tracking shot, dramatic rim lighting, volumetric fog, vertical 9:16"
        )
        for mdl in HF_VIDEO_MODELS:
            try:
                print(f"Generating real AI moving video via HuggingFace ({mdl}) for scene {scene_idx + 1}...")
                video_bytes = hf_client.text_to_video(full_prompt, model=mdl)
                raw_ai_vid = f"work_short/raw_ai_{scene_idx}.mp4"
                with open(raw_ai_vid, "wb") as f:
                    f.write(video_bytes)
                subprocess.run([
                    "ffmpeg", "-y", "-stream_loop", "-1", "-i", raw_ai_vid,
                    "-t", str(duration),
                    "-vf", "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,fps=25,eq=contrast=1.14:saturation=1.25,format=yuv420p",
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-an", out_mp4
                ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
                print(f"Real AI video clip ready for scene {scene_idx + 1}!")
                return True
            except Exception as e:
                print(f"HF Video ({mdl}) fallback note:", e)
    else:
        print("WARNING: HF_TOKEN is empty! Add HF_TOKEN secret to enable real AI video animation.")
    return False


def download_cinematic_image(prompt, out_jpg):
    clean_prompt = urllib.parse.quote(
        f"{prompt}, 3D animated cinema movie frame, Unreal Engine 5 stylized art, "
        "expressive character emotion, dramatic rim lighting, atmospheric mist, vertical 9:16, no text, no watermark"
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


def render_vertical_vfx(img_path, duration, out_mp4, scene_idx=0):
    frames = int(duration * 25)
    effects = [
        f"zoompan=z='min(zoom+0.0045,1.42)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s=1080x1920:fps=25",
        f"zoompan=z='1.32':x='if(eq(on,1),0,min(x+4.0,iw-iw/zoom))':y='ih/2-(ih/zoom/2)':d={frames}:s=1080x1920:fps=25",
        f"zoompan=z='1.32':x='if(eq(on,1),iw-iw/zoom,max(x-4.0,0))':y='ih/2-(ih/zoom/2)':d={frames}:s=1080x1920:fps=25",
        f"zoompan=z='max(1.42-0.0045*on,1.0)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s=1080x1920:fps=25",
    ]
    motion = effects[scene_idx % len(effects)]
    vfx_filter = (
        f"scale=1440:2560,{motion},"
        "eq=contrast=1.16:saturation=1.28,"
        "fade=t=in:st=0:d=0.12:color=white,format=yuv420p"
    )
    cmd = [
        "ffmpeg", "-y", "-loop", "1", "-i", img_path,
        "-vf", vfx_filter, "-t", str(duration),
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-an", out_mp4
    ]
    subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)


def get_dramatic_beat_bgm(bgm_path, whoosh_path, boom_path):
    if os.path.exists("bgm.mp3"):
        subprocess.run(["ffmpeg", "-y", "-stream_loop", "-1", "-i", "bgm.mp3", "-t", "70", "-af", "volume=0.45", "-c:a", "aac", "-b:a", "128k", bgm_path],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
    else:
        # Clean, valid FFmpeg aevalsrc expression (no commas inside aevalsrc so lavfi parser never fails!)
        beat_expr = (
            "0.40*sin(2*PI*55*t)*pow(sin(PI*1.85*t),8)"
            "+0.22*sin(2*PI*110*t)*pow(sin(PI*3.70*t),4)"
            "+0.12*sin(2*PI*164.81*t)"
        )
        subprocess.run([
            "ffmpeg", "-y", "-f", "lavfi",
            "-i", f"aevalsrc={beat_expr}:s=44100:d=70",
            "-af", "lowpass=f=480,aecho=0.8:0.85:60:0.35,volume=0.65",
            "-c:a", "aac", "-b:a", "128k", bgm_path
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)

    subprocess.run([
        "ffmpeg", "-y", "-f", "lavfi",
        "-i", "anoisesrc=d=0.35:c=pink:r=44100:a=0.65",
        "-af", "bandpass=f=950:width_type=h:w=800,afade=t=in:ss=0:d=0.04,afade=t=out:st=0.10:d=0.25",
        "-c:a", "aac", "-b:a", "128k", whoosh_path
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)

    subprocess.run([
        "ffmpeg", "-y", "-f", "lavfi",
        "-i", "aevalsrc=0.95*sin(2*PI*(75-50*t)*t)*exp(-3.8*t):s=44100:d=0.9",
        "-af", "lowpass=f=180",
        "-c:a", "aac", "-b:a", "128k", boom_path
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)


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
    perf_insights, recent_yt_titles = analyze_channel_performance()
    plan = plan_short(perf_insights, recent_yt_titles)
    print("Building AI-Animated + Beat-Driven Short:", plan["topic"])

    bgm_file = "work_short/bgm.m4a"
    whoosh_file = "work_short/whoosh.m4a"
    boom_file = "work_short/boom.m4a"
    get_dramatic_beat_bgm(bgm_file, whoosh_file, boom_file)

    clip_files = []
    scenes_timeline = []
    current_time = 0.0
    last_good_img = "work_short/last_good.jpg"
    visual_anchor = plan.get("visual_anchor", "3D animated cinema movie style, dramatic lighting, volumetric fog")
    scenes_list = plan["scenes"][:10]

    for idx, sc in enumerate(scenes_list):
        aud_f = f"work_short/aud_{idx}.mp3"
        aud_sfx_f = f"work_short/aud_sfx_{idx}.m4a"
        img_f = f"work_short/img_{idx}.jpg"
        vid_f = f"work_short/vid_{idx}.mp4"
        clp_f = f"work_short/clp_{idx}.mp4"

        text_line = sc.get("text", sc.get("narration", "")).strip()
        if text_line:
            text_line = text_line[0].upper() + text_line[1:]
        emotion = sc.get("emotion", "action" if idx == 0 else "suspense")

        asyncio.run(make_human_audio(text_line, emotion, aud_f))
        dur = get_duration(aud_f) + 0.14

        sfx_to_use = boom_file if (idx in (0, 4, len(scenes_list) - 1)) else whoosh_file
        subprocess.run([
            "ffmpeg", "-y", "-i", aud_f, "-i", sfx_to_use,
            "-filter_complex", "[0:a]volume=1.15[v];[1:a]volume=0.85[s];[v][s]amix=inputs=2:duration=first[aout]",
            "-map", "[aout]", "-c:a", "aac", "-b:a", "128k", aud_sfx_f
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)

        scene_prompt = f"{visual_anchor}. {sc['visual_desc']}"
        if not generate_ai_video_clip(scene_prompt, dur, vid_f, scene_idx=idx):
            if download_cinematic_image(scene_prompt, img_f):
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
    sub_style = "FontName=DejaVu Sans,FontSize=23,Bold=1,PrimaryColour=&H0000FFFF,OutlineColour=&H00000000,BorderStyle=1,Outline=4,Shadow=2,Alignment=2,MarginV=420"
    subprocess.run([
        "ffmpeg", "-y", "-i", merged, "-i", bgm_file,
        "-filter_complex",
        f"[0:v]subtitles={srt_file}:force_style='{sub_style}'[vout];"
        "[1:a][0:a]sidechaincompress=threshold=0.03:ratio=4:attack=30:release=200[ducked];"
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
