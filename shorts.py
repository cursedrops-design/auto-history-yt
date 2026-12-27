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

TOPICS_POOL = [
    {
        "id": "dancing_plague_1518",
        "topic": "The 1518 Dancing Plague POV",
        "hook": "I woke up in 1518 and my legs refused to stop dancing.",
        "beats": [
            "At first it felt like a joke in the summer heat.",
            "Then thirty neighbors joined me with bleeding feet.",
            "No music played, yet our muscles locked into overdrive.",
            "Doctors added drums to tire us out—and people collapsed."
        ],
    },
    {
        "id": "vault_1923",
        "topic": "The Sealed Brass Clock Under the 1923 Vault",
        "hook": "I broke a 1923 mason seal—and the clock inside was ticking backwards.",
        "beats": [
            "The architect burned the blueprints the night it closed.",
            "Every lock was welded from the outside.",
            "When the dust cleared, time itself looked reversed."
        ],
    },
    {
        "id": "antikythera_gear",
        "topic": "The 2000-Year-Old Bronze Machine",
        "hook": "I X-rayed a rusted sea lump and found gears centuries ahead of their time.",
        "beats": [
            "Divers thought it was scrap metal.",
            "Inside sat thirty interlocking bronze wheels.",
            "It tracked eclipses before mechanical clocks existed."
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


def clean_full_bleed_image(img_path: Path) -> None:
    tmp = img_path.with_suffix(".clean.png")
    cmd = [
        "ffmpeg", "-y", "-i", str(img_path),
        "-vf", "crop=iw*0.94:ih*0.94:iw*0.03:ih*0.02,scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920",
        "-frames:v", "1", str(tmp),
    ]
    subprocess.run(cmd, check=True)
    tmp.replace(img_path)


def make_fallback_poster(text: str, out_path: Path) -> None:
    safe_text = re.sub(r"[^A-Za-z0-9 .,!?-]", " ", text)[:48].strip()
    cmd = [
        "ffmpeg", "-y",
        "-f", "lavfi", "-i", "color=c=#090b10:s=1080x1920:d=1",
        "-vf", (
            "geq=r='clip(225*exp(-((X-540)^2+(Y-760)^2)/(2*430^2)),0,255)':"
            "g='clip(35*exp(-((X-540)^2+(Y-760)^2)/(2*430^2)),0,255)':"
            "b='clip(55*exp(-((X-540)^2+(Y-760)^2)/(2*430^2)),0,255)',"
            f"drawtext=text='{safe_text}':fontcolor=white:fontsize=58:"
            "x=(w-text_w)/2:y=(h-text_h)/2:box=1:boxcolor=black@0.75:boxborderw=24"
        ),
        "-frames:v", "1", str(out_path),
    ]
    subprocess.run(cmd, check=True)


def render_fast_cut_clip(img_path: Path, caption: str, out_mp4: Path, duration: float, zoom_dir: int = 1) -> None:
    frames = int(duration * 30)
    words = caption.upper().split()
    chunk = " ".join(words[:4]) if len(words) > 4 else caption.upper()
    safe_cap = re.sub(r"[^A-Z0-9 .,!?-]", " ", chunk)[:34].strip()
    zoom_expr = "min(zoom+0.003,1.25)" if zoom_dir > 0 else "if(lte(zoom,1.0),1.18,max(zoom-0.003,1.0))"
    cmd = [
        "ffmpeg", "-y",
        "-loop", "1", "-i", str(img_path),
        "-vf", (
            f"scale=1280:2280,zoompan=z='{zoom_expr}':"
            f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s=1080x1920:fps=30,"
            "eq=contrast=1.18:saturation=1.18,"
            f"drawtext=text='{safe_cap}':fontcolor=#FFE600:fontsize=64:"
            "box=1:boxcolor=black@0.78:boxborderw=18:x=(w-text_w)/2:y=h-420"
        ),
        "-t", str(duration), "-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", "30", str(out_mp4),
    ]
    subprocess.run(cmd, check=True)


def synthesize_voice(text: str, out_mp3: Path) -> None:
    voices = ["en-US-BrianMultilingualNeural", "en-US-AndrewMultilingualNeural"]
    for voice in voices:
        try:
            subprocess.run(
                ["edge-tts", "--voice", voice, "--rate=+8%", "--text", text, "--write-media", str(out_mp3)],
                check=True,
                timeout=45,
            )
            if out_mp3.exists() and out_mp3.stat().st_size > 500:
                return
        except Exception:
            continue
    from gtts import gTTS
    gTTS(text=text, lang="en").save(str(out_mp3))


def mix_voice_beats_and_sfx(voice_mp3: Path, out_wav: Path, duration: float, cut_count: int) -> None:
    step = max(duration / max(cut_count, 1), 1.5)
    sfx_filters = []
    sfx_labels = []
    for i in range(cut_count):
        t_ms = int(i * step * 1000)
        lbl = f"s{i}"
        freq = 58 if i == 0 else 190
        sfx_filters.append(
            f"anoisesrc=d=0.22:c=pink:amplitude=0.35,highpass=f=400,lowpass=f=1800,"
            f"afade=t=in:d=0.04,afade=t=out:d=0.14,adelay={t_ms}|{t_ms}[w{i}];"
            f"sine=frequency={freq}:d=0.28,afade=t=out:d=0.24,adelay={t_ms}|{t_ms}[b{i}];"
            f"[w{i}][b{i}]amix=inputs=2:normalize=0[{lbl}]"
        )
        sfx_labels.append(lbl)

    sfx_mix = "".join(f"[{l}]" for l in sfx_labels) + f"amix=inputs={len(sfx_labels)}:normalize=0,volume=0.45[sfx];"
    fc = (
        "[0:a]loudnorm=I=-16:TP=-1.5:LRA=11,asplit=2[vo][sc];"
        "[1:a]lowpass=f=115,volume=0.34[beat];"
        + "".join(sfx_filters) + ";"
        + sfx_mix
        + "[beat][sc]sidechaincompress=threshold=0.08:ratio=8:attack=15:release=240[ducked];"
        "[vo][ducked][sfx]amix=inputs=3:duration=first:weights=1.2 0.8 0.7[out]"
    )
    cmd = [
        "ffmpeg", "-y",
        "-i", str(voice_mp3),
        "-f", "lavfi", "-i", f"sine=frequency=52:duration={duration}",
        "-filter_complex", fc,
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
                    f"first-person POV dark cinematic 3D historical scene, dramatic rim light, ultra crisp, {line}",
                    img_file,
                    hf_token,
                )
                if ok:
                    try:
                        clean_full_bleed_image(img_file)
                    except Exception:
                        make_fallback_poster(line, img_file)
                else:
                    make_fallback_poster(line, img_file)
            if not clip_file.exists():
                dur = 3.0 if idx == 0 else 3.4
                render_fast_cut_clip(img_file, line, clip_file, duration=dur, zoom_dir=1 if idx % 2 == 0 else -1)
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
    total_dur = len(all_lines) * 3.5
    if not voice_mp3.exists():
        synthesize_voice(narration, voice_mp3)
    mix_voice_beats_and_sfx(voice_mp3, mix_wav, duration=total_dur, cut_count=len(all_lines))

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
    print(f"Building Reel-style Short: {chosen['topic']}")
    out = build_short(chosen)
    print(f"Saved: {out}")
