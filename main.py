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
    strip_shorts_metadata,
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

def mix_voice_with_bgm_and_sfx(video_mp4, bg_sfx_wav, final_mp4, bgm_volume=0.20):
    """
    Professional sidechain-ducked mix:
    BGM automatically dips when the narrator speaks, and swells cleanly in pauses.
    """
    fc = (
        f"[1:a]volume={bgm_volume}[bg];"
        f"[bg][0:a]sidechaincompress=threshold=0.03:ratio=6:attack=40:release=320[bgduck];"
        f"[0:a][bgduck]amix=inputs=2:duration=first:dropout_transition=2:normalize=0[aout]"
    )
    res = subprocess.run([
        "ffmpeg", "-y",
        "-i", video_mp4,
        "-i", bg_sfx_wav,
        "-filter_complex", fc,
        "-map", "0:v", "-map", "[aout]",
        "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
        final_mp4
    ], capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"FFmpeg BGM mix failed for {final_mp4}:\n{res.stderr}")
    return final_mp4

def _resolve_act_label_and_emotion(scene, idx):
    raw_act = scene.get("act", f"Part {idx + 1}")
    act_label = str(raw_act).strip() if raw_act is not None else f"Part {idx + 1}"
    if act_label.isdigit():
        act_label = f"Act {act_label}"
    act_low = act_label.lower()
    emotion = (
        "shocked"
        if ("open" in act_low or "3" in act_low)
        else ("secret" if "2" in act_low else "explain")
    )
    return act_label, emotion

def run_long_documentary():
    min_duration_sec = int(os.environ.get("MIN_LONG_DURATION_SEC", "480"))  # 8 min default hard guard
    script = generate_unique_script(mode="long")
    topic_id = str(script.get("topic_id", "history_documentary"))
    title = strip_shorts_metadata(str(script.get("title", "The Untold Ancient Mystery")))
    base_desc = strip_shorts_metadata(str(script.get("description", title)))
    tags = [t for t in script.get("tags", ["documentary", "history", "animation", "mystery"]) if "short" not in str(t).lower()]
    scenes = script.get("scenes", [])

    if not scenes:
        raise ValueError("generate_unique_script returned 0 scenes!")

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
        act_label, emotion = _resolve_act_label_and_emotion(scene, idx)
        narration = str(scene.get("narration", ""))
        v_prompt = str(scene.get("visual_prompt", narration))

        if act_label not in seen_acts:
            seen_acts.add(act_label)
            timestamps_lines.append(f"{format_timestamp(elapsed)} - {act_label}")

        mp3_path = os.path.join(work_dir, f"scene_{idx}.mp3")
        mp4_path = os.path.join(work_dir, f"scene_{idx}.mp4")

        print(f"[Long] Scene {idx + 1}/{len(scenes)}: generating voiceover...")
        generate_voiceover(narration, mp3_path, is_long=True)
        if not os.path.exists(mp3_path) or os.path.getsize(mp3_path) < 500:
            raise RuntimeError(f"Voiceover missing or empty for scene {idx}: {mp3_path}")

        print(f"[Long] Scene {idx + 1}/{len(scenes)}: generating Zero-AI vector scene...")
        bg_path, _ = generate_3d_visual(v_prompt, idx, prefix=f"doc_{topic_id}", is_vertical=False)
        if first_bg_img is None:
            first_bg_img = bg_path

        print(f"[Long] Scene {idx + 1}/{len(scenes)}: rendering clean documentary frame...")
        animator.render_scene(
            mp3_path, narration, mp4_path,
            os.path.join(work_dir, f"d_{idx}"),
            emotion=emotion,
            bg_image_path=bg_path,
            caption_text=None,
            character_id=None,
            show_captions=False,
            show_character=False,
        )

        dur = get_duration(mp4_path)
        print(f"[Long] Scene {idx + 1} done ({dur:.2f}s)")
        if idx > 0:
            beat_times.append(elapsed)
        elapsed += dur
        scene_clips.append(mp4_path)

    raw_doc = os.path.join(work_dir, "raw_doc.mp4")
    bg_sfx_wav = os.path.join(work_dir, "doc_bgm_sfx.wav")
    final_doc = os.path.join(deliverables_dir, f"{topic_id}_FULL.mp4")
    poster_jpg = os.path.join(deliverables_dir, f"{topic_id}_POSTER.jpg")

    print("[Long] Concatenating scenes...")
    concat_videos(scene_clips, raw_doc, work_dir)
    print("[Long] Creating ambient pad + soft SFX track...")
    create_sound_design(elapsed + 0.5, beat_times, output_wav=bg_sfx_wav, upbeat=False)
    print("[Long] Mixing voiceover with sidechain-ducked BGM/SFX...")
    mix_voice_with_bgm_and_sfx(raw_doc, bg_sfx_wav, final_doc, bgm_volume=0.22)

    final_dur = get_duration(final_doc)
    print(f"[Long] Final duration: {final_dur:.1f}s ({final_dur/60:.2f} min)")
    if final_dur < min_duration_sec:
        raise RuntimeError(
            f"ABORTING UPLOAD: Output is only {final_dur:.1f}s (minimum required: {min_duration_sec}s). "
            f"File saved locally at {final_doc} for inspection."
        )

    if first_bg_img:
        create_high_ctr_thumbnail(first_bg_img, script.get("thumbnail_text", "THE HIDDEN TRUTH"), poster_jpg, is_vertical=False)

    full_description = (
        f"{base_desc}\n\n"
        + "\n".join(timestamps_lines)
        + "\n\n#documentary #history #animation #ancientmysteries"
    )

    print(f"[Long] Uploading clean long-form video: {title}")
    upload_to_youtube(final_doc, poster_jpg, title, full_description, tags)
    save_used_topic(title)
    save_used_topic(topic_id)

if __name__ == "__main__":
    run_long_documentary()
