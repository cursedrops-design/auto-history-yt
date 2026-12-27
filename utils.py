import os
import json
import time
import random
import urllib.parse
import asyncio
import requests
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageEnhance, ImageFilter
from google import genai
from google.genai import types
import edge_tts
from gtts import gTTS
from scipy.io.wavfile import write as wav_write
from scipy.signal import butter, lfilter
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
        You are the viral creator behind "Atrangi Gatha" style animated mythology & history reels, adapted for a GLOBAL ENGLISH audience.
        Generate a 100% NEW, untold, witty, first-person animated storytelling script in crisp, engaging English where the MAIN HISTORICAL/MYTHOLOGICAL CREATURE, ARTIFACT, OR CHARACTER speaks directly to the viewer in 1st person ("I", "me")!
        STRICT RULE: Do NOT use or repeat any of these past topics: [{used_str}].

        Style & Structure Rules (Exact Viral Formula):
        1. **First-Person Mascot/Character POV (0-4s Shocking Hook):** The main character/creature speaks directly to the viewer with a hilarious/shocking claim + unexpected twist (e.g., "I eat your grandfather's sacred feast... and the reason is a 10-headed Demon King! How? Let me tell you...").
        2. **Fast-Paced Micro-Scenes:** Break into 14 to 18 ultra-short, punchy visual beats (2.5 to 4 seconds each, ~55-65 seconds total, ~140-165 words).
        3. **Rhythmic Storytelling + Relatable Modern Twist:** Explain the real ancient myth/history with punchy rhythm, then connect it to a relatable modern friend/life situation so viewers want to share it with a friend!
        4. **Interactive CTA:** End with a clever question asking viewers to tag/share with that one friend and comment.
        5. **Visual Art Direction:** Every visual_prompt MUST specify: "Vibrant 2D/2.5D stylized vector cartoon character illustration, bold dark outlines, expressive big glossy eyes, glowing radial mandala background, rich jewel-tone colors (purple, gold, crimson, teal), flat-shaded Indian/ancient folk-modern animation art style, no text".

        Return ONLY valid JSON in this exact format:
        {{
          "topic_id": "unique_slug_name",
          "title": "Viral Catchy Character POV Title #shorts",
          "description": "Engaging 2-line description with hashtags #mythology #history #animatedstory #shorts",
          "tags": ["mythology", "history", "animatedstory", "ancienthistory", "shorts"],
          "thumbnail_text": "3 WORD HOOK",
          "character_base": "Consistent description of the main cute/expressive mascot character so it looks identical across every scene",
          "scenes": [
            {{
              "narration": "Short punchy spoken line (6-12 words).",
              "caption": "2-4 WORD PUNCHY CAPTION",
              "highlight_word": "ONE_KEY_WORD_IN_YELLOW",
              "visual_prompt": "Vibrant stylized vector cartoon illustration, bold outlines, expressive big eyes, glowing mandala background, [describe exact character pose, expression, and props]"
            }}
          ]
        }}
        """
    else:
        prompt = f"""
        You are an award-winning thriller documentary & stylized animated history director.
        Generate a deep, immersive, 4-Act movie-style documentary script in English on an untold historical or ancient mythological mystery.
        STRICT RULE: Do NOT use or repeat any of these past topics: [{used_str}].

        Structure Rules:
        - Cold Open (60 seconds): Movie-trailer style intense hook that throws the viewer straight into the mystery.
        - Act 1: The Discovery & Impossible Evidence
        - Act 2: The Dark Secrets & Hidden Clues
        - Act 3: The Turning Point & Unexplained Phenomenon
        - Act 4: The Final Revelation & Haunting Conclusion
        - End every Act with a gripping suspense cliffhanger.
        - Total length: ~1300 to 1600 words (around 9-11 minutes video).
        - Break into 35 to 42 detailed visual scenes across the Cold Open and 4 Acts.

        Return ONLY valid JSON in this exact format:
        {{
          "topic_id": "unique_doc_slug",
          "title": "Movie-Style Compelling Documentary Title",
          "description": "Detailed thriller documentary summary.",
          "tags": ["documentary", "ancienthistory", "mystery", "mythology", "historydocumentary"],
          "thumbnail_text": "4 WORD MOVIE HOOK",
          "thumbnail_prompt": "Dramatic IMAX movie poster background, ancient dark temple and glowing artifact, hyper-detailed stylized 3D illustration, no text",
          "scenes": [
            {{
              "act": "Cold Open",
              "narration": "Detailed storytelling narration for this scene (35-50 words).",
              "visual_prompt": "Cinematic stylized 3D & rich illustrated animation, dramatic golden and moody lighting, volumetric rays, [describe specific historical scene]"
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
    communicate = edge_tts.Communicate(text, voice, rate="+8%", pitch="+1Hz")
    await communicate.save(output_path)

def generate_voiceover(text, output_path, is_long=False):
    # Energetic expressive storyteller voice for Shorts; deep narrator for Long Docs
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

def is_valid_image(path):
    try:
        if not os.path.exists(path) or os.path.getsize(path) < 12000:
            return False
        with Image.open(path) as im:
            im.verify()
        with Image.open(path) as im:
            extrema = im.convert("L").getextrema()
            if extrema[1] - extrema[0] < 20:
                return False
        return True
    except Exception:
        return False

def is_valid_video(path):
    try:
        if not os.path.exists(path) or os.path.getsize(path) < 50000:
            return False
        clip = VideoFileClip(path)
        dur = clip.duration
        clip.close()
        return dur is not None and dur >= 1.5
    except Exception:
        return False

def generate_3d_visual(prompt, idx, prefix="scene", is_vertical=True):
    """
    Generates vibrant, stylized vector/3D illustrated visuals matching high-retention
    animated storytelling reels. Never falls back to blank screens.
    """
    headers = {"Authorization": f"Bearer {HF_TOKEN}"} if HF_TOKEN else {}
    vid_path = f"temp_{prefix}_{idx}.mp4"
    img_path = f"temp_{prefix}_{idx}.png"
    w, h = (1080, 1920) if is_vertical else (1920, 1080)

    clean_prompt = f"Vibrant stylized 2D/3D vector cartoon illustration, bold black outlines, big glossy expressive eyes, glowing radial mandala background, rich saturated jewel colors, crisp animation frame, no text, {prompt}"

    # 1. Hugging Face Router High-Res Image Models (FLUX.1-schnell excels at stylized vector/cartoon art)
    if HF_TOKEN:
        img_models = [
            "https://router.huggingface.co/hf-inference/models/black-forest-labs/FLUX.1-schnell",
            "https://router.huggingface.co/hf-inference/models/stabilityai/stable-diffusion-xl-base-1.0"
        ]
        for model_url in img_models:
            try:
                res = requests.post(
                    model_url,
                    headers=headers,
                    json={"inputs": clean_prompt},
                    timeout=45
                )
                if res.status_code == 200 and len(res.content) > 12000:
                    with open(img_path, "wb") as f:
                        f.write(res.content)
                    if is_valid_image(img_path):
                        print(f"[Scene {idx}] Generated stylized art via HF.")
                        return img_path, "image"
            except Exception as e:
                print(f"[Scene {idx}] HF Image skip: {e}")

    # 2. Keyless Pollinations Flux/Turbo API with retries
    encoded_prompt = urllib.parse.quote(clean_prompt[:450])
    seed = random.randint(1000, 999999)
    poll_urls = [
        f"https://image.pollinations.ai/prompt/{encoded_prompt}?width={w}&height={h}&seed={seed}&model=flux&nologo=true",
        f"https://image.pollinations.ai/prompt/{encoded_prompt}?width={w}&height={h}&seed={seed+1}&model=turbo&nologo=true"
    ]
    for attempt in range(3):
        for url in poll_urls:
            try:
                res = requests.get(url, timeout=45)
                if res.status_code == 200 and len(res.content) > 12000:
                    with open(img_path, "wb") as f:
                        f.write(res.content)
                    if is_valid_image(img_path):
                        print(f"[Scene {idx}] Generated stylized art via Pollinations.")
                        return img_path, "image"
            except Exception as e:
                print(f"[Scene {idx}] Pollinations retry {attempt}: {e}")
        time.sleep(2)

    # 3. Wikimedia Commons Historical/Mythological Art Fallback
    try:
        search_terms = " ".join(prompt.split()[:4]) + " mythology art"
        wiki_url = f"https://commons.wikimedia.org/w/api.php?action=query&generator=search&gsrsearch={urllib.parse.quote(search_terms)}&gsrnamespace=6&gsrlimit=5&prop=imageinfo&iiprop=url&format=json"
        wres = requests.get(wiki_url, headers={"User-Agent": "AutoHistoryBot/1.0"}, timeout=15).json()
        pages = wres.get("query", {}).get("pages", {})
        for p in pages.values():
            iurl = p.get("imageinfo", [{}])[0].get("url", "")
            if iurl.lower().endswith((".jpg", ".jpeg", ".png")):
                img_data = requests.get(iurl, headers={"User-Agent": "AutoHistoryBot/1.0"}, timeout=20).content
                with open(img_path, "wb") as f:
                    f.write(img_data)
                if is_valid_image(img_path):
                    return img_path, "image"
    except Exception:
        pass

    # 4. Vibrant Radial Mandala Gradient Fallback (Never black/blank)
    y_grid, x_grid = np.ogrid[:h, :w]
    cx, cy = w // 2, h // 2
    dist = np.sqrt((x_grid - cx)**2 + (y_grid - cy)**2)
    angle = np.arctan2(y_grid - cy, x_grid - cx)
    rays = (np.sin(angle * 16 + idx) + 1) * 0.5
    r = np.clip(90 + rays * 120 - dist * 0.04, 30, 245).astype(np.uint8)
    g = np.clip(40 + rays * 80 - dist * 0.02, 20, 200).astype(np.uint8)
    b = np.clip(140 + (1 - rays) * 90 - dist * 0.03, 50, 250).astype(np.uint8)
    Image.fromarray(np.stack([r, g, b], axis=-1)).save(img_path)
    return img_path, "image"

def create_sound_design(total_duration, beat_times, output_wav="bg_sfx.wav", upbeat=True):
    """
    Studio-grade audio design:
    - For Shorts (upbeat=True): Catchy rhythmic percussion groove + melodic pluck + pop/whoosh transition SFX.
    - For Long Docs (upbeat=False): Dark thriller minor synth pad + sub-bass heartbeat + cinematic boom.
    """
    sr = 44100
    t = np.linspace(0, total_duration, int(sr * total_duration), endpoint=False)
    audio = np.zeros_like(t)

    if upbeat:
        # Catchy 115 BPM upbeat rhythmic groove (Kick + Hi-Hat + Melodic Pluck)
        beat_interval = 60.0 / 115.0
        scale_freqs = [261.63, 311.13, 349.23, 392.00, 466.16, 523.25]  # C minor pentatonic
        for step, bt in enumerate(np.arange(0, total_duration - 0.3, beat_interval / 2)):
            start = int(bt * sr)
            # Punchy Kick on every beat (even steps)
            if step % 2 == 0:
                klen = int(0.18 * sr)
                kt = np.linspace(0, 0.18, klen)
                kick = 0.28 * np.sin(2 * np.pi * np.linspace(135, 42, klen) * kt) * np.exp(-18 * kt)
                audio[start:start+klen] += kick
            # Crisp Hi-hat on off-beats
            if step % 2 == 1:
                hlen = int(0.06 * sr)
                ht = np.linspace(0, 0.06, hlen)
                hat = 0.08 * np.random.normal(0, 1, hlen) * np.exp(-45 * ht)
                audio[start:start+hlen] += hat
            # Playful marimba/synth pluck melody
            if step % 2 == 0 or step % 4 == 3:
                plen = int(0.25 * sr)
                pt = np.linspace(0, 0.25, plen)
                freq = scale_freqs[(step * 3 + (step // 4)) % len(scale_freqs)]
                pluck = 0.14 * (np.sin(2 * np.pi * freq * pt) + 0.4 * np.sin(4 * np.pi * freq * pt)) * np.exp(-12 * pt)
                audio[start:start+plen] += pluck
    else:
        # Dark Cinematic Minor Pad for Long Documentaries
        pad_freqs = [55.0, 82.41, 110.0, 130.81, 164.81]
        pad_weights = [0.16, 0.12, 0.10, 0.07, 0.06]
        lfo = 0.75 + 0.25 * np.sin(2 * np.pi * 0.15 * t)
        for f, w in zip(pad_freqs, pad_weights):
            audio += w * np.sin(2 * np.pi * f * t + 0.3 * np.sin(2 * np.pi * 0.2 * t)) * lfo

    # Smooth low-pass filtered Whoosh + Pop/Boom on every scene cut
    b_filt, a_filt = butter(4, 1100 / (0.5 * sr), btype='low')
    for idx, bt in enumerate(beat_times):
        if bt + 0.35 < total_duration:
            start = int(bt * sr)
            length = int(0.35 * sr)
            st = np.linspace(0, 0.35, length)
            if upbeat:
                # Cartoon Pop + Crisp Swish SFX
                pop_freq = np.linspace(380, 760, int(0.09 * sr))
                pop = np.zeros(length)
                pop[:len(pop_freq)] = 0.28 * np.sin(2 * np.pi * pop_freq * st[:len(pop_freq)]) * np.exp(-22 * st[:len(pop_freq)])
                swish = 0.22 * lfilter(b_filt, a_filt, np.random.normal(0, 1, length)) * (np.sin(np.pi * st / 0.35) ** 2)
                audio[start:start+length] += (pop + swish)
            else:
                boom_env = np.sin(np.pi * np.minimum(st / 0.04, 1.0)) * np.exp(-7 * st)
                boom = 0.35 * np.sin(2 * np.pi * np.linspace(95, 30, length) * st) * boom_env
                swish = 0.28 * lfilter(b_filt, a_filt, np.random.normal(0, 1, length)) * (np.sin(np.pi * st / 0.35) ** 2)
                audio[start:start+length] += (boom + swish)

    max_val = np.max(np.abs(audio))
    if max_val > 0:
        audio = (audio / max_val) * 0.85
    wav_write(output_wav, sr, (audio * 32767).astype(np.int16))
    return output_wav

def create_high_ctr_thumbnail(bg_image_path, hook_text, output_path="thumbnail.jpg", is_vertical=False):
    size = (1080, 1920) if is_vertical else (1280, 720)
    img = Image.open(bg_image_path).convert("RGB").resize(size, Image.Resampling.LANCZOS)
    img = ImageEnhance.Contrast(img).enhance(1.25)
    img = ImageEnhance.Color(img).enhance(1.25)

    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 105 if not is_vertical else 115)
    except Exception:
        font = ImageFont.load_default()

    words = hook_text.upper().split()
    lines = [" ".join(words[i:i+2]) for i in range(0, len(words), 2)]

    y_pos = int(size[1] * 0.72) if is_vertical else (size[1] // 2 - (len(lines) * 65))
    for idx, line in enumerate(lines):
        bbox = draw.textbbox((0, 0), line, font=font)
        tw = bbox[2] - bbox[0]
        x_pos = (size[0] - tw) // 2
        color = (255, 225, 0) if idx % 2 == 0 else (255, 255, 255)
        for dx in range(-6, 7, 2):
            for dy in range(-6, 7, 2):
                draw.text((x_pos + dx, y_pos + dy), line, font=font, fill=(15, 5, 25))
        draw.text((x_pos, y_pos), line, font=font, fill=color)
        y_pos += 125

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
