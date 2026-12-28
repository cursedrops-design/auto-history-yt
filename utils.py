import os
import re
import json
import time
import math
import random
import asyncio
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageEnhance, ImageFilter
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
    "format": "Stylized 2D vector animated mythology & history storytelling",
    "language": "English-only narration",
    "visual_rules": "100% Zero-AI procedural layered vector scenes (sky, mountains, temples, ruins, lighting, particles)",
}

COMMON_TERM_FIXES = {
    "sydana": "Vimana",
    "vadic": "Vedic",
    "dichi": "Dadhichi",
    "dadhici": "Dadhichi",
    "vajer": "Vajra",
    "piti": "Paititi",
    "ptd": "Paititi",
    "pietiti": "Paititi",
    "patiti": "Paititi",
    "inkas": "Incas",
    "inka": "Inca",
    "andez": "Andes",
    "machupichu": "Machu Picchu",
}

def sanitize_text_for_tts(txt):
    if not txt:
        return txt
    for bad, good in COMMON_TERM_FIXES.items():
        txt = re.sub(rf"\b{bad}\b", good, txt, flags=re.IGNORECASE)
    # Remove hashtags from spoken narration
    txt = re.sub(r"#\w+", "", txt).strip()
    return txt

def strip_shorts_metadata(text):
    if not text:
        return ""
    cleaned = re.sub(r"(?i)#shorts?\b", "", str(text))
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip(" -|")
    return cleaned

def sanitize_script_spelling(script_data, mode="long"):
    script_data["title"] = sanitize_text_for_tts(script_data.get("title", ""))
    script_data["description"] = sanitize_text_for_tts(script_data.get("description", ""))
    if mode != "short":
        script_data["title"] = strip_shorts_metadata(script_data["title"])
        script_data["description"] = re.sub(r"(?i)#shorts?\b", "", script_data["description"]).strip()
        tags = script_data.get("tags") or []
        script_data["tags"] = [t for t in tags if "short" not in str(t).lower()]
    for sc in script_data.get("scenes") or []:
        sc["narration"] = sanitize_text_for_tts(sc.get("narration", ""))
        sc["caption"] = sanitize_text_for_tts(sc.get("caption", ""))
    return script_data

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
    analytics_block = f"\nLIVE CHANNEL PERFORMANCE DATA:\n{analytics_insights}\n" if analytics_insights else ""

    if mode == "short":
        prompt = f"""
        You are the creator behind "TS - Hourglass" animated mythology & history Shorts for a GLOBAL ENGLISH audience.
        Generate a 100% NEW, untold, witty, first-person animated storytelling script in crisp English (~45-55 seconds total).
        STRICT RULE: Do NOT use or repeat any of these past topics: [{used_str}].
        {analytics_block}
        Return ONLY valid JSON:
        {{
          "topic_id": "unique_slug_name",
          "title": "Viral Catchy Character POV Title #shorts",
          "description": "Engaging 2-line description with hashtags #mythology #history #animatedstory #shorts",
          "tags": ["mythology", "history", "animatedstory", "ancienthistory", "shorts"],
          "thumbnail_text": "3 WORD HOOK",
          "character_base": "Consistent description of the main mascot/character",
          "scenes": [
            {{
              "narration": "Short punchy spoken line (6-12 words).",
              "caption": "2-4 WORD PUNCHY CAPTION",
              "highlight_word": "KEYWORD",
              "visual_prompt": "ancient temple / mountains / jungle / ocean / desert / night sky / palace / ruins scene description"
            }}
          ]
        }}
        """
    else:
        prompt = f"""
        You are a thriller documentary & stylized animated history director for "TS - Hourglass".
        Generate a DEEP, FULL-LENGTH 4-Act English documentary script (targeting 10-14 minutes minimum, ~1,600 to 2,100 words total).
        STRICT RULE: Do NOT include '#shorts' anywhere in title, description, or tags!
        STRICT RULE: Do NOT use or repeat any of these past topics: [{used_str}].
        {analytics_block}
        Return ONLY valid JSON with this structure:
        {{
          "topic_id": "unique_slug_name",
          "title": "Compelling Long-Form Documentary Title (NO #shorts)",
          "description": "Detailed 3-4 sentence documentary synopsis without #shorts.",
          "tags": ["documentary", "history", "ancientmysteries", "mythology", "animation"],
          "thumbnail_text": "3-4 WORD HOOK",
          "scenes": [
            {{
              "act": "Act 1 - The Discovery",
              "narration": "Rich, atmospheric documentary narration paragraph (45-65 words per scene, natural pacing, no filler).",
              "visual_prompt": "Describe setting clearly: jungle, andes mountains, temple ruins, subterranean cavern, desert pyramids, golden city, storm ocean, night stars, palace interior, etc."
            }}
          ]
        }}
        Produce 32 to 38 richly written scenes (45-65 words each) so the total spoken runtime easily exceeds 10 minutes.
        """

    env_models = [
        m.strip() for m in os.environ.get("GEMINI_MODEL_FALLBACKS", "").split(",") if m.strip()
    ]
    models_to_try = env_models or ["gemini-2.5-flash", "gemini-2.0-flash", "gemini-3.5-flash-lite"]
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
                        temperature=0.80
                    )
                )
                raw_text = _strip_json_fences(response.text)
                data = json.loads(raw_text)
                if not data.get("scenes"):
                    raise ValueError(f"Model {model_name} returned JSON with 0 scenes")
                data = sanitize_script_spelling(data, mode=mode)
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

async def _generate_edge_tts(text, output_path, voice="en-US-AndrewMultilingualNeural", rate="-3%", pitch="-2Hz"):
    communicate = edge_tts.Communicate(text, voice, rate=rate, pitch=pitch)
    await communicate.save(output_path)

def generate_voiceover(text, output_path, is_long=False):
    text = sanitize_text_for_tts((text or "").strip())
    if not text:
        raise ValueError("generate_voiceover received empty text!")
    voice = "en-US-AndrewMultilingualNeural" if is_long else "en-US-BrianMultilingualNeural"
    rate = "-4%" if is_long else "+4%"
    pitch = "-2Hz" if is_long else "+0Hz"
    try:
        asyncio.run(_generate_edge_tts(text, output_path, voice=voice, rate=rate, pitch=pitch))
        if os.path.exists(output_path) and os.path.getsize(output_path) > 500:
            return output_path
    except Exception as e:
        print(f"[TTS] Edge-TTS failed, falling back to gTTS: {e}")
    tts = gTTS(text=text, lang="en", slow=False)
    tts.save(output_path)
    return output_path

def _pick_theme_palette(prompt_text, seed):
    txt = (prompt_text or "").lower()
    if any(k in txt for k in ["jungle", "amazon", "forest", "inca", "paititi", "andes", "valley"]):
        return {
            "theme": "jungle_andes",
            "sky_top": (10, 26, 38), "sky_bot": (34, 82, 74),
            "sun": (255, 210, 110), "far": (18, 48, 48), "mid": (14, 38, 34), "near": (9, 24, 20),
            "accent": (255, 198, 70), "glow": (95, 210, 165)
        }
    if any(k in txt for k in ["desert", "egypt", "pyramid", "sand", "tomb", "pharaoh", "dune"]):
        return {
            "theme": "desert_ruins",
            "sky_top": (28, 16, 40), "sky_bot": (190, 102, 52),
            "sun": (255, 224, 130), "far": (122, 62, 36), "mid": (82, 38, 22), "near": (42, 18, 12),
            "accent": (255, 210, 85), "glow": (255, 145, 70)
        }
    if any(k in txt for k in ["ocean", "sea", "ship", "atlantis", "water", "storm", "island"]):
        return {
            "theme": "ocean_storm",
            "sky_top": (8, 16, 34), "sky_bot": (24, 62, 92),
            "sun": (160, 215, 245), "far": (14, 36, 58), "mid": (10, 28, 48), "near": (6, 16, 28),
            "accent": (110, 220, 255), "glow": (70, 180, 230)
        }
    if any(k in txt for k in ["cave", "cavern", "underground", "vault", "chamber", "tunnel", "acoustic"]):
        return {
            "theme": "cavern_mystery",
            "sky_top": (12, 10, 24), "sky_bot": (44, 28, 62),
            "sun": (255, 185, 85), "far": (24, 18, 38), "mid": (18, 12, 28), "near": (10, 8, 18),
            "accent": (255, 160, 60), "glow": (160, 100, 255)
        }
    # Default royal ancient night sky
    return {
        "theme": "ancient_night",
        "sky_top": (12, 14, 34), "sky_bot": (48, 32, 72),
        "sun": (255, 218, 120), "far": (26, 22, 46), "mid": (18, 14, 34), "near": (10, 8, 22),
        "accent": (255, 205, 80), "glow": (120, 160, 255)
    }

def _draw_layered_vector_scene(w, h, prompt, idx):
    """
    100% Zero-AI procedural 2D/vector illustration generator:
    - Smooth atmospheric sky gradient
    - Celestial body (sun/moon) + radial halo
    - Twinkling stars / atmospheric dust
    - 3-plane parallax mountain/ridge silhouettes
    - Architectural focal landmark (stepped Inca temple, pyramid, monolith arches, or ruins)
    - Foreground framing silhouettes + subtle vignette
    """
    rng = random.Random(1000 + idx * 73)
    pal = _pick_theme_palette(prompt, idx)

    # Sky gradient via numpy (fast & smooth)
    y = np.linspace(0, 1, h)[:, None]
    r = (pal["sky_top"][0] * (1 - y) + pal["sky_bot"][0] * y).astype(np.uint8)
    g = (pal["sky_top"][1] * (1 - y) + pal["sky_bot"][1] * y).astype(np.uint8)
    b = (pal["sky_top"][2] * (1 - y) + pal["sky_bot"][2] * y).astype(np.uint8)
    sky = np.repeat(np.stack([r, g, b], axis=-1), w, axis=1)
    img = Image.fromarray(sky, "RGB").convert("RGBA")
    draw = ImageDraw.Draw(img, "RGBA")

    # Subtle stars in upper sky
    for _ in range(95):
        sx = rng.randint(0, w)
        sy = rng.randint(0, int(h * 0.55))
        sr = rng.choice([1, 1, 2, 3])
        alpha = rng.randint(70, 210)
        draw.ellipse([sx - sr, sy - sr, sx + sr, sy + sr], fill=(255, 250, 235, alpha))

    # Sun / Moon glow behind horizon
    cx = int(w * rng.uniform(0.32, 0.68))
    cy = int(h * rng.uniform(0.30, 0.44))
    sun_r = int(min(w, h) * 0.11)
    for k in range(6, 0, -1):
        rr = int(sun_r * (1.0 + k * 0.42))
        a = int(34 / k)
        draw.ellipse([cx - rr, cy - rr, cx + rr, cy + rr], fill=(*pal["sun"], a))
    draw.ellipse([cx - sun_r, cy - sun_r, cx + sun_r, cy + sun_r], fill=(*pal["sun"], 235))

    # 3-layer parallax ridges
    def draw_ridge(base_y, amp, col, points=14):
        step = w / (points - 1)
        poly = [(0, h)]
        for p in range(points):
            px = int(p * step)
            py = int(base_y + math.sin(p * 1.3 + idx) * amp * 0.5 + rng.uniform(-amp * 0.5, amp * 0.5))
            poly.append((px, py))
        poly.append((w, h))
        draw.polygon(poly, fill=(*col, 255))

    draw_ridge(int(h * 0.54), int(h * 0.10), pal["far"], points=16)
    draw_ridge(int(h * 0.64), int(h * 0.08), pal["mid"], points=14)

    # Atmospheric mist band
    mist = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    md = ImageDraw.Draw(mist, "RGBA")
    for my in range(int(h * 0.48), int(h * 0.72), 4):
        frac = 1.0 - abs((my - h * 0.60) / (h * 0.12))
        a = max(0, int(45 * frac))
        md.line([(0, my), (w, my)], fill=(*pal["glow"], a), width=4)
    img = Image.alpha_composite(img, mist)
    draw = ImageDraw.Draw(img, "RGBA")

    # Focal Landmark silhouette (stepped temple / pyramid / acoustic monoliths)
    lx = w // 2
    ly = int(h * 0.66)
    if pal["theme"] == "desert_ruins":
        base_w = int(w * 0.28)
        top_y = int(h * 0.40)
        draw.polygon([(lx - base_w, ly + 80), (lx, top_y), (lx + base_w, ly + 80)], fill=(*pal["near"], 255))
        draw.polygon([(lx, top_y), (lx + base_w, ly + 80), (lx + int(base_w * 0.12), ly + 80)], fill=(*pal["accent"], 42))
    elif pal["theme"] == "jungle_andes" or pal["theme"] == "cavern_mystery":
        # Stepped ancient stone temple / acoustic monoliths
        tiers = 5
        for t in range(tiers):
            tw = int(w * (0.28 - t * 0.042))
            th = int(h * 0.048)
            ty = ly - t * th
            draw.rectangle([lx - tw, ty, lx + tw, ty + th + 6], fill=(*pal["near"], 255), outline=(*pal["accent"], 65), width=2)
        # Glowing doorway portal
        pw, ph = int(w * 0.032), int(h * 0.09)
        draw.rounded_rectangle([lx - pw, ly - ph + 15, lx + pw, ly + 15], radius=10, fill=(*pal["accent"], 190))
        # Flanking standing monolith stones
        for side in (-1, 1):
            mx = lx + side * int(w * 0.24)
            mh = int(h * rng.uniform(0.14, 0.22))
            mw = int(w * 0.028)
            draw.polygon([(mx - mw, ly + 50), (mx - mw // 2, ly - mh), (mx + mw // 2, ly - mh), (mx + mw, ly + 50)],
                         fill=(*pal["near"], 255), outline=(*pal["glow"], 55))
    else:
        # Ancient colonnade / monolith arch
        for k in range(-2, 3):
            px = lx + k * int(w * 0.075)
            pw = int(w * 0.018)
            draw.rectangle([px - pw, int(h * 0.48), px + pw, ly + 60], fill=(*pal["near"], 255))
        draw.rectangle([lx - int(w * 0.19), int(h * 0.46), lx + int(w * 0.19), int(h * 0.49)],
                       fill=(*pal["near"], 255), outline=(*pal["accent"], 60), width=2)

    # Foreground dark ground ridge
    draw_ridge(int(h * 0.78), int(h * 0.05), pal["near"], points=12)

    # Subtle radial vignette for cinematic depth
    yg, xg = np.ogrid[:h, :w]
    dist = np.sqrt(((xg - w / 2) / (w / 2)) ** 2 + ((yg - h / 2) / (h / 2)) ** 2)
    vig = np.clip(1.0 - 0.35 * (dist ** 2), 0.55, 1.0)[..., None]
    arr = np.array(img.convert("RGB"), dtype=np.float32) * vig
    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), "RGB")

def generate_3d_visual(prompt, idx, prefix="scene", is_vertical=True):
    """
    Zero-AI procedural vector scene generator (no HF_TOKEN, no Pollinations, no watermarks).
    """
    img_path = f"temp_{prefix}_{idx}.png"
    w, h = (1080, 1920) if is_vertical else (1920, 1080)
    frame = _draw_layered_vector_scene(w, h, prompt, idx)
    frame.save(img_path, "PNG")
    return img_path, "image"

def create_sound_design(total_duration, beat_times, output_wav="bg_sfx.wav", upbeat=True):
    """
    Cleaner cinematic ambient pad + soft rhythmic pulse + gentle scene transition whoosh
    (replaces harsh static sine drones).
    """
    total_duration = max(1.0, float(total_duration))
    sr = 44100
    t = np.linspace(0, total_duration, int(sr * total_duration), endpoint=False)
    audio = np.zeros_like(t, dtype=np.float32)

    if upbeat:
        beat_interval = 60.0 / 110.0
        scale = [220.0, 261.63, 293.66, 329.63, 392.00]
        for step, bt in enumerate(np.arange(0, total_duration - 0.3, beat_interval / 2)):
            start = int(bt * sr)
            if step % 2 == 0:
                klen = min(int(0.16 * sr), len(audio) - start)
                kt = np.linspace(0, 0.16, klen)
                audio[start:start + klen] += 0.22 * np.sin(2 * np.pi * np.linspace(110, 42, klen) * kt) * np.exp(-20 * kt)
            plen = min(int(0.28 * sr), len(audio) - start)
            pt = np.linspace(0, 0.28, plen)
            freq = scale[(step * 2) % len(scale)]
            audio[start:start + plen] += 0.08 * np.sin(2 * np.pi * freq * pt) * np.exp(-10 * pt)
    else:
        # Warm, evolving minor ambient documentary pad (A2-C3-E3-G3 with slow LFO)
        lfo = 0.72 + 0.28 * np.sin(2 * np.pi * 0.07 * t)
        pad = (
            0.22 * np.sin(2 * np.pi * 110.0 * t)
            + 0.16 * np.sin(2 * np.pi * 130.81 * t)
            + 0.14 * np.sin(2 * np.pi * 164.81 * t)
            + 0.10 * np.sin(2 * np.pi * 196.00 * t)
        ) * lfo
        # Low-pass filter so pad sits smoothly under narration
        b_lp, a_lp = butter(4, 520 / (0.5 * sr), btype="low")
        audio += lfilter(b_lp, a_lp, pad).astype(np.float32)

    # Gentle scene-change whoosh (soft filtered noise)
    b_wf, a_wf = butter(4, 650 / (0.5 * sr), btype="low")
    for bt in beat_times:
        if bt + 0.45 < total_duration:
            start = int(bt * sr)
            length = min(int(0.45 * sr), len(audio) - start)
            st = np.linspace(0, 1, length)
            env = np.sin(np.pi * st) ** 2
            noise = lfilter(b_wf, a_wf, np.random.normal(0, 1, length))
            audio[start:start + length] += (0.12 * noise * env).astype(np.float32)

    max_val = float(np.max(np.abs(audio)))
    if max_val > 0:
        audio = (audio / max_val) * 0.78
    wav_write(output_wav, sr, (audio * 32767).astype(np.int16))
    return output_wav

def create_high_ctr_thumbnail(bg_image_path, hook_text, output_path="thumbnail.jpg", is_vertical=False):
    size = (1080, 1920) if is_vertical else (1280, 720)
    img = Image.open(bg_image_path).convert("RGB").resize(size, Image.Resampling.LANCZOS)
    img = ImageEnhance.Contrast(img).enhance(1.22)
    img = ImageEnhance.Color(img).enhance(1.22)
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 96 if not is_vertical else 110)
    except Exception:
        font = ImageFont.load_default()
    words = (hook_text or "THE UNTOLD TRUTH").upper().split()
    lines = [" ".join(words[i:i + 2]) for i in range(0, len(words), 2)]
    y_pos = int(size[1] * 0.70) if is_vertical else (size[1] // 2 - (len(lines) * 60))
    for idx, line in enumerate(lines[:3]):
        bbox = draw.textbbox((0, 0), line, font=font)
        x_pos = (size[0] - (bbox[2] - bbox[0])) // 2
        color = (255, 222, 70) if idx % 2 == 0 else (255, 255, 255)
        for dx in range(-6, 7, 2):
            for dy in range(-6, 7, 2):
                draw.text((x_pos + dx, y_pos + dy), line, font=font, fill=(10, 8, 18))
        draw.text((x_pos, y_pos), line, font=font, fill=color)
        y_pos += 115
    img.save(output_path, quality=95)
    return output_path
