"""Deterministic one-chapter media smoke test using the bundled fallback art pack."""
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ASSET_DIR = ROOT / "assets" / "historical_fallback"
OUTPUT = ROOT / "output.mp4"


def run(command):
    subprocess.run(command, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


def main():
    converter = shutil.which("rsvg-convert")
    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    if not converter or not ffmpeg or not ffprobe:
        raise SystemExit("Smoke test requires rsvg-convert, ffmpeg and ffprobe.")
    names = ["historic_atlas.svg", "maritime_expedition.svg", "archive_artifact.svg"]
    with tempfile.TemporaryDirectory(prefix="history-smoke-") as temp_dir:
        temp = Path(temp_dir)
        segments = []
        for index, name in enumerate(names, start=1):
            source = ASSET_DIR / name
            if not source.is_file():
                raise SystemExit(f"Bundled smoke asset missing: {source}")
            frame = temp / f"frame_{index}.png"
            segment = temp / f"segment_{index}.mp4"
            run([converter, "-w", "1920", "-h", "1080", "-o", str(frame), str(source)])
            run([
                ffmpeg, "-y", "-loop", "1", "-framerate", "24", "-i", str(frame),
                "-f", "lavfi", "-i", f"sine=frequency={390 + index * 70}:sample_rate=44100",
                "-t", "2.5", "-vf", "format=yuv420p", "-r", "24",
                "-c:v", "libx264", "-preset", "ultrafast", "-crf", "28",
                "-c:a", "aac", "-b:a", "96k", "-shortest", str(segment),
            ])
            segments.append(segment)
        concat = temp / "concat.txt"
        concat.write_text("".join(f"file '{p.as_posix()}'\n" for p in segments), encoding="utf-8")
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
        "## One-chapter media smoke test\n"
        f"- Result: PASS\n- Output: output.mp4\n- Size: {size:,} bytes\n"
        f"- Video: {stream['width']}x{stream['height']} at {stream.get('avg_frame_rate')}\n"
        f"- Decoded frame count: **{frames:,}**\n"
        "- Scope: three bundled illustrative visual segments concatenated and audio-muxed; "
        "this validates local rendering/encoding, not live AI-provider or YouTube OAuth availability.\n"
    )
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as handle:
            handle.write(summary)
    print(summary)


if __name__ == "__main__":
    main()
