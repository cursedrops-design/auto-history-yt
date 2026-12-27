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

WORK_DIR = "build_shorts"
HISTORY_FILE = "history_log.json"
STATE_FILE = os.path.join(WORK_DIR, "shorts_checkpoint.json")
os.makedirs(WORK_DIR, exist_ok=True)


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


def call_gemini_json(prompt, temperature=0.85):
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


def generate_viral_reel_script(history):
    used = list(set(history.get("short_topics", []) + fetch_existing_channel_titles()))
    prompt = f"""
You are a viral short-form storytelling director creating a 45-to-55 second vertical YouTube Short / Instagram Reel in Global English.
Style reference: High-retention, fast-paced, first-person immersive POV historical/mythological mystery reel.
Do NOT repeat or closely overlap with any of these previously covered topics/titles: {json.dumps(used)}

Requirements:
1. First 3 seconds MUST be an explosive First-Person / Curiosity-Gap Hook (e.g., "I opened a sealed 1,000-year-old vault and found something that shouldn't exist...").
2. Consistent single POV throughout the entire story.
3. Fast-paced beats: 10 to 12 ultra-punchy micro-scenes (10-14 words per scene, ~130 words total).
4. Ends with a mind-bending twist or loop back to the opening line.

Return STRICT JSON:
{{
  "topic": "Short unique topic identifier",
  "title": "Viral Short Title #Shorts (under 60 chars, no mention of AI)",
  "thumb_hook": "3-WORD SHOCK HOOK",
  "description": "Engaging 2-line caption + #Shorts #History #Mystery",
  "tags": ["Shorts", "History", "Mystery", "DidYouKnow", "UntoldStory"],
  "beats": [
    {{
      "voice_line": "Short punchy spoken line (10-14 words).",
      "caption_words": "BOLD POPUP WORDS",
      "visual_prompt": "Vertical 9:16 3D cinematic shot, dramatic dark moody lighting, photorealistic Unreal Engine 5 style, fast camera push-in, no text"
    }}
  ]
}}
"""
    return call_gemini_json(prompt, temperature=0.85)


async def _edge_tts_save(text, voice, out_mp3):
    communicate = edge_tts.Communicate(text, voice, rate="+6%", pitch="-1Hz")
    await communicate.save(out_mp3)


def synthesize_voice(text, out_wav):
    voice = "en-US-AndrewMultilingualNeural"
    temp_mp3 = out_wav + ".mp3"
    ok = False
    for attempt in range(3):
        try:
            asyncio.run(_edge_tts_save(text, voice, temp_mp3))
            if os.path.exists(temp_mp3) and os.path.getsize(temp_mp3) > 400:
                ok = True
                break
        except Exception:
            time.sleep(1)
    if not ok:
        gTTS(text=text, lang="en").save(temp_mp3)

    subprocess.run(
        ["ffmpeg", "-y", "-i", temp_mp3, "-ar", "44100", "-ac", "2", out_wav],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True
    )
    if os.path.exists(temp_mp3):
        os.remove(temp_mp3)


def get_audio_duration(path):
    res = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", path],
        capture_output=True, text=True
    )
    try:
        return max(0.8, float(res.stdout.strip()))
    except Exception:
        return 3.5


def generate_rhythmic_beat_and_whoosh(work_dir):
    beat_wav = os.path.join(work_dir, "reel_sub_beat.wav")
    whoosh_wav = os.path.join(work_dir, "whoosh_sfx.wav")
    sr = 44100
    if not os.path.exists(beat_wav):
        dur = 60.0
        with wave.open(beat_wav, "w") as wf:
            wf.setnchannels(2)
            wf.setsampwidth(2)
            wf.setframerate(sr)
            buf = bytearray()
            for i in range(int(sr * dur)):
                t = i / sr
                kick = math.sin(2 * math.pi * (85 * math.exp(-(t % 0.5) * 14) + 38) * t) * math.exp(-(t % 0.5) * 7) * 0.45
                tension = math.sin(2 * math.pi * 110.0 * t) * 0.10
                val = max(-0.95, min(0.95, kick + tension))
                s = int(val * 32767)
                buf.extend(struct.pack("<hh", s, s))
            wf.writeframes(buf)

    if not os.path.exists(whoosh_wav):
        dur = 0.45
        with wave.open(whoosh_wav, "w") as wf:
            wf.setnchannels(2)
            wf.setsampwidth(2)
            wf.setframerate(sr)
            buf = bytearray()
            for i in range(int(sr * dur)):
                t = i / sr
                env = math.sin(math.pi * (t / dur))
                freq = 180 + 420 * (t / dur)
                val = math.sin(2 * math.pi * freq * t) * env * 0.35
                s = int(max(-0.95, min(0.95, val)) * 32767)
                buf.extend(struct.pack("<hh", s, s))
            wf.writeframes(buf)
    return beat_wav, whoosh_wav


def generate_vertical_3d_clip(prompt, duration, out_mp4, caption_text, is_first_frame=False, hook_banner=""):
    w, h = 1080, 1920
    headers = {"Authorization": f"Bearer {HF_TOKEN}"} if HF_TOKEN else {}
    img_path = out_mp4 + ".png"
    got_img = False

    if HF_TOKEN:
        try:
            r = requests.post(
                "https://router.huggingface.co/hf-inference/models/black-forest-labs/FLUX.1-schnell",
                headers=headers, json={"inputs": prompt}, timeout=45
            )
            if r.status_code == 200 and "image" in r.headers.get("content-type", ""):
                with open(img_path, "wb") as f:
                    f.write(r.content)
                got_img = True
        except Exception as e:
            logging.warning(f"HF visual fallback: {e}")

    if got_img and os.path.exists(img_path):
        img = Image.open(img_path).convert("RGB").resize((w, h))
    else:
        img = Image.new("RGB", (w, h), (16, 14, 26))

    img = ImageEnhance.Contrast(img).enhance(1.25)
    draw = ImageDraw.Draw(img)
    try:
        font_cap = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 84)
        font_hook = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 92)
    except Exception:
        font_cap = ImageFont.load_default()
        font_hook = ImageFont.load_default()

    if is_first_frame and hook_banner:
        draw.rectangle([(60, 260), (1020, 420)], fill=(220, 25, 25))
        draw.text((90, 290), hook_banner.upper()[:22], fill=(255, 255, 255), font=font_hook)

    words = caption_text.upper().split()
    lines, cur = [], ""
    for word in words:
        if len(cur + " " + word) <= 14:
            cur = (cur + " " + word).strip()
        else:
            lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)

    y_start = 1240
    for idx, line in enumerate(lines[:3]):
        bbox = draw.textbbox((0, 0), line, font=font_cap)
        tw = bbox[2] - bbox[0]
        x_pos = max(40, (w - tw) // 2)
        fill_col = (255, 230, 0) if idx % 2 == 1 else (255, 255, 255)
        draw.rectangle([(x_pos - 22, y_start - 10), (x_pos + tw + 22, y_start + 95)], fill=(0, 0, 0))
        draw.text((x_pos, y_start), line, fill=fill_col, font=font_cap)
        y_start += 112

    img.save(img_path, quality=95)

    frames = max(18, int(duration * 30))
    subprocess.run(
        [
            "ffmpeg", "-y", "-loop", "1", "-i", img_path,
            "-vf", f"scale=1296:2304,zoompan=z='min(zoom+0.0025,1.22)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s={w}x{h}:fps=30",
            "-t", f"{duration:.2f}", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "veryfast", out_mp4
        ],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True
    )
    if os.path.exists(img_path):
        os.remove(img_path)


def strip_ai_metadata(in_mp4, out_mp4):
    subprocess.run(
        [
            "ffmpeg", "-y", "-i", in_mp4,
            "-map_metadata", "-1",
            "-metadata", "title=Historical Mystery Short",
            "-c", "copy", out_mp4
        ],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True
    )


def upload_short(video_path, title, description, tags):
    youtube = get_youtube_service()
    if not youtube:
        logging.warning("YouTube credentials missing. Short saved locally for download.")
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
    media = MediaFileUpload(video_path, chunksize=1024 * 1024 * 4, resumable=True, mimetype="video/mp4")
    req = youtube.videos().insert(part="snippet,status", body=body, media_body=media)
    resp = None
    while resp is None:
        _, resp = req.next_chunk()
    logging.info(f"Uploaded Short Video ID: {resp.get('id')}")
    return resp.get("id")


def main():
    history = load_json(HISTORY_FILE, {"long_topics": [], "short_topics": []})
    state = load_json(STATE_FILE, {})

    if "script" not in state:
        state["script"] = generate_viral_reel_script(history)
        state["done_beats"] = []
        save_json(STATE_FILE, state)

    script = state["script"]
    beat_wav, whoosh_wav = generate_rhythmic_beat_and_whoosh(WORK_DIR)
    beat_files = []

    for idx, beat in enumerate(script["beats"]):
        b_mp4 = os.path.join(WORK_DIR, f"beat_{idx}.mp4")
        if idx in state["done_beats"] and os.path.exists(b_mp4):
            beat_files.append(b_mp4)
            continue

        v_wav = os.path.join(WORK_DIR, f"beat_{idx}_v.wav")
        raw_v = os.path.join(WORK_DIR, f"beat_{idx}_raw.mp4")

        synthesize_voice(beat["voice_line"], v_wav)
        dur = get_audio_duration(v_wav) + 0.12
        generate_vertical_3d_clip(
            beat["visual_prompt"],
            dur,
            raw_v,
            beat["caption_words"],
            is_first_frame=(idx == 0),
            hook_banner=script.get("thumb_hook", ""),
        )

        subprocess.run(
            [
                "ffmpeg", "-y", "-i", raw_v, "-i", v_wav, "-i", beat_wav, "-i", whoosh_wav,
                "-filter_complex",
                f"[2:a]aloop=loop=-1:size=2646000,atrim=0:{dur:.2f},volume=0.22[bg];"
                f"[3:a]volume=0.30[sfx];"
                f"[1:a][bg][sfx]amix=inputs=3:duration=first[aout]",
                "-map", "0:v", "-map", "[aout]",
                "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", b_mp4
            ],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True
        )
        beat_files.append(b_mp4)
        state["done_beats"].append(idx)
        save_json(STATE_FILE, state)

    concat_txt = os.path.join(WORK_DIR, "shorts_concat.txt")
    with open(concat_txt, "w") as f:
        for bf in beat_files:
            f.write(f"file '{os.path.abspath(bf)}'\n")

    raw_short = os.path.join(WORK_DIR, "short_raw.mp4")
    final_short = os.path.join(WORK_DIR, "final_short.mp4")
    subprocess.run(
        ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", concat_txt, "-c", "copy", raw_short],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True
    )
    strip_ai_metadata(raw_short, final_short)

    upload_short(final_short, script["title"], script["description"], script.get("tags", []))

    history["short_topics"].append(script["topic"])
    save_json(HISTORY_FILE, history)
    if os.path.exists(STATE_FILE):
        os.remove(STATE_FILE)
    logging.info("Viral Short Pipeline completed cleanly!")


if __name__ == "__main__":
    main()
