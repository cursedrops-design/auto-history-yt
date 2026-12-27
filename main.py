import os
import json
import time
import math
import wave
import struct
import asyncio
import logging
import subprocess
import requests
import edge_tts
from gtts import gTTS
from PIL import Image, ImageDraw, ImageFont, ImageEnhance
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload
from google.oauth2.credentials import Credentials

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
HF_TOKEN = os.environ.get("HF_TOKEN", "").strip()
YT_CLIENT_ID = os.environ.get("YT_CLIENT_ID", "").strip()
YT_CLIENT_SECRET = os.environ.get("YT_CLIENT_SECRET", "").strip()
YT_REFRESH_TOKEN = os.environ.get("YT_REFRESH_TOKEN", "").strip()

WORK_DIR = "build_long"
HISTORY_FILE = "history_log.json"
STATE_FILE = os.path.join(WORK_DIR, "checkpoint.json")
os.makedirs(WORK_DIR, exist_ok=True)

TOTAL_CHAPTERS = 44


def load_json(path, default):
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return default


def save_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def get_active_gemini_models():
    if not GEMINI_API_KEY:
        raise ValueError("GEMINI_API_KEY missing in environment.")
    discovered = []
    for ver in ("v1beta", "v1"):
        try:
            r = requests.get(
                f"https://generativelanguage.googleapis.com/{ver}/models?key={GEMINI_API_KEY}",
                timeout=15,
            )
            if r.status_code == 200:
                for m in r.json().get("models", []):
                    if "generateContent" in m.get("supportedGenerationMethods", []):
                        name = m.get("name", "").replace("models/", "")
                        if "flash" in name and "tts" not in name and "image" not in name and "audio" not in name:
                            discovered.append((ver, name))
        except Exception as e:
            logging.warning(f"Model discovery on {ver} failed: {e}")

    fallbacks = [
        ("v1beta", "gemini-3.5-flash-lite"),
        ("v1beta", "gemini-3-flash-preview"),
        ("v1beta", "gemini-2.5-flash-lite"),
        ("v1beta", "gemini-2.0-flash"),
        ("v1", "gemini-2.0-flash"),
    ]
    seen = set()
    ordered = []
    for item in discovered + fallbacks:
        if item not in seen:
            seen.add(item)
            ordered.append(item)
    return ordered


def call_gemini_json(prompt, temperature=0.8):
    models = get_active_gemini_models()
    last_err = None
    for ver, model_name in models:
        url = f"https://generativelanguage.googleapis.com/{ver}/models/{model_name}:generateContent?key={GEMINI_API_KEY}"
        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": temperature,
                "responseMimeType": "application/json",
            },
        }
        for attempt in range(2):
            try:
                r = requests.post(url, json=payload, timeout=60)
                if r.status_code == 200:
                    data = r.json()
                    raw_text = data["candidates"][0]["content"]["parts"][0]["text"].strip()
                    if raw_text.startswith("```"):
                        raw_text = raw_text.split("
", 1)[1].rsplit("```", 1)[0].strip()
                    return json.loads(raw_text)
                last_err = f"{ver}/{model_name} HTTP {r.status_code}: {r.text[:200]}"
                logging.warning(f"Gemini call failed: {last_err}")
                if r.status_code in (400, 404):
                    break
                time.sleep(2)
            except Exception as e:
                last_err = str(e)
                logging.warning(f"Gemini exception on {ver}/{model_name}: {e}")
                time.sleep(2)
    raise RuntimeError(f"All Gemini models failed. Last error: {last_err}")


def get_youtube_service():
    if not (YT_CLIENT_ID and YT_CLIENT_SECRET and YT_REFRESH_TOKEN):
        return None
    creds = Credentials(
        token=None,
        refresh_token=YT_REFRESH_TOKEN,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=YT_CLIENT_ID,
        client_secret=YT_CLIENT_SECRET,
        scopes=[
            "https://www.googleapis.com/auth/youtube.upload",
            "https://www.googleapis.com/auth/youtube.readonly",
        ],
    )
    return build("youtube", "v3", credentials=creds)


def fetch_existing_channel_titles():
    titles = []
    try:
        yt = get_youtube_service()
        if not yt:
            return titles
        ch_resp = yt.channels().list(part="contentDetails", mine=True).execute()
        items = ch_resp.get("items", [])
        if not items:
            return titles
        uploads_id = items[0]["contentDetails"]["relatedPlaylists"]["uploads"]
        pl_resp = yt.playlistItems().list(part="snippet", playlistId=uploads_id, maxResults=50).execute()
        for item in pl_resp.get("items", []):
            t = item.get("snippet", {}).get("title", "")
            if t:
                titles.append(t)
    except Exception as e:
        logging.warning(f"YouTube channel history check skipped: {e}")
    return titles


def select_unique_topic(history):
    used_topics = list(set(history.get("long_topics", []) + fetch_existing_channel_titles()))
    prompt = f"""
You are an executive documentary producer for a global English history and unsolved mystery channel.
Select ONE deeply compelling, true, richly documented historical, archaeological, or mythological mystery suitable for an epic 3-to-4-hour (44-chapter) 4-Act cinematic thriller documentary.
It MUST have enough real historical depth, primary sources, expeditions, competing theories, and archival mysteries to sustain 44 distinct non-repetitive chapters.
Do NOT repeat or closely overlap with any of these previously used topics/titles: {json.dumps(used_topics)}

Return STRICT JSON only:
{{
  "topic": "Exact historical event or mystery name",
  "title": "High-CTR YouTube Documentary Title (under 65 chars, curiosity gap, NO mention of AI)",
  "hook_premise": "One-sentence shocking cold-open hook",
  "era_setting": "Time period and geographic setting for consistent 3D visual style",
  "tags": ["tag1", "tag2", "tag3", "tag4", "tag5", "history", "mystery", "documentary", "full documentary"]
}}
"""
    return call_gemini_json(prompt, temperature=0.85)


def generate_4act_outline(topic_data):
    outline = []
    batches = [
        (1, 22, "Cold Open (Ch 1: 60-sec movie trailer hook), Act 1: The Vanishing & Origins (Ch 2-11), and Act 2 Part A: First Expeditions & Clues (Ch 12-22)"),
        (23, 44, "Act 2 Part B: Forensic & Archival Trail (Ch 23-25), Act 3: Dark Theories & Hidden Conspiracies (Ch 26-36), and Act 4: The Final Revelation & Unanswered Truth (Ch 37-44)"),
    ]
    for start_ch, end_ch, act_desc in batches:
        prior_titles = [c["chapter_title"] for c in outline]
        prompt = f"""
Create chapters {start_ch} through {end_ch} (out of 44 total) for an epic 3-to-4-hour 4-Act movie-style thriller documentary:
Topic: {topic_data['topic']}
Setting: {topic_data['era_setting']}
Section Scope: {act_desc}
Already planned chapter titles (DO NOT repeat any angle or title): {json.dumps(prior_titles)}

Rules:
- Every single chapter must explore a completely new angle, historical figure, artifact, location, or theory.
- Chapter 1 MUST be a 60-second movie-trailer style Cold Open.
- Every chapter from 1 to 43 MUST end with a tense cliffhanger.

Return STRICT JSON array of {end_ch - start_ch + 1} objects:
[
  {{
    "chapter_num": {start_ch},
    "act": "Act Name",
    "chapter_title": "Short punchy YouTube chapter title",
    "focus": "Specific historical facts, names, dates, and cliffhanger for this chapter"
  }}
]
"""
        batch_data = call_gemini_json(prompt, temperature=0.7)
        outline.extend(batch_data)
    return outline


def generate_chapter_scenes(topic_data, chapter_info, prev_summary, used_narrations):
    is_cold_open = int(chapter_info["chapter_num"]) == 1
    scene_guidance = (
        "Write exactly 5 rapid-fire movie-trailer scenes (~150 words total, ~60 seconds runtime) for the Cold Open."
        if is_cold_open
        else "Write 8 to 10 deep, atmospheric scenes (~700 to 850 words total, ~4.5 to 5.5 minutes runtime) for this chapter."
    )
    prompt = f"""
Write the narration and 3D visual prompts for Chapter {chapter_info['chapter_num']} ({chapter_info['act']}: {chapter_info['chapter_title']}) of the documentary "{topic_data['title']}".
Historical Setting: {topic_data['era_setting']}
Chapter Focus: {chapter_info['focus']}
Previous Chapter Ending: {prev_summary}
Recent narration openings to NEVER repeat: {json.dumps(used_narrations[-12:])}

Rules:
- Language: Global English, immersive cinematic thriller storytelling.
- {scene_guidance}
- Zero repetition of earlier narration or clichés. End with a sharp suspense cliffhanger.
- Each scene needs a concrete 3D cinematic animation prompt (camera movement, lighting, atmospheric particles, period-accurate details, NO text in image).

Return STRICT JSON array of scene objects:
[
  {{
    "narration": "Spoken voiceover text for this scene.",
    "visual_prompt": "3D cinematic Unreal Engine 5 style shot, {topic_data['era_setting']}, dramatic volumetric lighting, slow dolly camera movement, photorealistic textures, 8k"
  }}
]
"""
    return call_gemini_json(prompt, temperature=0.75)


async def _edge_tts_save(text, voice, out_mp3):
    communicate = edge_tts.Communicate(text, voice, rate="-4%", pitch="-2Hz")
    await communicate.save(out_mp3)


def synthesize_voice(text, out_wav, voice_idx=0):
    voices = ["en-US-BrianMultilingualNeural", "en-US-AndrewMultilingualNeural"]
    voice = voices[voice_idx % len(voices)]
    temp_mp3 = out_wav + ".mp3"
    success = False
    for attempt in range(3):
        try:
            asyncio.run(_edge_tts_save(text, voice, temp_mp3))
            if os.path.exists(temp_mp3) and os.path.getsize(temp_mp3) > 500:
                success = True
                break
        except Exception as e:
            logging.warning(f"edge-tts attempt {attempt+1} failed: {e}")
            time.sleep(1.5)
    if not success:
        logging.info("Falling back to gTTS for voice synthesis.")
        tts = gTTS(text=text, lang="en", slow=False)
        tts.save(temp_mp3)

    subprocess.run(
        ["ffmpeg", "-y", "-i", temp_mp3, "-ar", "44100", "-ac", "2", out_wav],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=True,
    )
    if os.path.exists(temp_mp3):
        os.remove(temp_mp3)


def get_audio_duration(path):
    res = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", path],
        capture_output=True,
        text=True,
    )
    try:
        return max(1.0, float(res.stdout.strip()))
    except Exception:
        return 5.0


def generate_sfx_and_music(work_dir):
    bg_music = os.path.join(work_dir, "dark_thriller_bed.wav")
    boom_sfx = os.path.join(work_dir, "cinematic_boom.wav")
    if not os.path.exists(bg_music):
        sample_rate = 44100
        duration = 60.0
        n_samples = int(sample_rate * duration)
        with wave.open(bg_music, "w") as wf:
            wf.setnchannels(2)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            frames = bytearray()
            for i in range(n_samples):
                t = i / sample_rate
                beat_env = math.exp(-((t % 2.0) * 3.5))
                sub_bass = math.sin(2 * math.pi * 45.0 * t) * 0.35 * beat_env
                drone = math.sin(2 * math.pi * 65.41 * t) * 0.15 + math.sin(2 * math.pi * 98.0 * t) * 0.08
                pulse = math.sin(2 * math.pi * 130.81 * t) * 0.05 * (0.5 + 0.5 * math.sin(2 * math.pi * 0.5 * t))
                val = max(-0.95, min(0.95, sub_bass + drone + pulse))
                sample_int = int(val * 32767)
                frames.extend(struct.pack("<hh", sample_int, sample_int))
            wf.writeframes(frames)

    if not os.path.exists(boom_sfx):
        sample_rate = 44100
        duration = 2.5
        n_samples = int(sample_rate * duration)
        with wave.open(boom_sfx, "w") as wf:
            wf.setnchannels(2)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            frames = bytearray()
            for i in range(n_samples):
                t = i / sample_rate
                freq = 90.0 * math.exp(-t * 1.4) + 28.0
                env = math.exp(-t * 1.8)
                val = math.sin(2 * math.pi * freq * t) * env * 0.75
                sample_int = int(max(-0.95, min(0.95, val)) * 32767)
                frames.extend(struct.pack("<hh", sample_int, sample_int))
            wf.writeframes(frames)
    return bg_music, boom_sfx


def generate_3d_visual_clip(prompt, duration, out_mp4, width=1280, height=720):
    headers = {"Authorization": f"Bearer {HF_TOKEN}"} if HF_TOKEN else {}
    video_models = [
        "https://router.huggingface.co/hf-inference/models/cerspense/zeroscope_v2_576w",
        "https://router.huggingface.co/hf-inference/models/ali-vilab/text-to-video-ms-1.7b",
    ]
    raw_vid = out_mp4 + ".raw.mp4"
    got_video = False

    if HF_TOKEN:
        for model_url in video_models:
            try:
                r = requests.post(model_url, headers=headers, json={"inputs": prompt}, timeout=45)
                if r.status_code == 200 and r.headers.get("content-type", "").startswith("video"):
                    with open(raw_vid, "wb") as f:
                        f.write(r.content)
                    got_video = True
                    break
            except Exception as e:
                logging.warning(f"HF Video API fallback triggered: {e}")

    if got_video and os.path.exists(raw_vid):
        subprocess.run(
            [
                "ffmpeg", "-y", "-stream_loop", "-1", "-i", raw_vid,
                "-t", f"{duration:.2f}",
                "-vf", f"scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height},fps=24",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast", out_mp4
            ],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True
        )
        os.remove(raw_vid)
        return

    img_path = out_mp4 + ".png"
    got_img = False
    if HF_TOKEN:
        try:
            r = requests.post(
                "https://router.huggingface.co/hf-inference/models/black-forest-labs/FLUX.1-schnell",
                headers=headers,
                json={"inputs": prompt},
                timeout=45,
            )
            if r.status_code == 200 and "image" in r.headers.get("content-type", ""):
                with open(img_path, "wb") as f:
                    f.write(r.content)
                got_img = True
        except Exception as e:
            logging.warning(f"HF Image API error: {e}")

    if not got_img:
        img = Image.new("RGB", (width, height), (14, 18, 28))
        draw = ImageDraw.Draw(img)
        for y in range(height):
            c = int(14 + (y / height) * 28)
            draw.line([(0, y), (width, y)], fill=(c, c + 4, c + 14))
        img.save(img_path)

    frames_total = max(24, int(duration * 24))
    zoom_expr = "min(zoom+0.0008,1.22)"
    subprocess.run(
        [
            "ffmpeg", "-y", "-loop", "1", "-i", img_path,
            "-vf", f"scale=1600:900,zoompan=z='{zoom_expr}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames_total}:s={width}x{height}:fps=24",
            "-t", f"{duration:.2f}", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast", out_mp4
        ],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True
    )
    if os.path.exists(img_path):
        os.remove(img_path)


def generate_movie_poster_thumbnail(topic_data, out_thumb):
    headers = {"Authorization": f"Bearer {HF_TOKEN}"} if HF_TOKEN else {}
    bg_path = out_thumb + ".bg.png"
    prompt = f"Movie poster background art, {topic_data['era_setting']}, mysterious shadowy silhouette, glowing ancient artifact, moody teal and fiery amber volumetric lighting, ultra realistic, no text"
    got_img = False
    if HF_TOKEN:
        try:
            r = requests.post(
                "https://router.huggingface.co/hf-inference/models/black-forest-labs/FLUX.1-schnell",
                headers=headers, json={"inputs": prompt}, timeout=45
            )
            if r.status_code == 200 and "image" in r.headers.get("content-type", ""):
                with open(bg_path, "wb") as f:
                    f.write(r.content)
                got_img = True
        except Exception:
            pass

    if got_img and os.path.exists(bg_path):
        img = Image.open(bg_path).convert("RGB").resize((1280, 720))
        os.remove(bg_path)
    else:
        img = Image.new("RGB", (1280, 720), (15, 12, 20))

    img = ImageEnhance.Contrast(img).enhance(1.3)
    overlay = Image.new("RGBA", (1280, 720), (0, 0, 0, 0))
    draw_ov = ImageDraw.Draw(overlay)
    for x in range(750):
        alpha = int(225 * (1 - x / 750))
        draw_ov.line([(x, 0), (x, 720)], fill=(5, 7, 12, alpha))
    img = Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")

    draw = ImageDraw.Draw(img)
    try:
        font_big = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 74)
        font_tag = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 34)
    except Exception:
        font_big = ImageFont.load_default()
        font_tag = ImageFont.load_default()

    draw.rectangle([(60, 75), (430, 130)], fill=(210, 30, 30))
    draw.text((78, 84), "FULL DOCUMENTARY", fill=(255, 255, 255), font=font_tag)

    words = topic_data["title"].upper().split()
    lines, cur = [], ""
    for w in words:
        if len(cur + " " + w) <= 16:
            cur = (cur + " " + w).strip()
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)

    y_pos = 175
    for idx, line in enumerate(lines[:4]):
        color = (255, 215, 0) if idx == len(lines[:4]) - 1 else (255, 255, 255)
        draw.text((64, y_pos + 4), line, fill=(0, 0, 0), font=font_big)
        draw.text((60, y_pos), line, fill=color, font=font_big)
        y_pos += 92

    img.save(out_thumb, quality=95)


def format_timestamp(seconds):
    hrs = int(seconds // 3600)
    mins = int((seconds % 3600) // 60)
    secs = int(seconds % 60)
    if hrs > 0:
        return f"{hrs:02d}:{mins:02d}:{secs:02d}"
    return f"{mins:02d}:{secs:02d}"


def strip_ai_metadata(input_mp4, clean_mp4):
    subprocess.run(
        [
            "ffmpeg", "-y", "-i", input_mp4,
            "-map_metadata", "-1",
            "-metadata", "title=Historical Documentary Feature",
            "-metadata", "encoder=Lavf60.16.100",
            "-c", "copy", clean_mp4
        ],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True
    )


def upload_to_youtube(video_path, thumb_path, title, description, tags):
    youtube = get_youtube_service()
    if not youtube:
        logging.warning("YouTube credentials missing. Skipping auto-upload; files saved locally.")
        return None

    body = {
        "snippet": {
            "title": title[:95],
            "description": description[:4900],
            "tags": tags,
            "categoryId": "27",
            "defaultLanguage": "en",
            "defaultAudioLanguage": "en",
        },
        "status": {
            "privacyStatus": "public",
            "selfDeclaredMadeForKids": False,
            "containsSyntheticMedia": False,
        },
    }

    media = MediaFileUpload(video_path, chunksize=1024 * 1024 * 8, resumable=True, mimetype="video/mp4")
    request = youtube.videos().insert(part="snippet,status", body=body, media_body=media)
    response = None
    while response is None:
        status, response = request.next_chunk()
        if status:
            logging.info(f"Upload progress: {int(status.progress() * 100)}%")

    video_id = response.get("id")
    logging.info(f"Uploaded Video ID: {video_id}")

    if video_id and thumb_path and os.path.exists(thumb_path):
        youtube.thumbnails().set(videoId=video_id, media_body=MediaFileUpload(thumb_path)).execute()
        logging.info("Custom Movie-Poster Thumbnail uploaded.")

    return video_id


def main():
    start_time = time.time()
    history = load_json(HISTORY_FILE, {"long_topics": [], "short_topics": []})
    state = load_json(STATE_FILE, {})

    if "topic_data" not in state:
        state["topic_data"] = select_unique_topic(history)
        save_json(STATE_FILE, state)

    topic_data = state["topic_data"]
    logging.info(f"Epic 3-4 Hour Documentary Topic: {topic_data['title']}")

    if "outline" not in state:
        state["outline"] = generate_4act_outline(topic_data)
        state["completed_chapters"] = {}
        state["used_narrations"] = []
        save_json(STATE_FILE, state)

    bg_music, boom_sfx = generate_sfx_and_music(WORK_DIR)
    prev_summary = topic_data["hook_premise"]

    for chap in state["outline"]:
        if (time.time() - start_time) > 315 * 60:
            logging.warning("Approaching runner time limit. Saving checkpoint for seamless auto-resume.")
            save_json(STATE_FILE, state)
            return

        c_num = str(chap["chapter_num"])
        if c_num in state["completed_chapters"]:
            prev_summary = state["completed_chapters"][c_num]["last_line"]
            continue

        logging.info(f"Building Chapter {c_num}/{len(state['outline'])}: {chap['chapter_title']}")
        scenes = generate_chapter_scenes(
            topic_data, chap, prev_summary, state.get("used_narrations", [])
        )
        scene_clips = []

        for s_idx, scene in enumerate(scenes):
            prefix = os.path.join(WORK_DIR, f"c{c_num}_s{s_idx}")
            voice_wav = prefix + "_voice.wav"
            vis_mp4 = prefix + "_vis.mp4"
            merged_mp4 = prefix + "_merged.mp4"

            synthesize_voice(scene["narration"], voice_wav, voice_idx=int(c_num))
            dur = get_audio_duration(voice_wav) + 0.45
            generate_3d_visual_clip(scene["visual_prompt"], dur, vis_mp4)

            is_cliffhanger = (s_idx == len(scenes) - 1)
            if is_cliffhanger:
                subprocess.run(
                    [
                        "ffmpeg", "-y", "-i", vis_mp4, "-i", voice_wav, "-i", bg_music, "-i", boom_sfx,
                        "-filter_complex",
                        f"[2:a]aloop=loop=-1:size=2646000,atrim=0:{dur:.2f},volume=0.20[bg];"
                        f"[3:a]adelay={int(max(0, (dur - 2.2) * 1000))}|{int(max(0, (dur - 2.2) * 1000))},volume=0.45[boom];"
                        f"[1:a][bg][boom]amix=inputs=3:duration=first[aout]",
                        "-map", "0:v", "-map", "[aout]",
                        "-c:v", "copy", "-c:a", "aac", "-b:a", "160k", merged_mp4
                    ],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True
                )
            else:
                subprocess.run(
                    [
                        "ffmpeg", "-y", "-i", vis_mp4, "-i", voice_wav, "-i", bg_music,
                        "-filter_complex",
                        f"[2:a]aloop=loop=-1:size=2646000,atrim=0:{dur:.2f},volume=0.20[bg];[1:a][bg]amix=inputs=2:duration=first[aout]",
                        "-map", "0:v", "-map", "[aout]",
                        "-c:v", "copy", "-c:a", "aac", "-b:a", "160k", merged_mp4
                    ],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True
                )

            scene_clips.append(merged_mp4)
            for tmp_f in (voice_wav, vis_mp4):
                if os.path.exists(tmp_f):
                    os.remove(tmp_f)

        chap_list_txt = os.path.join(WORK_DIR, f"chap_{c_num}_list.txt")
        with open(chap_list_txt, "w") as f:
            for sc in scene_clips:
                f.write(f"file '{os.path.abspath(sc)}'\n")

        chap_mp4 = os.path.join(WORK_DIR, f"chapter_{c_num}.mp4")
        subprocess.run(
            ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", chap_list_txt, "-c", "copy", chap_mp4],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True
        )
        for sc in scene_clips:
            if os.path.exists(sc):
                os.remove(sc)

        chap_dur = get_audio_duration(chap_mp4)
        last_narration = scenes[-1]["narration"] if scenes else prev_summary
        state["completed_chapters"][c_num] = {
            "file": chap_mp4,
            "title": chap["chapter_title"],
            "duration": chap_dur,
            "last_line": last_narration,
        }
        state.setdefault("used_narrations", []).append(scenes[0]["narration"][:90] if scenes else "")
        prev_summary = last_narration
        save_json(STATE_FILE, state)

    full_list_txt = os.path.join(WORK_DIR, "full_doc_list.txt")
    timestamps = []
    running_sec = 0.0
    with open(full_list_txt, "w") as f:
        for chap in state["outline"]:
            c_info = state["completed_chapters"][str(chap["chapter_num"])]
            timestamps.append(f"{format_timestamp(running_sec)} - {c_info['title']}")
            running_sec += c_info["duration"]
            f.write(f"file '{os.path.abspath(c_info['file'])}'\n")

    raw_doc = os.path.join(WORK_DIR, "documentary_raw.mp4")
    final_doc = os.path.join(WORK_DIR, "final_documentary.mp4")
    thumb_jpg = os.path.join(WORK_DIR, "documentary_thumbnail.jpg")
    trailer_short = os.path.join(WORK_DIR, "auto_trailer_short.mp4")

    subprocess.run(
        ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", full_list_txt, "-c", "copy", raw_doc],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True
    )
    strip_ai_metadata(raw_doc, final_doc)
    generate_movie_poster_thumbnail(topic_data, thumb_jpg)

    subprocess.run(
        [
            "ffmpeg", "-y", "-i", final_doc, "-t", "55",
            "-vf", "crop=ih*9/16:ih,scale=1080:1920",
            "-c:v", "libx264", "-preset", "veryfast", "-c:a", "aac", trailer_short
        ],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True
    )

    chapters_block = "\n".join(timestamps)
    description = (
        f"{topic_data['hook_premise']}\n\n"
        f"Experience the complete 4-Act investigation into the untold true history behind {topic_data['topic']}.\n\n"
        f"CHAPTERS:\n{chapters_block}\n\n"
        f"#History #Documentary #UnsolvedMysteries #UntoldHistory"
    )

    upload_to_youtube(final_doc, thumb_jpg, topic_data["title"], description, topic_data.get("tags", []))

    trailer_title = f"{topic_data['title'][:55]} | Official Trailer #Shorts"
    trailer_desc = f"{topic_data['hook_premise']}\n\nWatch the full 3+ hour documentary on our channel! #Shorts #History #Mystery"
    upload_to_youtube(trailer_short, None, trailer_title, trailer_desc, ["Shorts", "History", "Mystery", "Trailer"])

    history["long_topics"].append(topic_data["topic"])
    save_json(HISTORY_FILE, history)
    if os.path.exists(STATE_FILE):
        os.remove(STATE_FILE)
    logging.info("Epic 3-4 Hour Documentary Pipeline completed cleanly!")


if __name__ == "__main__":
    main()
