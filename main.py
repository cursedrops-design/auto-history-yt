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


def format_timestamp(seconds):
    mins = int(seconds // 60)
    secs = int(seconds % 60)
    return f"{mins:02d}:{secs:02d}"


def mix_voice_with_bgm_and_sfx(video_mp4, bg_sfx_wav, final_mp4, bgm_volume=0.18):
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


def run_long_documentary():
    script = generate_unique_script(mode="long")
    topic_id = script.get("topic_id", "history_documentary")
    title = script.get("title", "The Untold Ancient Mystery")
    base_desc = script.get("description", title)
    tags = script.get("tags", ["documentary", "history", "animation", "mystery"])
    scenes = script.get("scenes", [])

    work_dir = os.path.join("build_long", topic_id)
    deliverables_dir = "output_deliverables"
    os.makedirs(work_dir, exist_ok=True)
    os.makedirs(deliverables_dir, exist_ok=True)

    animator = CartoonAnimator(width=1920, height=1080, fps=24)
    scene_clips = []
    beat_times = []
    timestamps_lines = ["Chapters:"]
    seen_acts = set()
    elapsed = 0.0
    first_bg_img = None

    for idx, scene in enumerate(scenes):
        act_name = scene.get("act", f"Part {idx + 1}")
        narration = scene.get("narration", "")
        v_prompt = scene.get("visual_prompt", narration)
        emotion = "shocked" if "Open" in act_name or "3" in act_name else ("secret" if "2" in act_name else "explain")

        if act_name not in seen_acts:
            seen_acts.add(act_name)
            timestamps_lines.append(f"{format_timestamp(elapsed)} - {act_name}")

        mp3_path = os.path.join(work_dir, f"scene_{idx}.mp3")
        mp4_path = os.path.join(work_dir, f"scene_{idx}.mp4")

        generate_voiceover(narration, mp3_path, is_long=True)
        bg_path, _ = generate_3d_visual(v_prompt, idx, prefix=f"doc_{topic_id}", is_vertical=False)
        if first_bg_img is None:
            first_bg_img = bg_path

        animator.render_scene(
            mp3_path, narration, mp4_path,
            os.path.join(work_dir, f"d_{idx}"),
            emotion=emotion,
            bg_image_path=bg_path
        )

        dur = get_duration(mp4_path)
        if idx > 0:
            beat_times.append(elapsed)
        elapsed += dur
        scene_clips.append(mp4_path)

    raw_doc = os.path.join(work_dir, "raw_doc.mp4")
    bg_sfx_wav = os.path.join(work_dir, "doc_bgm_sfx.wav")
    final_doc = os.path.join(deliverables_dir, f"{topic_id}_FULL.mp4")
    poster_jpg = os.path.join(deliverables_dir, f"{topic_id}_POSTER.jpg")

    concat_videos(scene_clips, raw_doc, work_dir)
    create_sound_design(elapsed + 0.5, beat_times, output_wav=bg_sfx_wav, upbeat=False)
    mix_voice_with_bgm_and_sfx(raw_doc, bg_sfx_wav, final_doc, bgm_volume=0.18)

    if first_bg_img:
        create_high_ctr_thumbnail(first_bg_img, script.get("thumbnail_text", "THE HIDDEN TRUTH"), poster_jpg, is_vertical=False)

    full_description = (
        f"{base_desc}\n\n"
        + "\n".join(timestamps_lines)
        + "\n\n#documentary #history #animation #ancientmysteries"
    )

    upload_to_youtube(final_doc, poster_jpg, title, full_description, tags)
    save_used_topic(title)
    save_used_topic(topic_id)


if __name__ == "__main__":
    run_long_documentary()
