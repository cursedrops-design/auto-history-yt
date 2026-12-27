import os
import json
import numpy as np
from PIL import Image, ImageEnhance
from moviepy.editor import (
    VideoFileClip, ImageClip, AudioFileClip, CompositeAudioClip,
    concatenate_videoclips, CompositeVideoClip, vfx
)
from utils import (
    generate_unique_script, generate_voiceover, generate_3d_visual,
    create_sound_design, create_high_ctr_thumbnail, upload_to_youtube, save_used_topic
)

CHECKPOINT_FILE = "doc_checkpoint.json"

def format_timestamp(seconds):
    mins = int(seconds // 60)
    secs = int(seconds % 60)
    return f"{mins:02d}:{secs:02d}"

def build_documentary():
    if os.path.exists(CHECKPOINT_FILE):
        with open(CHECKPOINT_FILE, "r", encoding="utf-8") as f:
            script = json.load(f)
        print("Resuming Documentary from checkpoint...")
    else:
        script = generate_unique_script(mode="long")
        with open(CHECKPOINT_FILE, "w", encoding="utf-8") as f:
            json.dump(script, f, indent=2)

    clips = []
    voice_clips = []
    beat_times = []
    chapters = []
    seen_acts = set()
    current_time = 0.0

    for idx, scene in enumerate(script["scenes"]):
        act_name = scene.get("act", "Chapter")
        if act_name not in seen_acts:
            seen_acts.add(act_name)
            chapters.append(f"{format_timestamp(current_time)} - {act_name}")

        audio_path = f"doc_voice_{idx}.mp3"
        if not os.path.exists(audio_path):
            generate_voiceover(scene["narration"], audio_path, is_long=True)

        v_audio = AudioFileClip(audio_path)
        dur = max(v_audio.duration + 0.30, 3.0)
        voice_clips.append(v_audio.set_start(current_time))

        media_path, media_type = generate_3d_visual(scene["visual_prompt"], idx, prefix="doc", is_vertical=False)

        if media_type == "video":
            clip = VideoFileClip(media_path).without_audio().resize((1920, 1080))
            if clip.duration < dur:
                clip = clip.fx(vfx.loop, duration=dur)
            else:
                clip = clip.subclip(0, dur)
        else:
            # Enhance color vibrancy and contrast for cinematic look
            pil_img = Image.open(media_path).convert("RGB").resize((2080, 1170), Image.Resampling.LANCZOS)
            pil_img = ImageEnhance.Color(pil_img).enhance(1.22)
            pil_img = ImageEnhance.Contrast(pil_img).enhance(1.12)
            enh_path = f"enh_doc_{idx}.png"
            pil_img.save(enh_path)

            base = ImageClip(enh_path)
            if idx % 2 == 0:
                clip = base.resize(lambda t: 1.0 + 0.04 * (t / dur)).set_position("center").set_duration(dur)
            else:
                clip = base.resize(lambda t: 1.04 - 0.03 * (t / dur)).set_position(
                    lambda t: ("center", int(-20 + 15 * np.sin(np.pi * t / dur)))
                ).set_duration(dur)

        clips.append(clip.set_duration(dur))
        current_time += dur
        beat_times.append(current_time)

    final_video = concatenate_videoclips(clips, method="compose")
    total_dur = final_video.duration

    # Updated signature with upbeat=False for dark thriller documentary score
    sfx_wav = create_sound_design(total_dur, beat_times, "doc_sfx.wav", upbeat=False)
    bg_audio = AudioFileClip(sfx_wav).volumex(0.24)
    full_voice = CompositeAudioClip(voice_clips).volumex(1.25)

    final_audio = CompositeAudioClip([bg_audio, full_voice]).set_duration(total_dur)
    final_video = final_video.set_audio(final_audio)

    os.makedirs("output", exist_ok=True)
    out_file = f"output/{script['topic_id']}_documentary.mp4"
    final_video.write_videofile(out_file, fps=24, codec="libx264", audio_codec="aac", threads=4)

    # Generate High-CTR Movie Poster Thumbnail
    thumb_raw, thumb_type = generate_3d_visual(script["thumbnail_prompt"], 999, prefix="thumb", is_vertical=False)
    if thumb_type == "video":
        t_clip = VideoFileClip(thumb_raw)
        t_clip.save_frame("thumb_base.png", t=0.1)
        thumb_raw = "thumb_base.png"
        t_clip.close()

    thumb_path = create_high_ctr_thumbnail(thumb_raw, script["thumbnail_text"], "output/movie_thumbnail.jpg", is_vertical=False)

    # Auto YouTube Chapter Timestamps in Description
    chapters_text = "\n\nCHAPTERS:\n" + "\n".join(chapters)
    full_description = script["description"] + chapters_text

    doc_id = upload_to_youtube(
        video_path=out_file,
        title=script["title"],
        description=full_description,
        tags=script["tags"],
        thumbnail_path=thumb_path,
        is_short=False
    )

    # Extract 45s Auto-Trailer Short from Cold Open
    trailer_dur = min(45, total_dur)
    trailer_clip = final_video.subclip(0, trailer_dur).resize(height=1920).crop(x_center=1706, width=1080, height=1920)
    trailer_file = f"output/{script['topic_id']}_trailer.mp4"
    trailer_clip.write_videofile(trailer_file, fps=30, codec="libx264", audio_codec="aac", threads=4)

    upload_to_youtube(
        video_path=trailer_file,
        title=f"{script['title'][:75]} (Trailer) #shorts",
        description=f"Watch the full documentary on our channel! Full video: https://youtu.be/{doc_id}\n#documentary #history #shorts",
        tags=script["tags"] + ["shorts", "trailer"],
        is_short=True
    )

    save_used_topic(script["title"])
    if os.path.exists(CHECKPOINT_FILE):
        os.remove(CHECKPOINT_FILE)

if __name__ == "__main__":
    build_documentary()
