import subprocess
from pathlib import Path
from src.utils.file_manager import ensure_parent

def render_clean_short(background_img: Path, audio_path: Path, output_mp4: Path, duration_sec: float | None = None) -> Path:
    """
    Renders a 9:16 (1080x1920) vertical video with ZERO on-screen captions
    and smooth Ken Burns slow zoom.
    """
    ensure_parent(output_mp4)
    cmd = [
        "ffmpeg", "-y",
        "-loop", "1", "-i", str(background_img),
        "-i", str(audio_path),
        "-vf", "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,zoompan=z='min(zoom+0.0005,1.12)':d=1:s=1080x1920",
        "-c:v", "libx264", "-tune", "stillimage", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k",
        "-shortest",
    ]
    if duration_sec:
        cmd.extend(["-t", str(duration_sec)])
    cmd.append(str(output_mp4))
    subprocess.run(cmd, check=True)
    return output_mp4

def concat_chapters_lossless(chapter_paths: list[Path], output_mp4: Path) -> Path:
    """Concatenates 15-18 rendered chapters into a 2-3 hour documentary without re-encoding."""
    ensure_parent(output_mp4)
    list_file = output_mp4.with_suffix(".txt")
    list_file.write_text("
".join(f"file '{p.resolve()}'" for p in chapter_paths), encoding="utf-8")
    subprocess.run(
        ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(list_file), "-c", "copy", str(output_mp4)],
        check=True,
    )
    list_file.unlink(missing_ok=True)
    return output_mp4
