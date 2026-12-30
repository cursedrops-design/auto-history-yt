"""One-chapter visual/audio smoke test through the production visual renderer."""
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import visual_engine

ROOT = Path(__file__).resolve().parent
OUTPUT = ROOT / "output.mp4"


def run(command):
    subprocess.run(command, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


def main():
    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    if not ffmpeg or not ffprobe or not shutil.which("rsvg-convert"):
        raise SystemExit("Smoke test requires FFmpeg, ffprobe and librsvg2-bin.")
    # CI deliberately forces the same bundled fallback used when all remote
    # archives return 0/429, then runs the actual production visual renderer.
    visual_engine.fetch_free_historical_image = lambda *args, **kwargs: None
    scenes = [
        ("Antikythera mechanism artifact", "archive_artifact"),
        ("Bronze age ancient city ruins", "ancient_city"),
        ("Sea peoples maritime expedition", "maritime_expedition"),
    ]
    with tempfile.TemporaryDirectory(prefix="history-smoke-") as temp_dir:
        temp = Path(temp_dir)
        segments = []
        for index, (prompt, label) in enumerate(scenes, start=1):
            visual = temp / f"visual_{index}.mp4"
            muxed = temp / f"segment_{index}.mp4"
            rendered = visual_engine.generate_25d_parallax_vfx(prompt, 2.5, str(visual))
            if not rendered or not visual_engine.is_valid_video(rendered):
                raise SystemExit(f"Production visual renderer failed local fallback scene: {label}")
            run([
                ffmpeg, "-y", "-i", str(visual),
                "-f", "lavfi", "-i", f"sine=frequency={390 + index * 70}:sample_rate=44100",
                "-t", "2.5", "-map", "0:v:0", "-map", "1:a:0",
                "-c:v", "copy", "-c:a", "aac", "-b:a", "96k", "-shortest", str(muxed),
            ])
            segments.append(muxed)
        concat = temp / "concat.txt"
        concat.write_text("".join(f"file '{p.as_posix()}'\\n" for p in segments), encoding="utf-8")
        if OUTPUT.exists():
            OUTPUT.unlink()
        run([ffmpeg, "-y", "-f", "concat", "-safe", "0", "-i", str(concat), "-c", "copy", str(OUTPUT)])

    if not OUTPUT.is_file() or OUTPUT.stat().st_size <= 0:
        raise SystemExit("Smoke test failed: output.mp4 is missing or empty.")
    probe = subprocess.check_output([
        ffprobe, "-v", "error", "-count_frames", "-select_streams", "v:0",
        "-show_entries", "stream=nb_read_frames,width,height,avg_frame_rate",
        "-of", "json", str(OUTPUT),
    ], text=True)
    stream = json.loads(probe)["streams"][0]
    frames = int(stream.get("nb_read_frames") or 0)
    if frames <= 0 or int(stream.get("width") or 0) != 1920 or int(stream.get("height") or 0) != 1080:
        raise SystemExit(f"Smoke test failed: invalid frame proof: {stream}")
    size = OUTPUT.stat().st_size
    summary = (
        "## One-chapter production-renderer smoke test\\n"
        f"- Result: PASS\\n- Output: output.mp4\\n- Size: {size:,} bytes\\n"
        f"- Video: {stream['width']}x{stream['height']} at {stream.get('avg_frame_rate')}\\n"
        f"- Decoded frame count: **{frames:,}**\\n"
        "- Scope: three chapter visual segments rendered through visual_engine's bundled offline fallback, "
        "audio-muxed and concatenated. AI-provider/TTS/YouTube OAuth are not exercised by this CI smoke.\\n"
    )
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as handle:
            handle.write(summary)
    print(summary)


if __name__ == "__main__":
    main()
