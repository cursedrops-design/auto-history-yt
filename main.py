import json
import os
import subprocess
from pathlib import Path
from urllib.request import Request, urlopen

from PIL import Image, ImageDraw, ImageFont

STATE_DIR = Path("build_long_state")
STATE_DIR.mkdir(exist_ok=True)
OUT_LONG = Path("out_documentary.mp4")
OUT_THUMB = Path("out_thumbnail.jpg")
OUT_TRAILER = Path("out_trailer_short.mp4")
OUT_CHAPTERS = Path("chapters.txt")

DOCUMENTARY = {
    "id": "doc_dancing_plague",
    "title": "The 1518 Dancing Plague: What Really Happened?",
    "thumb_headline": "THEY DANCED\nTO DEATH",
    "chapters": [
        {
            "name": "Cold Open",
            "duration": 10.0,
            "narration": "Imagine stepping into the street and losing control of your own body. In 1518, hundreds danced until exhaustion—and nobody could stop it.",
        },
        {
            "name": "Act I - The First Step",
            "duration": 12.0,
            "narration": "It began with a single woman in Strasbourg. Within days, dozens more joined her without music or rest.",
        },
        {
            "name": "Act II - The Fatal Cure",
            "duration": 12.0,
            "narration": "Authorities hired musicians and built stages thinking dancing out the fever would end it. Instead, collapses multiplied.",
        },
        {
            "name": "Act III - Theories & Clues",
            "duration": 12.0,
            "narration": "Mass psychogenic illness, ergot poisoning, and extreme famine stress all entered the debate.",
        },
        {
            "name": "Act IV - What Remains",
            "duration": 12.0,
            "narration": "Chroniclers left chilling notes, reminding us how fragile the human nervous system can be.",
        },
    ],
}


def fmt_timestamp(seconds: float) -> str:
    m, s = divmod(int(seconds), 60)
    return f"{m:02d}:{s:02d}"


def generate_hf_image(prompt: str, out_path: Path, hf_token: str | None) -> bool:
    if not hf_token:
        return False
    url = "https://router.huggingface.co/hf-inference/models/black-forest-labs/FLUX.1-schnell"
    req = Request(
        url,
        data=json.dumps({"inputs": prompt}).encode("utf-8"),
        headers={"Authorization": f"Bearer {hf_token}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(req, timeout=60) as resp:
            out_path.write_bytes(resp.read())
        return out_path.exists() and out_path.stat().st_size > 1000
    except Exception:
        return False


def make_fallback_frame(text: str, out_path: Path, size: str = "1920x1080") -> None:
    safe_text = text.replace(":", " ").replace("'", "")[:55]
    cmd = [
        "ffmpeg", "-y",
        "-f", "lavfi", "-i", f"color=c=#0a0c10:s={size}:d=1",
        "-vf", (
            "geq=r='clip(210*exp(-((X-960)^2+(Y-540)^2)/(2*520^2)),0,255)':"
            "g='clip(45*exp(-((X-960)^2+(Y-540)^2)/(2*520^2)),0,255)':"
            "b='clip(65*exp(-((X-960)^2+(Y-540)^2)/(2*520^2)),0,255)',"
            f"drawtext=text='{safe_text}':fontcolor=white:fontsize=56:"
            "x=(w-text_w)/2:y=(h-text_h)/2:box=1:boxcolor=black@0.7:boxborderw=24"
        ),
        "-frames:v", "1", str(out_path),
    ]
    subprocess.run(cmd, check=True)


def render_clip(img_path: Path, out_mp4: Path, duration: float) -> None:
    frames = int(duration * 30)
    cmd = [
        "ffmpeg", "-y",
        "-loop", "1", "-i", str(img_path),
        "-vf", (
            f"scale=2240:1260,zoompan=z='min(zoom+0.0012,1.15)':"
            f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s=1920x1080:fps=30,"
            "eq=contrast=1.14:saturation=1.14"
        ),
        "-t", str(duration), "-c:v", "libx264", "-pix_fmt", "yuv420p", str(out_mp4),
    ]
    subprocess.run(cmd, check=True)


def synthesize_voice(text: str, out_mp3: Path) -> None:
    voices = ["en-US-BrianMultilingualNeural", "en-US-AndrewMultilingualNeural"]
    for voice in voices:
        try:
            subprocess.run(
                ["edge-tts", "--voice", voice, "--text", text, "--write-media", str(out_mp3)],
                check=True,
            )
            if out_mp3.exists() and out_mp3.stat().st_size > 500:
                return
        except Exception:
            continue
    from gtts import gTTS
    gTTS(text=text, lang="en").save(str(out_mp3))


def make_thumbnail(bg_image: Path, headline: str, out_jpg: Path) -> None:
    img = Image.open(bg_image).convert("RGB").resize((1280, 720))
    draw = ImageDraw.Draw(img, "RGBA")
    draw.rectangle([0, 0, 1280, 720], fill=(8, 10, 15, 125))
    draw.rectangle([48, 48, 1232, 672], outline=(255, 215, 0, 230), width=6)
    try:
        font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 96)
    except Exception:
        font = ImageFont.load_default()
    draw.multiline_text((90, 225), headline, fill=(255, 225, 50), font=font, spacing=18)
    img.save(out_jpg, quality=93)


def build_documentary() -> None:
    hf_token = os.getenv("HF_TOKEN")
    clips = []
    chapter_lines = []
    current_sec = 0.0
    first_img = None

    for idx, ch in enumerate(DOCUMENTARY["chapters"]):
        img_file = STATE_DIR / f"ch_{idx}.png"
        clip_file = STATE_DIR / f"ch_{idx}.mp4"
        if not img_file.exists():
            ok = generate_hf_image(
                f"epic 3D cinematic documentary still, {ch['name']}, dramatic rim lighting",
                img_file,
                hf_token,
            )
            if not ok:
                make_fallback_frame(ch["name"], img_file)
        if first_img is None:
            first_img = img_file
        if not clip_file.exists():
            render_clip(img_file, clip_file, duration=ch["duration"])
        clips.append(clip_file)
        chapter_lines.append(f"{fmt_timestamp(current_sec)} {ch['name']}")
        current_sec += ch["duration"]

    OUT_CHAPTERS.write_text("\n".join(chapter_lines), encoding="utf-8")

    concat_txt = STATE_DIR / "concat.txt"
    concat_txt.write_text("\n".join(f"file '{p.resolve()}'" for p in clips), encoding="utf-8")
    raw_mp4 = STATE_DIR / "raw_doc.mp4"
    subprocess.run(
        ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(concat_txt), "-c", "copy", str(raw_mp4)],
        check=True,
    )

    full_text = " ".join(ch["narration"] for ch in DOCUMENTARY["chapters"])
    voice_mp3 = STATE_DIR / "doc_voice.mp3"
    mix_wav = STATE_DIR / "doc_mix.wav"
    if not voice_mp3.exists():
        synthesize_voice(full_text, voice_mp3)

    subprocess.run(
        [
            "ffmpeg", "-y",
            "-i", str(voice_mp3),
            "-f", "lavfi", "-i", f"sine=frequency=48:duration={current_sec}",
            "-filter_complex", (
                "[0:a]loudnorm=I=-16:TP=-1.5:LRA=11,asplit=2[vo][sc];"
                "[1:a]lowpass=f=110,volume=0.30[beat];"
                "[beat][sc]sidechaincompress=threshold=0.08:ratio=8:attack=20:release=260[ducked];"
                "[vo][ducked]amix=inputs=2:duration=first[out]"
            ),
            "-map", "[out]", "-c:a", "pcm_s16le", str(mix_wav),
        ],
        check=True,
    )

    subprocess.run(
        [
            "ffmpeg", "-y",
            "-i", str(raw_mp4), "-i", str(mix_wav),
            "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-shortest",
            str(OUT_LONG),
        ],
        check=True,
    )

    if first_img is not None:
        make_thumbnail(first_img, DOCUMENTARY["thumb_headline"], OUT_THUMB)

    subprocess.run(
        [
            "ffmpeg", "-y", "-i", str(OUT_LONG), "-t", "10",
            "-vf", "crop=ih*9/16:ih,scale=1080:1920",
            "-c:v", "libx264", "-c:a", "aac", str(OUT_TRAILER),
        ],
        check=True,
    )

    print("Done:", OUT_LONG, OUT_THUMB, OUT_TRAILER, OUT_CHAPTERS)


if __name__ == "__main__":
    build_documentary()
