import os
import json
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from moviepy.editor import (
    VideoFileClip, ImageClip, AudioFileClip, CompositeAudioClip,
    concatenate_videoclips, CompositeVideoClip, vfx
)
from utils import (
    generate_unique_script, generate_voiceover, generate_3d_visual,
    create_sound_design, create_high_ctr_thumbnail, upload_to_youtube, save_used_topic
)

CHECKPOINT_FILE = "short_checkpoint.json"

def create_caption_overlay(text, duration, size=(1080, 1920)):
    img = Image.new("RGBA", size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 82)
    except Exception:
        font = ImageFont.load_default()

    words = text.upper().split()
    lines = [" ".join(words[i:i+3]) for i in range(0, len(words), 3)]
    y = int(size[1] * 0.68)

    for idx, line in enumerate(lines):
        bbox = draw.textbbox((0, 0), line, font=font)
        w = bbox[2] - bbox[0]
        x = (size[0] - w) // 2
        fill_color = (255, 230, 0, 255) if idx == 0 else (255, 255, 255, 255)
        for dx in [-4, 0, 4]:
            for dy in [-4, 0, 4]:
                draw.text((x + dx, y + dy), line, font=font, fill=(0, 0, 0, 255))
        draw.text((x, y), line, font=font, fill=fill_color)
        y += 95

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
    first_visual_img = None

    for idx, scene in enumerate(script["scenes"]):
        audio_path = f"short_voice_{idx}.mp3"
        if not os.path.exists(audio_path):
            generate_voiceover(scene["narration"], audio_path, is_long=False)

        v_audio = AudioFileClip(audio_path)
        dur = v_audio.duration + 0.15
        voice_clips.append(v_audio.set_start(current_time))

        media_path, media_type = generate_3d_visual(scene["visual_prompt"], idx, prefix="short", is_vertical=True)

        if idx == 0:
            if media_type == "video":
                tmp_clip = VideoFileClip(media_path)
                tmp_clip.save_frame("short_first_raw.png", t=0.1)
                first_visual_img = "short_first_raw.png"
                tmp_clip.close()
            else:
                first_visual_img = media_path

        if media_type == "video":
            clip = VideoFileClip(media_path).without_audio().resize((1080, 1920))
            if clip.duration < dur:
                clip = clip.fx(vfx.loop, duration=dur)
            else:
                clip = clip.subclip(0, dur)
        else:
            base = ImageClip(media_path).resize((1180, 2100))
            clip = base.resize(lambda t: 1.0 + 0.04 * (t / dur)).set_position("center").set_duration(dur)

        caption_clip = create_caption_overlay(scene["caption"], dur)
        scene_comp = CompositeVideoClip([clip, caption_clip], size=(1080, 1920)).set_duration(dur)

        if idx == 0 and first_visual_img:
            hook_frame_path = create_high_ctr_thumbnail(first_visual_img, script["thumbnail_text"], "short_hook_frame.jpg", is_vertical=True)
            hook_clip = ImageClip(hook_frame_path).set_duration(0.55)
            scene_comp = CompositeVideoClip([scene_comp, hook_clip], size=(1080, 1920)).set_duration(dur)

        clips.append(scene_comp)
        current_time += dur
        beat_times.append(current_time)

    final_video = concatenate_videoclips(clips, method="compose")
    total_dur = final_video.duration

    sfx_wav = create_sound_design(total_dur, beat_times, "short_sfx.wav")
    bg_audio = AudioFileClip(sfx_wav).volumex(0.28)
    full_voice = CompositeAudioClip(voice_clips).volumex(1.25)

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
