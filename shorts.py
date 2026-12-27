import os
import subprocess
from cartoon_animator import CartoonAnimator
from utils import (
    generate_unique_script,
    generate_voiceover,
    generate_3d_visual,
    create_sound_design,
    create_high_ctr_thumbnail,
    save_used_topic,
)
from youtube_helper import concat_videos, upload_to_youtube


def get_duration(media_path):
    res = subprocess.run([
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", media_path
    ], capture_output=True, text=True)
    return float(res.stdout.strip() or 0.0)


def mix_voice_with_bgm_and_sfx(video_mp4, bg_sfx_wav, final_mp4, bgm_volume=0.22):
    subprocess.run([
        "ffmpeg", "-y",
        "-i", video_mp4,
        "-i", bg_sfx_wav,
        "-filter_complex",
        f"[1:a]volume={bgm_volume}[bg];[0:a][bg]amix=inputs=2:duration=first:dropout_transition=2:normalize=0[aout]",
        "-map", "0:v", "-map", "[aout]",
        "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
        final_mp4
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
    return final_mp4


def run_shorts():
    script = generate_unique_script(mode="short")
    topic_id = script.get("topic_id", "viral_short")
    title = script.get("title", "Untold Ancient Mystery #shorts")
    description = script.get("description", f"{title}\n\n#history #mythology #shorts")
    tags = script.get("tags", ["history", "mythology", "animation", "shorts"])
    char_base = script.get("character_base", "")
    scenes = script.get("scenes", [])

    work_dir = os.path.join("build_short", topic_id)
    deliverables_dir = "output_deliverables"
    os.makedirs(work_dir, exist_ok=True)
    os.makedirs(deliverables_dir, exist_ok=True)

    animator = CartoonAnimator(width=1080, height=1920, fps=24)
    scene_clips = []
    beat_times = []
    elapsed = 0.0
    first_bg_img = None

    emotions_cycle = ["shocked", "secret", "explain"]

    for idx, scene in enumerate(scenes):
        narration = scene.get("narration", "")
        v_prompt = f"{char_base}. {scene.get('visual_prompt', narration)}"
        emotion = emotions_cycle[idx % len(emotions_cycle)]

        mp3_path = os.path.join(work_dir, f"scene_{idx}.mp3")
        mp4_path = os.path.join(work_dir, f"scene_{idx}.mp4")

        generate_voiceover(narration, mp3_path, is_long=False)
        bg_path, _ = generate_3d_visual(v_prompt, idx, prefix=f"short_{topic_id}", is_vertical=True)
        if first_bg_img is None:
            first_bg_img = bg_path

        animator.render_scene(
            mp3_path, narration, mp4_path,
            os.path.join(work_dir, f"s_{idx}"),
            emotion=emotion,
            bg_image_path=bg_path
        )

        dur = get_duration(mp4_path)
        if idx > 0:
            beat_times.append(elapsed)
        elapsed += dur
        scene_clips.append(mp4_path)

    raw_short = os.path.join(work_dir, "raw_short.mp4")
    bg_sfx_wav = os.path.join(work_dir, "short_bgm_sfx.wav")
    final_short = os.path.join(deliverables_dir, f"{topic_id}.mp4")
    thumb_jpg = os.path.join(deliverables_dir, f"{topic_id}_thumb.jpg")

    concat_videos(scene_clips, raw_short, work_dir)
    create_sound_design(elapsed + 0.5, beat_times, output_wav=bg_sfx_wav, upbeat=True)
    mix_voice_with_bgm_and_sfx(raw_short, bg_sfx_wav, final_short, bgm_volume=0.24)

    if first_bg_img:
        create_high_ctr_thumbnail(first_bg_img, script.get("thumbnail_text", "THE UNTOLD TRUTH"), thumb_jpg, is_vertical=True)

    upload_to_youtube(final_short, thumb_jpg, title, description, tags)
    save_used_topic(title)
    save_used_topic(topic_id)


if __name__ == "__main__":
    run_shorts()
