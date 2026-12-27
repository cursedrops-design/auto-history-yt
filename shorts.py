import os
import json
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageEnhance
from moviepy.editor import (
    VideoFileClip, ImageClip, AudioFileClip, CompositeAudioClip,
    concatenate_videoclips, CompositeVideoClip, vfx
)
from utils import (
    generate_unique_script, generate_voiceover, generate_3d_visual,
    create_sound_design, create_high_ctr_thumbnail, upload_to_youtube, save_used_topic
)

CHECKPOINT_FILE = "short_checkpoint.json"

def create_atrangi_caption_overlay(caption_text, highlight_word, duration, size=(1080, 1920)):
    """
    Exact caption style from the reference reel:
    - Lower-third dark purple vignette gradient so text pops 100% clearly
    - Rounded white & bright yellow bold font with thick dark purple/black stroke + drop shadow
    """
    img = Image.new("RGBA", size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Bottom gradient bar for crisp caption contrast
    for y in range(int(size[1] * 0.65), size[1]):
        alpha = int(210 * ((y - size[1] * 0.65) / (size[1] * 0.35)))
        draw.line([(0, y), (size[0], y)], fill=(18, 5, 32, alpha))

    try:
        font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 84)
    except Exception:
        font = ImageFont.load_default()

    words = caption_text.split()
    hl = (highlight_word or "").strip(".,!?").lower()

    # Measure total width to center the line with mixed yellow/white words
    word_widths = []
    space_w = draw.textbbox((0, 0), " ", font=font)[2]
    for w in words:
        bbox = draw.textbbox((0, 0), w, font=font)
        word_widths.append(bbox[2] - bbox[0])

    total_w = sum(word_widths) + space_w * max(0, len(words) - 1)
    # Wrap into 2 lines if too wide
    if total_w > size[0] - 100 and len(words) > 2:
        mid = len(words) // 2
        lines = [words[:mid], words[mid:]]
    else:
        lines = [words]

    y = int(size[1] * 0.74)
    for line_words in lines:
        l_widths = [draw.textbbox((0, 0), w, font=font)[2] for w in line_words]
        l_total = sum(l_widths) + space_w * max(0, len(line_words) - 1)
        x = (size[0] - l_total) // 2

        for w, ww in zip(line_words, l_widths):
            clean_w = w.strip(".,!?").lower()
            is_hl = (hl and clean_w == hl) or (not hl and w == line_words[0])
            fill_color = (255, 225, 0, 255) if is_hl else (255, 255, 255, 255)

            # Drop shadow
            draw.text((x + 4, y + 7), w, font=font, fill=(10, 0, 20, 230))
            # Thick outline
            for dx in range(-5, 6, 2):
                for dy in range(-5, 6, 2):
                    draw.text((x + dx, y + dy), w, font=font, fill=(20, 5, 35, 255))
            draw.text((x, y), w, font=font, fill=fill_color)
            x += ww + space_w
        y += 100

    return ImageClip(np.array(img)).set_duration(duration)

def build_short():
    if os.path.exists(CHECKPOINT_FILE):
        with open(CHECKPOINT_FILE, "r", encoding="utf-8") as f:
            script = json.load(f)
        print("Resuming Short from checkpoint...")
    else:
        script = generate_unique_script(mode="short")
        with open(CHECKPOINT_FILE, "w", encoding="utf-8") as f:
            json.dump(script, f, indent=2)

    clips = []
    voice_clips = []
    beat_times = []
    current_time = 0.0
    char_base = script.get("character_base", "Cute expressive cartoon mascot with big glossy eyes")

    for idx, scene in enumerate(script["scenes"]):
        audio_path = f"short_voice_{idx}.mp3"
        if not os.path.exists(audio_path):
            generate_voiceover(scene["narration"], audio_path, is_long=False)

        v_audio = AudioFileClip(audio_path)
        dur = max(v_audio.duration + 0.08, 1.8)
        voice_clips.append(v_audio.set_start(current_time))

        full_visual_prompt = f"{char_base}. {scene['visual_prompt']}"
        media_path, media_type = generate_3d_visual(full_visual_prompt, idx, prefix="short", is_vertical=True)

        # Enhance color vibrancy to match the reference reel
        pil_img = Image.open(media_path).convert("RGB").resize((1160, 2060), Image.Resampling.LANCZOS)
        pil_img = ImageEnhance.Color(pil_img).enhance(1.25)
        pil_img = ImageEnhance.Contrast(pil_img).enhance(1.12)
        enhanced_path = f"enh_short_{idx}.png"
        pil_img.save(enhanced_path)

        # Dynamic alternating motion (Punch-in zoom on even scenes, subtle bounce/pan on odd scenes)
        base = ImageClip(enhanced_path)
        if idx % 2 == 0:
            clip = base.resize(lambda t: 1.0 + 0.07 * (t / dur)).set_position("center").set_duration(dur)
        else:
            clip = base.resize(lambda t: 1.07 - 0.06 * (t / dur)).set_position(
                lambda t: ("center", int(-30 + 18 * np.sin(2 * np.pi * t / dur)))
            ).set_duration(dur)

        caption_clip = create_atrangi_caption_overlay(
            scene.get("caption", ""),
            scene.get("highlight_word", ""),
            dur
        )
        scene_comp = CompositeVideoClip([clip, caption_clip], size=(1080, 1920)).set_duration(dur)

        clips.append(scene_comp)
        current_time += dur
        beat_times.append(current_time)

    final_video = concatenate_videoclips(clips, method="compose")
    total_dur = final_video.duration

    # Upbeat rhythmic background music + pop/whoosh SFX on every scene cut
    sfx_wav = create_sound_design(total_dur, beat_times, "short_sfx.wav", upbeat=True)
    bg_audio = AudioFileClip(sfx_wav).volumex(0.30)
    full_voice = CompositeAudioClip(voice_clips).volumex(1.30)

    final_audio = CompositeAudioClip([bg_audio, full_voice]).set_duration(total_dur)
    final_video = final_video.set_audio(final_audio)

    os.makedirs("output", exist_ok=True)
    out_file = f"output/{script['topic_id']}_short.mp4"
    final_video.write_videofile(out_file, fps=30, codec="libx264", audio_codec="aac", threads=4)

    upload_to_youtube(
        video_path=out_file,
        title=script["title"],
        description=script["description"],
        tags=script["tags"],
        is_short=True
    )

    save_used_topic(script["title"])
    if os.path.exists(CHECKPOINT_FILE):
        os.remove(CHECKPOINT_FILE)

if __name__ == "__main__":
    build_short()
