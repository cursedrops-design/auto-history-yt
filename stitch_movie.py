import os
import sys
import json
import glob
import subprocess


def stitch_movie(deliverables_dir="output_deliverables", out_name="TS_HOURGLASS_FULL_MOVIE_3HR.mp4"):
    manifest_path = os.path.join(deliverables_dir, "movie_manifest.json")
    parts = []

    if os.path.exists(manifest_path):
        with open(manifest_path, "r", encoding="utf-8") as f:
            entries = json.load(f)
        entries.sort(key=lambda x: x.get("part", 0))
        for e in entries:
            p = os.path.join(deliverables_dir, e["file"])
            if os.path.exists(p):
                parts.append(p)

    if not parts:
        parts = sorted(glob.glob(os.path.join(deliverables_dir, "*_part_*_of_*.mp4")))

    if not parts:
        raise FileNotFoundError(f"No part MP4 files found in {deliverables_dir}")

    list_file = os.path.join(deliverables_dir, "movie_concat_list.txt")
    with open(list_file, "w", encoding="utf-8") as f:
        for p in parts:
            f.write(f"file '{os.path.abspath(p)}'\n")

    out_path = os.path.join(deliverables_dir, out_name)
    print(f"[Stitch] Merging {len(parts)} parts into {out_path}...")

    res = subprocess.run([
        "ffmpeg", "-y", "-f", "concat", "-safe", "0",
        "-i", list_file, "-c", "copy", out_path
    ], capture_output=True, text=True)

    if res.returncode != 0:
        print("[Stitch] Stream copy failed, re-encoding with H.264/AAC...")
        res2 = subprocess.run([
            "ffmpeg", "-y", "-f", "concat", "-safe", "0",
            "-i", list_file,
            "-c:v", "libx264", "-crf", "21", "-pix_fmt", "yuv420p", "-preset", "medium",
            "-c:a", "aac", "-b:a", "192k",
            out_path
        ], capture_output=True, text=True)
        if res2.returncode != 0:
            raise RuntimeError(f"FFmpeg stitch failed:\n{res2.stderr}")

    print(f"[Stitch] Done: {out_path} ({os.path.getsize(out_path)} bytes)")
    return out_path


if __name__ == "__main__":
    d = sys.argv[1] if len(sys.argv) > 1 else "output_deliverables"
    n = sys.argv[2] if len(sys.argv) > 2 else "TS_HOURGLASS_FULL_MOVIE_3HR.mp4"
    stitch_movie(d, n)
