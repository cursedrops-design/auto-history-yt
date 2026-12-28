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


def run_movie_chunk():
    """
    Standalone Full Movie Pipeline (2.5-3 hours total):
    Generates ONE internal chunk (~10 min) inside `build_movie/`.
    Run 15-18 chunks in parallel via GitHub Actions matrix, then merge them
    with `stitch_movie.py` into a single 2.5-3h movie MP4.
    NO burned-in captions on video.
    """
    chunk_num = int(os.environ.get("MOVIE_CHUNK", "1"))
    total_chunks = int(os.environ.get("MOVIE_TOTAL_CHUNKS", "16"))
    movie_slug = os.environ.get("MOVIE_SLUG", "hourglass_full_movie")

    chunk_id = f"{movie_slug}_part_{chunk_num:02d}_of_{total_chunks:02d}"
    work_dir = os.path.join("build_movie", chunk_id)
    deliverables_dir = "output_deliverables"
    os.makedirs(work_dir, exist_ok=True)
    os.makedirs(deliverables_dir, exist_ok=True)

    script = generate_unique_script(mode="long")
    scenes = script.get("scenes", [])
    if not scenes:
        raise ValueError("generate_unique_script returned 0 scenes!")

    animator = CartoonAnimator(width=1920, height=1080, fps=24)
    full_text = " ".join([str(s.get("narration", "")) for s in scenes])
    locked_char_id = animator.resolve_character_id(script_text=full_text)

    scene_clips = []
    beat_times = []
    elapsed = 0.0
    first_bg_img = None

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

        mp3_path = os.path.join(work_dir, f"scene_{idx}.mp3")
        mp4_path = os.path.join(work_dir, f"scene_{idx}.mp4")

        generate_voiceover(narration, mp3_path, is_long=True)
        bg_path, _ = generate_3d_visual(v_prompt, idx, prefix=f"mov_c{chunk_num}", is_vertical=False)
        if first_bg_img is None:
            first_bg_img = bg_path

        animator.render_scene(
            mp3_path, narration, mp4_path,
            os.path.join(work_dir, f"m_{idx}"),
            emotion=emotion,
            bg_image_path=bg_path,
            caption_text=None,
            character_id=locked_char_id,
            show_captions=False,
        )
        dur = get_duration(mp4_path)
        if idx > 0:
            beat_times.append(elapsed)
        elapsed += dur
        scene_clips.append(mp4_path)

    raw_chunk = os.path.join(work_dir, "raw_chunk.mp4")
    bg_wav = os.path.join(work_dir, "chunk_bgm.wav")
    final_chunk = os.path.join(deliverables_dir, f"{chunk_id}.mp4")
    concat_videos(scene_clips, raw_chunk, work_dir)
    create_sound_design(elapsed + 0.5, beat_times, output_wav=bg_wav, upbeat=False)
    mix_voice_with_bgm_and_sfx(raw_chunk, bg_wav, final_chunk, bgm_volume=0.18)

    manifest_path = os.path.join(deliverables_dir, "movie_manifest.json")
    manifest = [{
        "part": chunk_num,
        "total_parts": total_chunks,
        "file": os.path.basename(final_chunk),
        "duration_sec": round(elapsed, 2),
        "title": str(script.get("title", chunk_id)),
    }]
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)

    save_used_topic(script.get("topic_id", chunk_id))
    print(f"[Movie Chunk {chunk_num}/{total_chunks}] Saved: {final_chunk} ({elapsed / 60:.1f} min)")


if __name__ == "__main__":
    run_movie_chunk()
