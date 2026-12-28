import os
import json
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
    if res.returncode != 0:
        raise RuntimeError(f"ffprobe failed on {media_path}: {res.stderr}")
    return float(res.stdout.strip() or 0.0)


def format_timestamp(seconds):
    mins = int(seconds // 60)
    secs = int(seconds % 60)
    return f"{mins:02d}:{secs:02d}"


def mix_voice_with_bgm_and_sfx(video_mp4, bg_sfx_wav, final_mp4, bgm_volume=0.18):
    res = subprocess.run([
        "ffmpeg", "-y",
        "-i", video_mp4,
        "-i", bg_sfx_wav,
        "-filter_complex",
        f"[1:a]volume={bgm_volume}[bg];[0:a][bg]amix=inputs=2:duration=first:dropout_transition=2:normalize=0[aout]",
        "-map", "0:v", "-map", "[aout]",
        "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
        final_mp4
    ], capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"FFmpeg BGM mix failed for {final_mp4}:\n{res.stderr}")
    return final_mp4


def run_series_episode():
    """
    Standalone Series Pipeline:
    Generates ONE 45-60 minute episode by rendering `SERIES_BLOCKS` (~5 blocks x ~10-12 min each)
    inside `build_series/` and auto-stitching them into a single uploadable episode MP4.
    NO burned-in captions on video.
    """
    ep_num = int(os.environ.get("SERIES_EPISODE", "1"))
    series_slug = os.environ.get("SERIES_SLUG", "hourglass_series")
    num_blocks = int(os.environ.get("SERIES_BLOCKS", "5"))  # 5 x ~10m ~= 50 min episode

    episode_id = f"{series_slug}_ep{ep_num:02d}"
    work_dir = os.path.join("build_series", episode_id)
    deliverables_dir = "output_deliverables"
    os.makedirs(work_dir, exist_ok=True)
    os.makedirs(deliverables_dir, exist_ok=True)

    animator = CartoonAnimator(width=1920, height=1080, fps=24)
    block_clips = []
    chapter_lines = ["Chapters:"]
    total_elapsed = 0.0
    first_bg_img = None
    ep_title = f"TS - Hourglass Series — Episode {ep_num}"
    ep_desc = ""
    ep_tags = ["documentary", "history", "mythology", "series", "animation"]

    for b in range(1, num_blocks + 1):
        print(f"[Series EP {ep_num}] Generating Block {b}/{num_blocks}...")
        script = generate_unique_script(mode="long")
        if b == 1:
            ep_title = f"{script.get('title', 'Ancient Mystery')} | Episode {ep_num}"[:95]
            ep_desc = str(script.get("description", ep_title))
            ep_tags = script.get("tags", ep_tags)

        scenes = script.get("scenes", [])
        if not scenes:
            continue

        block_dir = os.path.join(work_dir, f"block_{b:02d}")
        os.makedirs(block_dir, exist_ok=True)
        chapter_lines.append(f"{format_timestamp(total_elapsed)} - Chapter {b}")

        full_text = " ".join([str(s.get("narration", "")) for s in scenes])
        locked_char_id = animator.resolve_character_id(script_text=full_text)
        scene_clips = []
        beat_times = []
        b_elapsed = 0.0

        for idx, scene in enumerate(scenes):
            raw_act = scene.get("act", f"Part {idx + 1}")
            act_label = str(raw_act).strip() if raw_act is not None else f"Part {idx + 1}"
            act_low = act_label.lower()
            narration = str(scene.get("narration", ""))
            v_prompt = str(scene.get("visual_prompt", narration))
            emotion = (
                "shocked"
                if ("open" in act_low or "3" in act_low)
                else ("secret" if "2" in act_low else "explain")
            )

            mp3_path = os.path.join(block_dir, f"scene_{idx}.mp3")
            mp4_path = os.path.join(block_dir, f"scene_{idx}.mp4")

            generate_voiceover(narration, mp3_path, is_long=True)
            bg_path, _ = generate_3d_visual(v_prompt, idx, prefix=f"ser_ep{ep_num}_b{b}", is_vertical=False)
            if first_bg_img is None:
                first_bg_img = bg_path

            animator.render_scene(
                mp3_path, narration, mp4_path,
                os.path.join(block_dir, f"s_{idx}"),
                emotion=emotion,
                bg_image_path=bg_path,
                caption_text=None,
                character_id=locked_char_id,
                show_captions=False,
            )
            dur = get_duration(mp4_path)
            if idx > 0:
                beat_times.append(b_elapsed)
            b_elapsed += dur
            scene_clips.append(mp4_path)

        raw_block = os.path.join(block_dir, "raw_block.mp4")
        bg_wav = os.path.join(block_dir, "block_bgm.wav")
        final_block = os.path.join(block_dir, f"block_{b:02d}_final.mp4")
        concat_videos(scene_clips, raw_block, block_dir)
        create_sound_design(b_elapsed + 0.5, beat_times, output_wav=bg_wav, upbeat=False)
        mix_voice_with_bgm_and_sfx(raw_block, bg_wav, final_block, bgm_volume=0.18)

        block_clips.append(final_block)
        total_elapsed += b_elapsed
        save_used_topic(script.get("topic_id", f"{episode_id}_b{b}"))

    final_ep = os.path.join(deliverables_dir, f"{episode_id}_FULL_EPISODE.mp4")
    poster_jpg = os.path.join(deliverables_dir, f"{episode_id}_POSTER.jpg")
    concat_videos(block_clips, final_ep, work_dir)

    if first_bg_img:
        create_high_ctr_thumbnail(first_bg_img, f"EPISODE {ep_num}", poster_jpg, is_vertical=False)

    full_desc = (
        f"{ep_desc}\n\n"
        + "\n".join(chapter_lines)
        + f"\n\nEpisode {ep_num} ({format_timestamp(total_elapsed)})\n#history #mythology #series #documentary"
    )
    if os.environ.get("UPLOAD_EPISODE", "1").strip() == "1":
        upload_to_youtube(final_ep, poster_jpg, ep_title, full_desc, ep_tags)
    print(f"[Series] Done: {final_ep} ({total_elapsed / 60:.1f} min)")


if __name__ == "__main__":
    run_series_episode()
