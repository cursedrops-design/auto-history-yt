import hashlib
import json
import os
import re
import subprocess
from pathlib import Path
from urllib.request import Request, urlopen

STATE_DIR = Path("build_shorts_state")
STATE_DIR.mkdir(exist_ok=True)
TOPICS_FILE = Path("uploaded_topics.json")
OUT_MP4 = Path("out_short.mp4")

# Curated high-retention historical/mythological mysteries
TOPICS_POOL = [
    {
        "id": "vault_1923",
        "topic": "The Sealed Brass Clock Under the 1923 Vault",
        "hook": "Nobody was supposed to open what we found under the floor.",
        "beats": [
            "In 1923, a stone mason sealed a hidden room before vanishing.",
            "The blueprints were burned the very same night.",
            "When we finally broke the seal, a brass clock sat inside.",
            "And it was ticking backwards."
        ],
    },
    {
        "id": "bronze_collapse",
        "topic": "The Night Five Empires Vanished Together",
        "hook": "Five massive empires collapsed almost at the exact same moment.",
        "beats": [
            "Around 1177 BC, the greatest cities of the ancient world burned.",
            "Clay tablets found in the ashes ended mid-sentence.",
            "They begged for ships that never arrived.",
            "Even today, historians still argue who actually lit the match."
        ],
    },
    {
        "id": "antikythera_gear",
        "topic": "The 2000-Year-Old Computer Found Underwater",
        "hook": "Divers pulled a rusted lump of bronze from the sea floor.",
        "beats": [
            "For years, everyone thought it was just a broken statue.",
            "Then X-rays revealed thirty interlocking precision gears inside.",
            "It predicted eclipses centuries before the clock was even invented.",
            "And nobody found anything like it for another thousand years."
        ],
    },
]


def slugify_topic(text: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9\s]", "", text.lower()).strip()
    return hashlib.sha256(cleaned.encode("utf-8")).hexdigest()[:16]


def load_topics() -> dict:
    if TOPICS_FILE.exists():
        return json.loads(TOPICS_FILE.read_text(encoding="utf-8"))
    return {"hashes": [], "topics": []}


def is_duplicate_topic(topic: str) -> bool:
    data = load_topics()
    return slugify_topic(topic) in set(data.get("hashes", []))


def record_topic(topic: str) -> None:
    data = load_topics()
    h = slugify_topic(topic)
    if h not in data["hashes"]:
        data["hashes"].append(h)
        data["topics"].append(topic)
    TOPICS_FILE.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def save_checkpoint(job_id: str, step: str, payload: dict) -> None:
    cp_path = STATE_DIR / f"{job_id}.json"
    cp_path.write_text(json.dumps({"step": step, "payload": payload}, indent=2, ensure_ascii=False), encoding="utf-8")


def load_checkpoint(job_id: str) -> dict:
    cp_path = STATE_DIR / f"{job_id}.json"
    if cp_path.exists():
        return json.loads(cp_path.read_text(encoding="utf-8"))
    return {"step": "init", "payload": {}}


def pick_next_topic() -> dict:
    for item in TOPICS_POOL:
        if not is_duplicate_topic(item["topic"]):
            return item
    return TOPICS_POOL[0]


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


def make_fallback_poster(text: str, out_path: Path) -> None:
    safe_text = text.replace(":", " ").replace("'", "")[:55]
    cmd = [
        "ffmpeg", "-y",
        "-f", "lavfi", "-i", "color=c=#0b0d12:s=1080x1920:d=1",
        "-vf", (
            "geq=r='clip(220*exp(-((X-540)^2+(Y-760)^2)/(2*420^2)),0,255)':"
            "g='clip(45*exp(-((X-540)^2+(Y-760)^2)/(2*420^2)),0,255)':"
            "b='clip(65*exp(-((X-540)^2+(Y-760)^2)/(2*420^2)),0,255)',"
            f"drawtext=text='{safe_text}':fontcolor=white:fontsize=58:"
            "x=(w-text_w)/2:y=(h-text_h)/2:box=1:boxcolor=black@0.7:boxborderw=26"
        ),
        "-frames:v", "1", str(out_path),
    ]
    subprocess.run(cmd, check=True)


def render_ken_burns_clip(img_path: Path, caption: str, out_mp4: Path, duration: float = 4.2) -> None:
    frames = int(duration * 30)
    safe_cap = caption.replace(":", " ").replace("'", "")[:48]
    cmd = [
        "ffmpeg", "-y",
        "-loop", "1", "-i", str(img_path),
        "-vf", (
            f"scale=1280:2280,zoompan=z='min(zoom+0.0018,1.20)':"
            f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s=1080x1920:fps=30,"
            "eq=contrast=1.14:saturation=1.15,"
            f"drawtext=text='{safe_cap}':fontcolor=yellow:fontsize=54:"
            "x=(w-text_w)/2:y=h-380:box=1:boxcolor=black@0.72:boxborderw=18"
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


def mix_voice_and_subbass(voice_mp3: Path, out_wav: Path, duration: float) -> None:
    cmd = [
        "ffmpeg", "-y",
        "-i", str(voice_mp3),
        "-f", "lavfi", "-i", f"sine=frequency=52:duration={duration}",
        "-filter_complex", (
            "[0:a]loudnorm=I=-16:TP=-1.5:LRA=11,asplit=2[vo][sc];"
            "[1:a]lowpass=f=120,volume=0.35[beat];"
            "[beat][sc]sidechaincompress=threshold=0.08:ratio=8:attack=20:release=250[ducked];"
            "[vo][ducked]amix=inputs=2:duration=first[out]"
        ),
        "-map", "[out]", "-c:a", "pcm_s16le", str(out_wav),
    ]
    subprocess.run(cmd, check=True)


def build_short(item: dict) -> Path:
    job_id = item["id"]
    topic = item["topic"]
    hook = item["hook"]
    beats = item["beats"]
    cp = load_checkpoint(job_id)
    hf_token = os.getenv("HF_TOKEN")

    all_lines = [hook] + beats
    clip_paths = []

    if cp["step"] in ("init", "visuals"):
        for idx, line in enumerate(all_lines):
            img_file = STATE_DIR / f"{job_id}_b{idx}.png"
            clip_file = STATE_DIR / f"{job_id}_b{idx}.mp4"
            if not img_file.exists():
                ok = generate_hf_image(
                    f"cinematic dark 3D historical mystery, dramatic rim light, ultra detailed, {line}",
                    img_file,
                    hf_token,
                )
                if not ok:
                    make_fallback_poster(line, img_file)
            if not clip_file.exists():
                render_ken_burns_clip(img_file, line, clip_file, duration=4.0 if idx > 0 else 3.2)
            clip_paths.append(clip_file)
        save_checkpoint(job_id, "visuals", {"clips": [str(p) for p in clip_paths]})
    else:
        clip_paths = [Path(p) for p in cp["payload"]["clips"]]

    concat_txt = STATE_DIR / f"{job_id}_concat.txt"
    concat_txt.write_text("\n".join(f"file '{p.resolve()}'" for p in clip_paths), encoding="utf-8")
    raw_video = STATE_DIR / f"{job_id}_raw.mp4"
    subprocess.run(
        ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(concat_txt), "-c", "copy", str(raw_video)],
        check=True,
    )

    narration = " ".join(all_lines)
    voice_mp3 = STATE_DIR / f"{job_id}_voice.mp3"
    mix_wav = STATE_DIR / f"{job_id}_mix.wav"
    if not voice_mp3.exists():
        synthesize_voice(narration, voice_mp3)
    mix_voice_and_subbass(voice_mp3, mix_wav, duration=len(all_lines) * 4.5)

    subprocess.run(
        [
            "ffmpeg", "-y",
            "-i", str(raw_video), "-i", str(mix_wav),
            "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-shortest",
            str(OUT_MP4),
        ],
        check=True,
    )
    save_checkpoint(job_id, "done", {"output": str(OUT_MP4)})
    record_topic(topic)
    return OUT_MP4


if __name__ == "__main__":
    chosen = pick_next_topic()
    print(f"Building Short: {chosen['topic']}")
    out = build_short(chosen)
    print(f"Saved: {out}")
