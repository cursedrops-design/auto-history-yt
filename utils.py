import os
import json
import time
import random
import urllib.parse
import asyncio
import requests
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageEnhance
from google import genai
from google.genai import types
import edge_tts
from gtts import gTTS
from scipy.io.wavfile import write as wav_write
from scipy.signal import butter, lfilter
from moviepy.editor import VideoFileClip
from youtube_helper import get_channel_performance_summary

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")
HF_TOKEN = os.environ.get("HF_TOKEN")
client = genai.Client(api_key=GEMINI_API_KEY) if GEMINI_API_KEY else None

HISTORY_FILE = "used_topics.json"

CHANNEL_STYLE_PROFILE = {
    "channel_name": "TS - Hourglass",
    "format": "First-person POV mythology & history animated Shorts (~55-65s)",
    "language": "English-only narration and bold captions",
    "pacing": "14-18 short beats, 2.5-4s each, punchy modern twist, interactive CTA",
    "visual_rules": "Bold dark outlines, expressive eyes, radial mandala/glowing backdrop, clear focal character + prop",
}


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


def _strip_json_fences(text):
    text = (text or "").strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    return text


def build_channel_aligned_scene_plan(script_data, is_vertical=True):
    """Normalize scene framing, camera motion, and caption highlights for TS - Hourglass."""
    scenes = script_data.get("scenes") or []
    normalized = []
    poses = ["talk", "point", "react", "talk"]
    emotions = ["shocked", "explain", "secret", "explain"]

    for i, sc in enumerate(scenes):
        item = dict(sc)
        narration = (item.get("narration") or "").strip()
        words = [w.strip(".,!?\"'") for w in narration.split() if w.strip(".,!?\"'")]
        if not item.get("caption"):
            item["caption"] = " ".join(words[:4]).upper() if words else "MYTH REVEALED"
        if not item.get("highlight_word"):
            longest = max(words, key=len) if words else "MYTH"
            item["highlight_word"] = longest.upper()
        item["emotion"] = item.get("emotion") or emotions[i % len(emotions)]
        item["pose"] = item.get("pose") or poses[i % len(poses)]
        item["camera_zoom"] = "punch_in" if i in (0, len(scenes) - 1) else ("pull_back" if i % 4 == 2 else "drift")
        item["aspect_ratio"] = "9:16" if is_vertical else "16:9"
        normalized.append(item)
    return normalized


def generate_unique_script(mode="short"):
    if client is None:
        raise RuntimeError(
            "GEMINI_API_KEY environment variable is missing! Set GEMINI_API_KEY in GitHub Secrets or your local env."
        )

    used_topics = load_used_topics()
    used_str = ", ".join(used_topics[-50:]) if used_topics else "None"
    analytics_insights = get_channel_performance_summary(max_videos=15)
    analytics_block = f"\nLIVE CHANNEL PERFORMANCE DATA (Optimize topic choice & hook based on this):\n{analytics_insights}\n" if analytics_insights else ""

    if mode == "short":
        prompt = f"""
        You are the creator behind "TS - Hourglass" animated mythology & history Shorts for a GLOBAL ENGLISH audience.
        Generate a 100% NEW, untold, witty, first-person animated storytelling script in crisp, engaging English where the MAIN HISTORICAL/MYTHOLOGICAL CREATURE, ARTIFACT, OR CHARACTER speaks directly to the viewer in 1st person ("I", "me")!
        STRICT RULE: Do NOT use or repeat any of these past topics: [{used_str}].
        {analytics_block}
        Style & Structure Rules:
1. **TS - Hourglass First-Person POV Hook (0-4s):** Shocking claim + dark/funny twist in 1st person.
2. **Fast-Paced Micro-Scenes:** 14 to 18 punchy visual beats (2.5-4s each, ~55-65s total, ~140-165 words).
3. **Relatable Modern Twist:** Connect the ancient myth/history to an everyday modern habit (battery, Wi-Fi, notifications, etc.).
4. **Interactive CTA:** Short comment question + subscribe hook.
5. **Visual Art Direction:** Every visual_prompt MUST specify: "Vibrant 2D/2.5D stylized vector cartoon character illustration, bold dark outlines, expressive big glossy eyes, glowing radial mandala background, rich jewel-tone colors, no text".

        Return ONLY valid JSON in this exact format:
        {{
          "topic_id": "unique_slug_name",
          "title": "Viral Catchy Character POV Title #shorts",
          "description": "Engaging 2-line description with hashtags #mythology #history #animatedstory #shorts",
          "tags": ["mythology", "history", "animatedstory", "ancienthistory", "shorts"],
          "thumbnail_text": "3 WORD HOOK",
          "character_base": "Consistent description of the main expressive mascot/artifact character",
          "scenes": [
            {{
              "narration": "Short punchy spoken line (6-12 words).",
              "caption": "2-4 WORD PUNCHY CAPTION",
              "highlight_word": "ONE_KEY_WORD_IN_YELLOW",
              "visual_prompt": "Vibrant stylized vector cartoon illustration, bold outlines, expressive big eyes, glowing mandala background, [pose, expression, props]"
            }}
          ]
        }}
        """
    else:
        prompt = f"""
        You are a thriller documentary & stylized animated history director for "TS - Hourglass".
        Generate a deep, 4-Act English documentary script on an untold historical or ancient mythological mystery.
        STRICT RULE: Do NOT use or repeat any of these past topics: [{used_str}].
        {analytics_block}
        Return ONLY valid JSON with topic_id, title, description, tags, thumbnail_text, thumbnail_prompt, and scenes (35-42 beats).
        """

    env_models = [
        m.strip() for m in os.environ.get("GEMINI_MODEL_FALLBACKS", "").split(",") if m.strip()
    ]
    models_to_try = env_models or ["gemini-3.5-flash-lite", "gemini-3.8-flash"]
    retries_per_model = int(os.environ.get("GEMINI_RETRIES", "3"))
    last_error = None

    for model_name in models_to_try:
        for attempt in range(1, retries_per_model + 1):
            try:
                print(f"[Script] Trying Gemini model: {model_name} (attempt {attempt}/{retries_per_model})...")
                response = client.models.generate_content(
                    model=model_name,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json",
                        temperature=0.85
                    )
                )
                raw_text = _strip_json_fences(response.text)
                data = json.loads(raw_text)
                if not data.get("scenes"):
                    raise ValueError(f"Model {model_name} returned JSON with 0 scenes")
                data = sanitize_script_spelling(data)
                data["scenes"] = build_channel_aligned_scene_plan(data, is_vertical=(mode == "short"))
                print(f"[Script] Generated {len(data['scenes'])} scenes via {model_name}.")
                return data
            except Exception as e:
                last_error = e
                err_str = str(e)
                print(f"[Script] Model {model_name} attempt {attempt} failed: {err_str}")
                if "404" in err_str or "NOT_FOUND" in err_str:
                    break
                if attempt < retries_per_model:
                    sleep_s = min(20, 2 ** attempt) + random.uniform(0.5, 1.5)
                    print(f"[Script] Backing off {sleep_s:.1f}s before retry...")
                    time.sleep(sleep_s)

    raise RuntimeError(f"All Gemini models failed to generate script. Last error: {last_error}")


async def _generate_edge_tts(text, output_path, voice="en-US-BrianMultilingualNeural"):
    communicate = edge_tts.Communicate(text, voice, rate="+8%", pitch="+1Hz")
    await communicate.save(output_path)


def generate_voiceover(text, output_path, is_long=False):
    text = (text or "").strip()
    if not text:
        raise ValueError("generate_voiceover received empty text!")
    voice = "en-US-AndrewMultilingualNeural" if is_long else "en-US-BrianMultilingualNeural"
    try:
        asyncio.run(_generate_edge_tts(text, output_path, voice=voice))
        if os.path.exists(output_path) and os.path.getsize(output_path) > 500:
            return output_path
    except Exception as e:
        print(f"[TTS] Edge-TTS failed, falling back to gTTS: {e}")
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
    headers = {"Authorization": f"Bearer {HF_TOKEN}"} if HF_TOKEN else {}
    img_path = f"temp_{prefix}_{idx}.png"
    w, h = (1080, 1920) if is_vertical else (1920, 1080)
    clean_prompt = (
        "Vibrant stylized 2D/3D vector cartoon illustration, bold black outlines, "
        "big glossy expressive eyes, glowing radial mandala background, "
        f"rich saturated jewel colors, crisp animation frame, no text, {prompt}"
    )
    if HF_TOKEN:
        for model_url in [
            "https://router.huggingface.co/hf-inference/models/black-forest-labs/FLUX.1-schnell",
            "https://router.huggingface.co/hf-inference/models/stabilityai/stable-diffusion-xl-base-1.0"
        ]:
            try:
                res = requests.post(model_url, headers=headers, json={"inputs": clean_prompt}, timeout=45)
                if res.status_code == 200 and len(res.content) > 12000:
                    with open(img_path, "wb") as f:
                        f.write(res.content)
                    if is_valid_image(img_path):
                        return img_path, "image"
            except Exception:
                pass

    encoded_prompt = urllib.parse.quote(clean_prompt[:450])
    seed = random.randint(1000, 999999)
    for _ in range(3):
        for url in [
            f"https://image.pollinations.ai/prompt/{encoded_prompt}?width={w}&height={h}&seed={seed}&model=flux&nologo=true",
            f"https://image.pollinations.ai/prompt/{encoded_prompt}?width={w}&height={h}&seed={seed+1}&model=turbo&nologo=true"
        ]:
            try:
                res = requests.get(url, timeout=45)
                if res.status_code == 200 and len(res.content) > 12000:
                    with open(img_path, "wb") as f:
                        f.write(res.content)
                    if is_valid_image(img_path):
                        return img_path, "image"
            except Exception:
                pass
        time.sleep(2)

    y_grid, x_grid = np.ogrid[:h, :w]
    cx, cy = w // 2, h // 2
    dist = np.sqrt((x_grid - cx) ** 2 + (y_grid - cy) ** 2)
    angle = np.arctan2(y_grid - cy, x_grid - cx)
    rays = (np.sin(angle * 16 + idx) + 1) * 0.5
    r = np.clip(90 + rays * 120 - dist * 0.04, 30, 245).astype(np.uint8)
    g = np.clip(40 + rays * 80 - dist * 0.02, 20, 200).astype(np.uint8)
    b = np.clip(140 + (1 - rays) * 90 - dist * 0.03, 50, 250).astype(np.uint8)
    Image.fromarray(np.stack([r, g, b], axis=-1)).save(img_path)
    return img_path, "image"


def create_sound_design(total_duration, beat_times, output_wav="bg_sfx.wav", upbeat=True):
    total_duration = max(1.0, float(total_duration))
    sr = 44100
    t = np.linspace(0, total_duration, int(sr * total_duration), endpoint=False)
    audio = np.zeros_like(t)
    if upbeat:
        beat_interval = 60.0 / 115.0
        scale_freqs = [261.63, 311.13, 349.23, 392.00, 466.16, 523.25]
        for step, bt in enumerate(np.arange(0, total_duration - 0.3, beat_interval / 2)):
            start = int(bt * sr)
            if step % 2 == 0:
                klen = int(0.18 * sr)
                kt = np.linspace(0, 0.18, klen)
                audio[start:start + klen] += 0.28 * np.sin(2 * np.pi * np.linspace(135, 42, klen) * kt) * np.exp(-18 * kt)
            if step % 2 == 0 or step % 4 == 3:
                plen = int(0.25 * sr)
                pt = np.linspace(0, 0.25, plen)
                freq = scale_freqs[(step * 3 + (step // 4)) % len(scale_freqs)]
                audio[start:start + plen] += 0.14 * (np.sin(2 * np.pi * freq * pt) + 0.4 * np.sin(4 * np.pi * freq * pt)) * np.exp(-12 * pt)
    else:
        for f, w in zip([55.0, 82.41, 110.0], [0.16, 0.12, 0.10]):
            audio += w * np.sin(2 * np.pi * f * t)
    b_filt, a_filt = butter(4, 1100 / (0.5 * sr), btype="low")
    for bt in beat_times:
        if bt + 0.35 < total_duration:
            start = int(bt * sr)
            length = int(0.35 * sr)
            st = np.linspace(0, 0.35, length)
            audio[start:start + length] += 0.22 * lfilter(b_filt, a_filt, np.random.normal(0, 1, length)) * (np.sin(np.pi * st / 0.35) ** 2)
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
    lines = [" ".join(words[i:i + 2]) for i in range(0, len(words), 2)]
    y_pos = int(size[1] * 0.72) if is_vertical else (size[1] // 2 - (len(lines) * 65))
    for idx, line in enumerate(lines):
        bbox = draw.textbbox((0, 0), line, font=font)
        x_pos = (size[0] - (bbox[2] - bbox[0])) // 2
        color = (255, 225, 0) if idx % 2 == 0 else (255, 255, 255)
        for dx in range(-6, 7, 2):
            for dy in range(-6, 7, 2):
                draw.text((x_pos + dx, y_pos + dy), line, font=font, fill=(15, 5, 25))
        draw.text((x_pos, y_pos), line, font=font, fill=color)
        y_pos += 125
    img.save(output_path, quality=95)
    return output_path


COMMON_TERM_FIXES = {
    "sydana": "Vimana",
    "vadic": "Vedic",
    "dichi": "Dadhichi",
    "dadhici": "Dadhichi",
    "vajer": "Vajra",
}


def sanitize_script_spelling(script_data):
    """Fix common LLM/TTS spelling glitches in title and scene narration."""
    import re
    def _fix_text(txt):
        if not txt:
            return txt
        for bad, good in COMMON_TERM_FIXES.items():
            txt = re.sub(rf"\b{bad}\b", good, txt, flags=re.IGNORECASE)
        return txt

    script_data["title"] = _fix_text(script_data.get("title", ""))
    script_data["description"] = _fix_text(script_data.get("description", ""))
    for sc in script_data.get("scenes") or []:
        sc["narration"] = _fix_text(sc.get("narration", ""))
        sc["caption"] = _fix_text(sc.get("caption", ""))
    return script_data
