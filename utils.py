import os
import json
import time
import random
import asyncio
import requests
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from google import genai
from google.genai import types
import edge_tts
from gtts import gTTS
from scipy.io.wavfile import write as wav_write
from moviepy.editor import (
    VideoFileClip, ImageClip, AudioFileClip, CompositeAudioClip,
    concatenate_videoclips, CompositeVideoClip, vfx
)
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")
HF_TOKEN = os.environ.get("HF_TOKEN")
client = genai.Client(api_key=GEMINI_API_KEY)

HISTORY_FILE = "used_topics.json"

def load_used_topics():
    if os.path.exists(HISTORY_FILE):
        with open(HISTORY_FILE, "r", encoding="utf-8") as f:
            try:
                return json.load(f)
            except Exception:
                return []
    return []

def save_used_topic(topic_title):
    topics = load_used_topics()
    if topic_title not in topics:
        topics.append(topic_title)
        with open(HISTORY_FILE, "w", encoding="utf-8") as f:
            json.dump(topics, f, indent=2, ensure_ascii=False)

def generate_unique_script(mode="short"):
    used_topics = load_used_topics()
    used_str = ", ".join(used_topics[-50:]) if used_topics else "None"

    if mode == "short":
        prompt = f"""
        You are an elite viral YouTube Shorts & Instagram Reels storyteller (like dark history / untold mythology mystery reels).
        Generate a 100% NEW, untold, shocking true historical or ancient mythological mystery script in English.
        STRICT RULE: Do NOT use or repeat any of these past topics: [{used_str}].

        Style Rules:
        - First 3 seconds MUST be a jaw-dropping First-Person / Curiosity-Gap Hook (e.g., "You are standing inside a 4,000-year-old tomb that shouldn't exist...").
        - Consistent 2nd/1st person immersive POV throughout.
        - Fast-paced, 55-65 seconds total length (~130-150 words).
        - Break into 6 to 8 short, punchy visual scenes.

        Return ONLY valid JSON in this exact format:
        {{
          "topic_id": "unique_slug_name",
          "title": "Viral Catchy Title #shorts",
          "description": "Engaging 2-line description with hashtags #history #mystery #untold",
          "tags": ["history", "mystery", "ancient", "untoldstory", "shorts"],
          "thumbnail_text": "3 WORD SHOCK HOOK",
          "scenes": [
            {{
              "narration": "Exact spoken line for this 6-8 sec scene.",
              "caption": "BOLD 3-5 WORD POPUP CAPTION",
              "visual_prompt": "Hyper-realistic 3D Unreal Engine 5 cinematic shot, dark moody lighting, volumetric fog, 8k, slow camera push in, [describe scene]"
            }}
          ]
        }}
        """
    else:
        prompt = f"""
        You are an award-winning Netflix/YouTube thriller documentary director.
        Generate a deep, immersive, 4-Act movie-style documentary script on an untold historical or ancient mystery.
        STRICT RULE: Do NOT use or repeat any of these past topics: [{used_str}].

        Structure Rules:
        - Cold Open (60 seconds): Movie-trailer style intense hook that throws the viewer straight into the mystery.
        - Act 1: The Discovery & Impossible Evidence
        - Act 2: The Dark Secrets & Hidden Clues
        - Act 3: The Turning Point & Unexplained Phenomenon
        - Act 4: The Final Revelation & Haunting Conclusion
        - End every Act with a gripping suspense cliffhanger.
        - Total length: ~1200 to 1500 words (around 8-10 minutes video).
        - Break into 28 to 35 detailed visual scenes across the Cold Open and 4 Acts.

        Return ONLY valid JSON in this exact format:
        {{
          "topic_id": "unique_doc_slug",
          "title": "Movie-Style Compelling Documentary Title",
          "description": "Detailed thriller documentary summary.",
          "tags": ["documentary", "ancienthistory", "mystery", "unexplained", "historydocumentary"],
          "thumbnail_text": "4 WORD MOVIE HOOK",
          "thumbnail_prompt": "Dramatic IMAX movie poster background, ancient dark temple/artifact glowing in shadows, hyper-detailed 3D render, no text",
          "scenes": [
            {{
              "act": "Cold Open",
              "narration": "Detailed storytelling narration for this scene (35-50 words).",
              "visual_prompt": "Cinematic 3D Unreal Engine 5 animation, dramatic lighting, slow dolly camera movement, [describe scene]"
            }}
          ]
        }}
        """

    models_to_try = ["gemini-3.5-flash-lite", "gemini-2.5-flash-lite", "gemini-2.0-flash"]
    last_error = None
    for model_name in models_to_try:
        try:
            response = client.models.generate_content(
                model=model_name,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    temperature=0.9
                )
            )
            return json.loads(response.text)
        except Exception as e:
            print(f"Model {model_name} failed: {e}")
            last_error = e
    raise last_error

async def _generate_edge_tts(text, output_path, voice="en-US-BrianMultilingualNeural"):
    communicate = edge_tts.Communicate(text, voice, rate="+4%", pitch="-2Hz")
    await communicate.save(output_path)

def generate_voiceover(text, output_path, is_long=False):
    voice = "en-US-AndrewMultilingualNeural" if is_long else "en-US-BrianMultilingualNeural"
    try:
        asyncio.run(_generate_edge_tts(text, output_path, voice=voice))
        if os.path.exists(output_path) and os.path.getsize(output_path) > 500:
            return output_path
    except Exception as e:
        print(f"Edge-TTS fallback triggered: {e}")

    tts = gTTS(text=text, lang="en", slow=False)
    tts.save(output_path)
    return output_path

def generate_3d_visual(prompt, idx, prefix="scene", is_vertical=True):
    headers = {"Authorization": f"Bearer {HF_TOKEN}"}
    vid_path = f"temp_{prefix}_{idx}.mp4"
    img_path = f"temp_{prefix}_{idx}.png"

    video_models = [
        "https://router.huggingface.co/hf-inference/models/Wan-AI/Wan2.1-T2V-14B",
        "https://router.huggingface.co/hf-inference/models/THUDM/CogVideoX-5b"
    ]
    for model_url in video_models:
        try:
            res = requests.post(
                model_url,
                headers=headers,
                json={"inputs": f"3D cinematic animation, smooth motion, {prompt}"},
                timeout=45
            )
            if res.status_code == 200 and len(res.content) > 10000:
                with open(vid_path, "wb") as f:
                    f.write(res.content)
                return vid_path, "video"
        except Exception:
            pass

    img_models = [
        "https://router.huggingface.co/hf-inference/models/black-forest-labs/FLUX.1-schnell",
        "https://router.huggingface.co/hf-inference/models/stabilityai/stable-diffusion-xl-base-1.0"
    ]
    for model_url in img_models:
        try:
            res = requests.post(
                model_url,
                headers=headers,
                json={"inputs": f"Unreal Engine 5 3D render, volumetric lighting, masterpiece, {prompt}"},
                timeout=40
            )
            if res.status_code == 200 and len(res.content) > 5000:
                with open(img_path, "wb") as f:
                    f.write(res.content)
                return img_path, "image"
        except Exception:
            pass

    w, h = (1080, 1920) if is_vertical else (1920, 1080)
    img = Image.new("RGB", (w, h), (15, 18, 28))
    img.save(img_path)
    return img_path, "image"

def create_sound_design(total_duration, beat_times, output_wav="bg_sfx.wav"):
    sr = 44100
    t = np.linspace(0, total_duration, int(sr * total_duration), endpoint=False)
    audio = np.zeros_like(t)

    audio += 0.08 * np.sin(2 * np.pi * 55 * t)

    for pulse_time in np.arange(0, total_duration - 0.5, 1.5):
        start = int(pulse_time * sr)
        length = int(0.35 * sr)
        pt = np.linspace(0, 0.35, length)
        freq = np.linspace(85, 38, length)
        pulse = 0.22 * np.sin(2 * np.pi * freq * pt) * np.exp(-8 * pt)
        audio[start:start+length] += pulse

    for bt in beat_times:
        if bt + 0.6 < total_duration:
            start = int(bt * sr)
            length = int(0.6 * sr)
            st = np.linspace(0, 0.6, length)
            boom = 0.35 * np.sin(2 * np.pi * np.linspace(110, 32, length) * st) * np.exp(-6 * st)
            whoosh = 0.12 * np.random.normal(0, 1, length) * np.sin(np.pi * st / 0.6)
            audio[start:start+length] += (boom + whoosh)

    audio = np.clip(audio, -0.95, 0.95)
    wav_write(output_wav, sr, (audio * 32767).astype(np.int16))
    return output_wav

def create_high_ctr_thumbnail(bg_image_path, hook_text, output_path="thumbnail.jpg", is_vertical=False):
    size = (1080, 1920) if is_vertical else (1280, 720)
    img = Image.open(bg_image_path).convert("RGB").resize(size, Image.Resampling.LANCZOS)

    overlay = Image.new("RGBA", size, (0, 0, 0, 95))
    img = Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")

    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 105 if not is_vertical else 115)
    except Exception:
        font = ImageFont.load_default()

    words = hook_text.upper().split()
    lines = [" ".join(words[i:i+2]) for i in range(0, len(words), 2)]

    y_pos = size[1] // 2 - (len(lines) * 65)
    for idx, line in enumerate(lines):
        bbox = draw.textbbox((0, 0), line, font=font)
        tw = bbox[2] - bbox[0]
        x_pos = (size[0] - tw) // 2
        color = (255, 215, 0) if idx % 2 == 0 else (255, 255, 255)
        for dx in [-5, 0, 5]:
            for dy in [-5, 0, 5]:
                draw.text((x_pos + dx, y_pos + dy), line, font=font, fill=(0, 0, 0))
        draw.text((x_pos, y_pos), line, font=font, fill=color)
        y_pos += 130

    img.save(output_path, quality=95)
    return output_path

def upload_to_youtube(video_path, title, description, tags, thumbnail_path=None, is_short=False):
    client_id = os.environ.get("YT_CLIENT_ID")
    client_secret = os.environ.get("YT_CLIENT_SECRET")
    refresh_token = os.environ.get("YT_REFRESH_TOKEN")

    creds = Credentials(
        token=None,
        refresh_token=refresh_token,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=client_id,
        client_secret=client_secret
    )
    youtube = build("youtube", "v3", credentials=creds)

    body = {
        "snippet": {
            "title": title[:98],
            "description": description,
            "tags": tags,
            "categoryId": "27"
        },
        "status": {
            "privacyStatus": "public",
            "selfDeclaredMadeForKids": False,
            "containsSyntheticMedia": False
        }
    }

    media = MediaFileUpload(video_path, chunksize=-1, resumable=True, mimetype="video/mp4")
    request = youtube.videos().insert(part="snippet,status", body=body, media_body=media)
    response = None
    while response is None:
        status, response = request.next_chunk()

    video_id = response["id"]
    print(f"Uploaded successfully! Video ID: {video_id}")

    if thumbnail_path and os.path.exists(thumbnail_path) and not is_short:
        try:
            youtube.thumbnails().set(
                videoId=video_id,
                media_body=MediaFileUpload(thumbnail_path)
            ).execute()
            print("Custom High-CTR Thumbnail set!")
        except Exception as e:
            print(f"Thumbnail upload warning: {e}")

    return video_id
