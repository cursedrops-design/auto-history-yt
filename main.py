import os
import json
import time
import asyncio
import subprocess
import edge_tts
from google import genai
from google.genai import types
from visual_engine import (
    render_map_animation,
    fetch_wikimedia_broll,
    generate_25d_parallax_vfx,
    generate_ai_motion_clip,
    render_guaranteed_procedural_scene,
    is_valid_video,
)
from youtube_manager import upload_and_schedule_movie, get_recent_video_performance
from learning_engine import load_learning_history, build_learning_brief, append_learning_run

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")
client = genai.Client(api_key=GEMINI_API_KEY)

TOTAL_CHAPTERS = 24  # Single continuous 2.5-to-3-hour movie run
WORK_DIR = "build_cache"
os.makedirs(WORK_DIR, exist_ok=True)


def load_used_topics():
    if os.path.exists("used_topics.json"):
        try:
            with open("used_topics.json", "r", encoding="utf-8") as f:
                return json.load(f).get("used_topics", [])
        except Exception:
            pass
    return []


def save_used_topic(topic):
    used = load_used_topics()
    if topic not in used:
        used.append(topic)
    with open("used_topics.json", "w", encoding="utf-8") as f:
        json.dump({"used_topics": used}, f, indent=2)


def parse_json_response(raw_text):
    text = str(raw_text or "").strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.startswith("json"):
            text = text[4:].strip()
    return json.loads(text)


def call_groq_json(prompt):
    """Free-tier Groq text fallback. Requires GROQ_API_KEY in the environment."""
    api_key = os.environ.get("GROQ_API_KEY")
    if not api_key:
        raise RuntimeError(
            "Gemini is unavailable and GROQ_API_KEY is not configured. "
            "Add GROQ_API_KEY to GitHub Actions secrets to enable text fallback."
        )

    import requests

    model = os.environ.get("GROQ_MODEL", "openai/gpt-oss-120b")
    messages = [
        {
            "role": "system",
            "content": "Return only valid JSON. Do not include markdown fences or commentary.",
        },
        {"role": "user", "content": prompt},
    ]
    base_payload = {"model": model, "messages": messages}
    # Try JSON mode first, then a plain-chat compatibility request. The latter
    # still requests JSON in the system prompt and avoids model/endpoint-specific
    # optional-parameter rejections.
    request_variants = [
        {**base_payload, "response_format": {"type": "json_object"}, "temperature": 0.7},
        base_payload,
    ]
    errors = []
    for attempt, request_payload in enumerate(request_variants, start=1):
        try:
            response = requests.post(
                "https://api.groq.com/openai/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
                json=request_payload,
                timeout=120,
            )
            if not response.ok:
                detail = (response.text or response.reason or "No error body")[:2000]
                raise RuntimeError(f"Groq HTTP {response.status_code}: {detail}")
            payload = response.json()
            content = payload["choices"][0]["message"]["content"]
            result = parse_json_response(content)
            print(
                f"[AI Fallback] Groq model {model} generated valid JSON "
                f"(request variant {attempt})."
            )
            return result
        except Exception as exc:
            errors.append(f"variant {attempt}: {type(exc).__name__}: {exc}")
            print(f"[AI Fallback] Groq request variant {attempt}/2 failed: {errors[-1]}")
    raise RuntimeError("All Groq request variants failed. " + " | ".join(errors))


def call_gemini_json_with_retry(prompt, max_retries=3):
    last_error = None
    for attempt in range(max_retries):
        try:
            res = client.models.generate_content(
                model=GEMINI_MODEL,
                contents=prompt,
                config=types.GenerateContentConfig(response_mime_type="application/json"),
            )
            return parse_json_response(res.text)
        except Exception as e:
            last_error = e
            if attempt + 1 < max_retries:
                wait_sec = 5 * (2 ** attempt)
                print(
                    f"[Gemini Retry {attempt + 1}/{max_retries}] {e}. "
                    f"Retrying in {wait_sec}s..."
                )
                time.sleep(wait_sec)
            else:
                print(f"[Gemini] Failed after {max_retries} attempts: {e}")

    print("[AI Fallback] Switching from Gemini to Groq for JSON text generation.")
    try:
        return call_groq_json(prompt)
    except Exception as fallback_error:
        raise RuntimeError(
            "Both Gemini and Groq text generation failed. "
            f"Gemini error: {last_error}; Groq error: {fallback_error}"
        ) from fallback_error


def generate_movie_blueprint(used_topics, learning_brief):
    prompt = f"""
    You are an elite documentary director creating a 2.5-to-3-hour global English documentary movie on History & Unsolved Mysteries.
    NEVER repeat or overlap with these already covered topics: {json.dumps(used_topics[-50:])}

    Learn from this measured performance of the channel's previous videos:
    {learning_brief[:12000]}

    Use the strongest evidence to improve topic selection, title clarity, opening promise, chapter progression, pacing, and visual variety. Do not assume correlation proves causation, and do not sacrifice historical accuracy for clicks.

    Choose ONE deeply fascinating, sprawling global historical mystery or forgotten civilization/event (e.g., The Sea Peoples & Bronze Age Collapse, The Lost Expedition of Sir John Franklin, The Antikythera Mechanism & Ancient Greek Tech, The Mystery of Roanoke & Lost Expeditions, The Knights Templar & Hidden Relics, etc.).

    Return STRICT JSON with:
    {{
      "topic": "Exact unique topic name",
      "youtube_title": "High-CTR cinematic documentary title (under 90 chars)",
      "youtube_description": "Engaging 3-paragraph English summary for global viewers",
      "tags": ["history documentary", "unsolved mysteries", "sleep documentary", "ancient history"],
      "chapters": [
        {{
          "chapter_num": 1,
          "chapter_title": "Chapter Title",
          "summary_focus": "Detailed historical arc to cover in this chapter"
        }}
      ]
    }}
    Generate exactly {TOTAL_CHAPTERS} sequential chapters covering the complete story from origins, investigation, theories, global impact, to final unanswered questions.
    """
    return call_gemini_json_with_retry(prompt)


def _validate_chapter_script(data):
    """Reject incomplete model output instead of silently building a broken chapter."""
    if not isinstance(data, dict) or not isinstance(data.get("blocks"), list):
        raise ValueError("Chapter response must contain a blocks array.")
    if len(data["blocks"]) != 6:
        raise ValueError(f"Expected 6 script blocks, received {len(data['blocks'])}.")
    total_segments = 0
    for block_index, block in enumerate(data["blocks"], start=1):
        segments = block.get("segments") if isinstance(block, dict) else None
        if not isinstance(segments, list) or len(segments) != 3:
            raise ValueError(f"Block {block_index} must contain exactly 3 visual segments.")
        for segment_index, segment in enumerate(segments, start=1):
            if not isinstance(segment, dict) or not str(segment.get("narration", "")).strip():
                raise ValueError(f"Block {block_index}, segment {segment_index} has no narration.")
            if segment.get("visual_type") not in {"MAP", "BROLL", "AI_MOTION", "VFX_SCENE"}:
                segment["visual_type"] = "VFX_SCENE"
            if segment.get("emotion") not in {"suspense", "dramatic", "solemn"}:
                segment["emotion"] = "solemn"
            segment.setdefault("visual_query", "Historically accurate documentary scene")
            total_segments += 1
    if total_segments != 18:
        raise ValueError(f"Expected 18 narration segments, received {total_segments}.")
    return data


def generate_chapter_script(topic, chapter_info, prev_hook, learning_brief):
    chapter_num = chapter_info["chapter_num"]
    # Keep the prompt bounded: large learning reports can crowd out the actual script.
    lessons = (learning_brief or "")[:2500]
    prompt = f"""
Create a factual, cinematic English documentary script for Chapter {chapter_num}: "{chapter_info['chapter_title']}".
Movie: "{topic}"
Chapter focus: {chapter_info['summary_focus']}
Previous chapter hook: "{prev_hook}"
Performance lessons (use only if supported by measurements):
{lessons}

Return JSON only, with exactly 6 blocks and exactly 3 segments per block (18 segments total).
Each block should contain about 150-170 spoken words across its three segments.
Each segment must contain:
- narration: roughly 50-56 spoken words, no stage directions or markdown
- emotion: suspense, dramatic, or solemn
- visual_type: MAP, BROLL, AI_MOTION, or VFX_SCENE
- visual_query: concise historically grounded visual description
- route_points: include 2-3 real geographic coordinates only for MAP; otherwise []
End the third segment of every block with a meaningful curiosity hook.
Do not invent quotations, facts, dates, or evidence. Vary visual types naturally.

Required JSON shape:
{{"blocks":[{{"block_num":1,"segments":[{{"narration":"...","emotion":"suspense","visual_type":"BROLL","visual_query":"...","route_points":[]}}]}}]}}
The example shows the shape only; return all 6 blocks and 18 complete segments.
"""
    errors = []
    # First attempt uses the normal Gemini -> Groq failover.
    # A second, shorter prompt helps recover from output truncation or malformed JSON.
    for attempt in range(2):
        try:
            attempt_prompt = prompt
            if attempt == 1:
                attempt_prompt = (
                    "Return compact valid JSON only. Exactly 6 blocks, 3 segments each. "
                    "Each narration 45-55 words. No markdown. Keep visual_query concise.\n"
                    + prompt[:5000]
                )
            result = _validate_chapter_script(call_gemini_json_with_retry(attempt_prompt))
            print(f"[Chapter {chapter_num}] Script validated: 6 blocks, 18 narration segments.")
            return result
        except Exception as exc:
            errors.append(f"attempt {attempt + 1}: {type(exc).__name__}: {exc}")
            print(f"[Chapter {chapter_num}] Script attempt {attempt + 1}/2 failed: {type(exc).__name__}: {exc}")
            if attempt == 0:
                time.sleep(8)
    raise RuntimeError(
        f"Chapter {chapter_num} script generation failed after Gemini/Groq failover and "
        f"compact-prompt retry. No placeholder was substituted. Details: {' | '.join(errors)}"
    )


async def synthesize_emotional_voice(text, emotion, out_mp3):
    clean_text = text.strip() or "History holds secrets waiting to be uncovered."
    voices = ["en-GB-RyanNeural", "en-US-ChristopherNeural", "en-US-GuyNeural"]
    if emotion == "suspense":
        rate, pitch = "-6%", "-4Hz"
    elif emotion == "dramatic":
        rate, pitch = "+2%", "+2Hz"
    else:
        rate, pitch = "-8%", "-6Hz"

    for attempt in range(4):
        voice = voices[attempt % len(voices)]
        try:
            communicate = edge_tts.Communicate(clean_text, voice, rate=rate, pitch=pitch)
            await communicate.save(out_mp3)
            if os.path.exists(out_mp3) and os.path.getsize(out_mp3) > 1000:
                return
        except Exception as e:
            print(f"[TTS Retry {attempt + 1}/4] {e}")
            await asyncio.sleep(3)

    subprocess.run([
        "ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo",
        "-t", "5", "-c:a", "libmp3lame", out_mp3
    ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def get_audio_duration(path):
    res = subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", path
    ])
    return float(res.decode().strip())


def format_timestamp(seconds):
    hrs = int(seconds // 3600)
    mins = int((seconds % 3600) // 60)
    secs = int(seconds % 60)
    return f"{hrs:02d}:{mins:02d}:{secs:02d}" if hrs > 0 else f"{mins:02d}:{secs:02d}"


async def build_chapter(chapter_info, topic, prev_hook, learning_brief):
    ch_num = chapter_info["chapter_num"]
    ch_mp4 = os.path.join(WORK_DIR, f"chapter_{ch_num:02d}.mp4")

    print(f"[Chapter {ch_num}/{TOTAL_CHAPTERS}] Generating script & visuals...")
    script_data = generate_chapter_script(topic, chapter_info, prev_hook, learning_brief)
    seg_files = []
    last_narration = prev_hook

    seg_counter = 0
    for block in script_data.get("blocks", []):
        for seg in block.get("segments", []):
            narration = str(seg.get("narration", "")).strip()
            if not narration:
                continue

            seg_counter += 1
            prefix = os.path.join(WORK_DIR, f"ch{ch_num:02d}_s{seg_counter:03d}")
            voice_mp3 = f"{prefix}_voice.mp3"
            raw_vid = f"{prefix}_vis.mp4"
            final_seg = f"{prefix}_merged.mp4"

            last_narration = narration
            await synthesize_emotional_voice(narration, seg.get("emotion", "solemn"), voice_mp3)
            dur = max(3.0, get_audio_duration(voice_mp3) + 0.35)

            vtype = seg.get("visual_type", "VFX_SCENE")
            vquery = seg.get("visual_query", topic)
            vid_ready = None

            if vtype == "MAP":
                vid_ready = render_map_animation(seg.get("route_points", []), dur, raw_vid)
            elif vtype == "BROLL":
                vid_ready = fetch_wikimedia_broll(vquery, dur, raw_vid)
            elif vtype == "AI_MOTION":
                vid_ready = generate_ai_motion_clip(vquery, dur, raw_vid)

            if not vid_ready or not is_valid_video(vid_ready):
                vid_ready = generate_25d_parallax_vfx(vquery, dur, raw_vid)

            if not vid_ready or not is_valid_video(vid_ready):
                vid_ready = render_guaranteed_procedural_scene(vquery, dur, raw_vid)

            # Standardized 24fps 1080p video + 44.1kHz stereo AAC audio (NO CAPTIONS) for safe concatenation
            sfx_file = "assets/sfx_map.mp3" if vtype == "MAP" else "assets/sfx_whoosh.mp3"
            if os.path.exists(sfx_file) and os.path.getsize(sfx_file) > 1000:
                subprocess.run([
                    "ffmpeg", "-y", "-i", vid_ready, "-i", voice_mp3, "-i", sfx_file,
                    "-filter_complex", "[1:a]aresample=44100,aformat=channel_layouts=stereo,apad[v];[2:a]aresample=44100,aformat=channel_layouts=stereo,volume=0.25[sfx];[v][sfx]amix=inputs=2:duration=first[a]",
                    "-map", "0:v", "-map", "[a]",
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p", "-r", "24",
                    "-c:a", "aac", "-ar", "44100", "-ac", "2", "-b:a", "192k", "-t", str(dur), final_seg
                ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            else:
                subprocess.run([
                    "ffmpeg", "-y", "-i", vid_ready, "-i", voice_mp3,
                    "-filter_complex", "[1:a]aresample=44100,aformat=channel_layouts=stereo[a]",
                    "-map", "0:v", "-map", "[a]",
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p", "-r", "24",
                    "-c:a", "aac", "-ar", "44100", "-ac", "2", "-b:a", "192k", "-t", str(dur), final_seg
                ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

            if is_valid_video(final_seg):
                seg_files.append(final_seg)

            for tmp in (voice_mp3, raw_vid):
                if os.path.exists(tmp):
                    os.remove(tmp)

    if not seg_files:
        fallback_vid = os.path.join(WORK_DIR, f"ch{ch_num:02d}_fallback.mp4")
        fallback_mp3 = os.path.join(WORK_DIR, f"ch{ch_num:02d}_fallback.mp3")
        await synthesize_emotional_voice(f"Chapter {ch_num}: {chapter_info['chapter_title']}.", "solemn", fallback_mp3)
        fdur = get_audio_duration(fallback_mp3) + 0.5
        render_guaranteed_procedural_scene(chapter_info["chapter_title"], fdur, fallback_vid)
        fallback_merged = os.path.join(WORK_DIR, f"ch{ch_num:02d}_fmerged.mp4")
        subprocess.run([
            "ffmpeg", "-y", "-i", fallback_vid, "-i", fallback_mp3,
            "-map", "0:v", "-map", "1:a",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p", "-r", "24",
            "-c:a", "aac", "-ar", "44100", "-ac", "2", "-b:a", "192k", "-t", str(fdur), fallback_merged
        ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        seg_files.append(fallback_merged)

    list_txt = os.path.join(WORK_DIR, f"ch{ch_num:02d}_list.txt")
    with open(list_txt, "w", encoding="utf-8") as f:
        for sf in seg_files:
            f.write(f"file '{os.path.abspath(sf)}'\n")

    raw_ch_mp4 = os.path.join(WORK_DIR, f"raw_ch_{ch_num:02d}.mp4")
    subprocess.run([
        "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", list_txt, "-c", "copy", raw_ch_mp4
    ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    bgm_file = "assets/bgm_dark.mp3" if ch_num % 2 == 1 else "assets/bgm_mystery.mp3"
    if os.path.exists(bgm_file) and os.path.getsize(bgm_file) > 5000:
        subprocess.run([
            "ffmpeg", "-y", "-i", raw_ch_mp4, "-stream_loop", "-1", "-i", bgm_file,
            "-filter_complex",
            "[1:a]aresample=44100,aformat=channel_layouts=stereo,volume=0.22[bgm];[bgm][0:a]sidechaincompress=threshold=0.02:ratio=6:attack=200:release=1000[ducked];[0:a][ducked]amix=inputs=2:duration=first[outa]",
            "-map", "0:v", "-map", "[outa]",
            "-c:v", "copy", "-c:a", "aac", "-ar", "44100", "-ac", "2", "-b:a", "192k", ch_mp4
        ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if os.path.exists(raw_ch_mp4):
            os.remove(raw_ch_mp4)
    else:
        os.rename(raw_ch_mp4, ch_mp4)

    for sf in seg_files:
        if os.path.exists(sf):
            os.remove(sf)

    return ch_mp4, get_audio_duration(ch_mp4), last_narration


async def main():
    used_topics = load_used_topics()
    learning_history = load_learning_history()
    performance = get_recent_video_performance()
    learning_brief = build_learning_brief(performance, learning_history)
    print("[Learning] Previous-video performance analysis prepared for the next documentary.")

    blueprint = generate_movie_blueprint(used_topics, learning_brief)
    topic = blueprint["topic"]
    print(f"=== Producing Full Single-Run Movie: {topic} ===")

    chapter_files = []
    chapter_timestamps = []
    cumulative_sec = 0.0
    prev_hook = "In the shadows of recorded history lies a truth that defies explanation."

    for ch in blueprint["chapters"]:
        ch_mp4, ch_dur, prev_hook = await build_chapter(ch, topic, prev_hook, learning_brief)
        chapter_timestamps.append(f"{format_timestamp(cumulative_sec)} - {ch['chapter_title']}")
        chapter_files.append(ch_mp4)
        cumulative_sec += ch_dur

    final_movie = "final_documentary_movie.mp4"
    master_list = os.path.join(WORK_DIR, "master_list.txt")
    with open(master_list, "w", encoding="utf-8") as f:
        for cf in chapter_files:
            f.write(f"file '{os.path.abspath(cf)}'\n")

    print("[Assembly] Merging all 24 chapters into single full-length movie...")
    subprocess.run([
        "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", master_list, "-c", "copy", final_movie
    ], check=True)

    # Free up chapter disk space right before YouTube upload
    for cf in chapter_files:
        if os.path.exists(cf):
            os.remove(cf)

    full_description = (
        f"{blueprint['youtube_description']}\n\n"
        f"CHAPTERS:\n" + "\n".join(chapter_timestamps)
    )

    video_id = upload_and_schedule_movie(
        video_path=final_movie,
        title=blueprint["youtube_title"],
        description=full_description,
        tags=blueprint["tags"],
    )

    # Persist learning only after YouTube confirms the upload/schedule response.
    save_used_topic(topic)
    append_learning_run(
        learning_history,
        performance,
        {
            "video_id": video_id,
            "topic": topic,
            "title": blueprint["youtube_title"],
            "chapter_count": len(blueprint["chapters"]),
        },
    )
    print("[Learning] Saved this run's analytics snapshot and scheduled-video record.")
    print("=== Daily Movie Pipeline Complete! ===")

if __name__ == "__main__":
    asyncio.run(main())
