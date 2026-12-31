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
    fetch_free_archival_video,
    generate_25d_parallax_vfx,
    generate_ai_motion_clip,
    render_guaranteed_procedural_scene,
    render_illustrated_2d_animation,
    is_valid_video,
    claim_unique_rendered_visual,
)
from youtube_manager import upload_and_schedule_movie
from learning_engine import load_learning_history, build_learning_brief
from media_paths import resolve_audio_path
from final_quality_gate import validate_final_documentary
from script_quality import normalize_narration_length, validate_narration_length
from recovery_policy import chapter_retry_delay, is_transient_visual_failure
from segment_cache import voice_cache_signature, segment_cache_signature, cache_metadata_matches

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")
client = genai.Client(api_key=GEMINI_API_KEY) if GEMINI_API_KEY else None

TOTAL_CHAPTERS = 1  # One continuous documentary; no internal chapter divisions
TOTAL_BLOCKS = 144  # 432 narration segments target approximately three hours
WORK_DIR = "build_cache"
VERIFIED_MAPS_PATH = "verified_historical_maps.json"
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


def _verified_route_points(topic, chapter_info):
    """Return only pre-reviewed offline coordinates for an explicitly matched event."""
    try:
        with open(VERIFIED_MAPS_PATH, "r", encoding="utf-8") as handle:
            maps = json.load(handle)
    except (OSError, ValueError):
        return []
    haystack = (str(topic) + " " + str(chapter_info.get("chapter_title", "")) + " " + str(chapter_info.get("summary_focus", ""))).lower()
    for entry in maps.get("maps", []):
        aliases = [str(x).lower() for x in entry.get("match_terms", [])]
        if aliases and any(term in haystack for term in aliases):
            points = entry.get("points", [])
            if len(points) >= 2 and all(isinstance(p, dict) and isinstance(p.get("lat"), (int, float)) and isinstance(p.get("lon"), (int, float)) for p in points):
                print(f"[Verified Map] Using curated coordinates for {entry.get('event', 'historical event')}.")
                return points
    return []


def parse_json_response(raw_text):
    """Parse strict JSON, tolerating harmless model fences or surrounding prose."""
    text = str(raw_text or "").strip().lstrip("\ufeff")
    if not text:
        raise ValueError("AI returned an empty JSON response.")
    if text.startswith("```"):
        text = text.split("\n", 1)[-1]
        if text.rstrip().endswith("```"):
            text = text.rstrip()[:-3]
        text = text.strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError as original_error:
        # Some providers prepend a short explanation despite being asked for JSON.
        start = text.find("{")
        if start < 0:
            raise ValueError("AI response did not contain a JSON object.") from original_error
        depth = 0
        in_string = False
        escaped = False
        for index in range(start, len(text)):
            char = text[index]
            if in_string:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == '"':
                    in_string = False
                continue
            if char == '"':
                in_string = True
            elif char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    return json.loads(text[start:index + 1])
        raise ValueError("AI response contained an incomplete JSON object.") from original_error


_GROQ_NEXT_REQUEST_AT = 0.0

def _is_retryable_ai_error(exc):
    message = str(exc).lower()
    return any(marker in message for marker in (
        "503", "unavailable", "high demand", "429", "rate limit",
        "resource_exhausted", "temporarily", "timeout", "timed out",
        "502", "500", "504", "connection"
    ))


_GROQ_NEXT_REQUEST_AT = 0.0


def call_groq_json(prompt):
    """Generate strict JSON with compatibility, transient-error and empty-output recovery."""
    api_key = os.environ.get("GROQ_API_KEY")
    if not api_key:
        raise RuntimeError("GROQ_API_KEY is not configured; cannot use Groq fallback.")

    import re
    import requests

    global _GROQ_NEXT_REQUEST_AT
    model = os.environ.get("GROQ_MODEL", "openai/gpt-oss-120b")
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    errors = []
    # Try JSON mode first, then ordinary completion with a stricter JSON-only instruction,
    # then a compact retry. All responses are still parsed and structurally validated locally.
    request_modes = (
        ("json_mode", True, prompt),
        ("plain_json", False, prompt + "\n\nIMPORTANT: Your previous response was not valid JSON. Return exactly one complete JSON object. Do not use markdown, fences, comments, or explanations. Do not omit required keys or array items."),
        ("compact_plain_json", False, prompt + "\n\nOUTPUT RULE: Return one complete syntactically valid JSON object only. Keep every required field. No markdown or prose."),
    )

    for mode_name, use_json_mode, request_prompt in request_modes:
        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": "Return one complete valid JSON object only. No markdown or commentary."},
                {"role": "user", "content": request_prompt},
            ],
            "temperature": 0.1,
            "max_completion_tokens": 8192,
        }
        if use_json_mode:
            payload["response_format"] = {"type": "json_object"}

        for attempt in range(3):
            wait_for_slot = _GROQ_NEXT_REQUEST_AT - time.monotonic()
            if wait_for_slot > 0:
                print(f"[Groq Queue] Waiting {wait_for_slot:.1f}s before the next request.")
                time.sleep(wait_for_slot)
            try:
                response = requests.post(
                    "https://api.groq.com/openai/v1/chat/completions",
                    headers=headers, json=payload, timeout=150,
                )
                _GROQ_NEXT_REQUEST_AT = time.monotonic() + 2.0
                if response.status_code == 429:
                    body = response.text or ""
                    retry_after = response.headers.get("Retry-After", "")
                    match = re.search(r"try again in ([0-9.]+)s", body, re.I)
                    try:
                        delay = float(retry_after) if retry_after else (float(match.group(1)) if match else 10.0)
                    except (TypeError, ValueError):
                        delay = 10.0
                    delay = min(90.0, max(5.0, delay + 1.0))
                    errors.append(f"{mode_name} HTTP 429; waiting {delay:.1f}s")
                    if attempt < 2:
                        print(f"[Groq Rate Limit] Retrying {mode_name} in {delay:.1f}s.")
                        time.sleep(delay)
                        continue
                    break
                if response.status_code in (500, 502, 503, 504):
                    detail = (response.text or response.reason or "")[:500]
                    errors.append(f"{mode_name} HTTP {response.status_code}: {detail}")
                    if attempt < 2:
                        delay = 5 * (2 ** attempt)
                        print(f"[Groq Retry] {mode_name} server error; retrying in {delay}s.")
                        time.sleep(delay)
                        continue
                    break
                if not response.ok:
                    detail = (response.text or response.reason or "No error body")[:1000]
                    errors.append(f"{mode_name} HTTP {response.status_code}: {detail}")
                    # JSON-mode incompatibility proceeds to the plain JSON request mode.
                    break

                result = response.json()
                choices = result.get("choices") or []
                content = (choices[0].get("message") or {}).get("content") if choices else None
                if isinstance(content, list):
                    content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
                try:
                    parsed = parse_json_response(content)
                    if not isinstance(parsed, dict):
                        raise ValueError("Groq JSON response must be an object.")
                    print(f"[AI Fallback] Groq model {model} returned valid JSON via {mode_name}.")
                    return parsed
                except Exception as parse_error:
                    errors.append(f"{mode_name} response parse/validation: {type(parse_error).__name__}: {parse_error}")
                    print(f"[Groq JSON Recovery] {mode_name} returned invalid/empty JSON; trying recovery path.")
                    break
            except Exception as exc:
                errors.append(f"{mode_name} attempt {attempt + 1}/3: {type(exc).__name__}: {exc}")
                print(f"[AI Fallback] Groq {mode_name} attempt {attempt + 1}/3 failed: {errors[-1]}")
                if attempt < 2 and _is_retryable_ai_error(exc):
                    time.sleep(5 * (2 ** attempt))
                    continue
                break

    raise RuntimeError("Groq JSON generation failed after JSON-mode and plain-JSON recovery. " + " | ".join(errors[-8:]))


def call_gemini_json_with_retry(prompt, max_retries=4):
    """Retry temporary Gemini overloads with backoff, then fail over to Groq."""
    if not GEMINI_API_KEY or client is None:
        print("[Gemini] No Gemini API key configured; skipping directly to the Groq free-tier fallback.")
        return call_groq_json(prompt)

    last_error = None
    for attempt in range(max_retries):
        try:
            res = client.models.generate_content(
                model=GEMINI_MODEL,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    temperature=0.2,
                ),
            )
            parsed = parse_json_response(res.text)
            if not isinstance(parsed, dict):
                raise ValueError("Gemini JSON response must be an object.")
            return parsed
        except Exception as exc:
            last_error = exc
            if attempt + 1 < max_retries and _is_retryable_ai_error(exc):
                wait_sec = min(60, 8 * (2 ** attempt))
                print(
                    f"[Gemini Retry {attempt + 1}/{max_retries}] Temporary provider failure: {exc}. "
                    f"Retrying in {wait_sec}s..."
                )
                time.sleep(wait_sec)
                continue
            if attempt + 1 < max_retries:
                wait_sec = min(20, 4 * (attempt + 1))
                print(
                    f"[Gemini Retry {attempt + 1}/{max_retries}] Invalid/failed response: {exc}. "
                    f"Retrying in {wait_sec}s..."
                )
                time.sleep(wait_sec)
                continue
            print(f"[Gemini] Failed after {max_retries} attempts: {exc}")

    print("[AI Fallback] Switching from Gemini to Groq JSON recovery.")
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
          "chapter_title": "Full Documentary Title",
          "summary_focus": "Detailed historical arc to cover in this chapter"
        }}
      ]
    }}
    Generate exactly one continuous documentary unit. Its title is the full documentary topic, not a chapter heading. The summary_focus must cover the complete story from origins through events, evidence, interpretations, consequences, and unresolved questions. Do not create internal chapters.
    """
    return call_gemini_json_with_retry(prompt)


def _validate_chapter_script(data):
    """Reject incomplete model output instead of silently building a broken chapter."""
    if not isinstance(data, dict) or not isinstance(data.get("blocks"), list):
        raise ValueError("Chapter response must contain a blocks array.")
    if len(data["blocks"]) != TOTAL_BLOCKS:
        raise ValueError(f"Expected {TOTAL_BLOCKS} script blocks, received {len(data['blocks'])}.")
    total_segments = 0
    for block_index, block in enumerate(data["blocks"], start=1):
        segments = block.get("segments") if isinstance(block, dict) else None
        if not isinstance(segments, list) or len(segments) != 3:
            raise ValueError(f"Block {block_index} must contain exactly 3 visual segments.")
        for segment_index, segment in enumerate(segments, start=1):
            if not isinstance(segment, dict) or not str(segment.get("narration", "")).strip():
                raise ValueError(f"Block {block_index}, segment {segment_index} has no narration.")
            segment["narration"] = normalize_narration_length(
                segment["narration"], f"chapter script block {block_index}, segment {segment_index}"
            )
            validate_narration_length(
                segment["narration"], f"chapter script block {block_index}, segment {segment_index}"
            )
            if segment.get("visual_type") not in {"MAP", "BROLL", "AI_MOTION", "VFX_SCENE"}:
                segment["visual_type"] = "VFX_SCENE"
            if segment.get("emotion") not in {"suspense", "dramatic", "solemn"}:
                segment["emotion"] = "solemn"
            segment.setdefault("visual_query", "Historically accurate documentary scene")
            total_segments += 1
    expected_segments = TOTAL_BLOCKS * 3
    if total_segments != expected_segments:
        raise ValueError(f"Expected {expected_segments} narration segments, received {total_segments}.")
    return data



def _repair_short_narration_segments(block, block_num):
    """Repair only under-length narration with a focused AI request; never pad with filler."""
    for segment_index, segment in enumerate(block.get("segments", []), start=1):
        narration = " ".join(str(segment.get("narration") or "").split())
        word_count = len(narration.split())
        if word_count >= 58:
            continue

        prompt = f"""
Repair this one factual documentary narration segment. It currently has {word_count} words.
Return exactly one JSON object: {{"narration":"..."}}
Requirements:
- Produce 58 to 60 whitespace-separated words, no more and no less.
- Preserve every supported historical fact, name, date, qualification and uncertainty.
- Do not add new facts, invented quotations, speculation, stage directions or filler.
- Keep the same narrative meaning, tone and continuity.
- Write natural spoken English for a serious history documentary.
- Return the complete narration, not an explanation.

Documentary block: {block_num}
Segment: {segment_index}
Visual context: {str(segment.get("visual_query") or "historical documentary scene")[:500]}
Original narration:
{narration}
"""
        last_error = None
        for repair_attempt in range(1, 4):
            try:
                repaired = call_gemini_json_with_retry(prompt)
                candidate = repaired.get("narration") if isinstance(repaired, dict) else None
                candidate = " ".join(str(candidate or "").split())
                count = len(candidate.split())
                if 58 <= count <= 60:
                    segment["narration"] = candidate
                    print(
                        f"[Narration Repair] Block {block_num}, segment {segment_index} "
                        f"repaired and validated ({count} words)."
                    )
                    last_error = None
                    break
                last_error = ValueError(
                    f"targeted repair returned {count} words; expected 58–60"
                )
            except Exception as exc:
                last_error = exc
            print(
                f"[Narration Repair] Block {block_num}, segment {segment_index} "
                f"attempt {repair_attempt}/3 failed: {last_error}"
            )
            if repair_attempt < 3:
                time.sleep(min(12, 3 * repair_attempt))
        if last_error is not None:
            raise ValueError(
                f"Block {block_num}, segment {segment_index} could not be repaired "
                f"to 58–60 words after 3 targeted attempts: {last_error}"
            ) from last_error
    return block


def _validate_chapter_block(data, expected_block_num):
    """Validate one independently generated three-segment block."""
    if not isinstance(data, dict):
        raise ValueError(f"Block {expected_block_num} response must be a JSON object.")

    # Accept only the documented single-block envelope or its direct object.
    if isinstance(data.get("block"), dict):
        block = data["block"]
    elif isinstance(data.get("blocks"), list) and len(data["blocks"]) == 1:
        block = data["blocks"][0]
    else:
        block = data

    if not isinstance(block, dict):
        raise ValueError(f"Block {expected_block_num} is not an object.")
    returned_num = block.get("block_num")
    if returned_num is not None and int(returned_num) != expected_block_num:
        raise ValueError(
            f"Expected block_num {expected_block_num}, received {returned_num!r}."
        )
    segments = block.get("segments")
    if not isinstance(segments, list) or len(segments) != 3:
        raise ValueError(
            f"Block {expected_block_num} must contain exactly 3 visual segments."
        )

    block["block_num"] = expected_block_num
    block = _repair_short_narration_segments(block, expected_block_num)
    for segment_index, segment in enumerate(segments, start=1):
        if not isinstance(segment, dict) or not str(segment.get("narration", "")).strip():
            raise ValueError(
                f"Block {expected_block_num}, segment {segment_index} has no narration."
            )
        segment["narration"] = normalize_narration_length(
            segment["narration"], f"chapter block {expected_block_num}, segment {segment_index}"
        )
        validate_narration_length(
            segment["narration"], f"chapter block {expected_block_num}, segment {segment_index}"
        )
        if segment.get("visual_type") not in {"MAP", "BROLL", "AI_MOTION", "VFX_SCENE"}:
            segment["visual_type"] = "VFX_SCENE"
        if segment.get("emotion") not in {"suspense", "dramatic", "solemn"}:
            segment["emotion"] = "solemn"
        segment.setdefault("visual_query", "Historically accurate documentary scene")
        if not isinstance(segment.get("route_points"), list):
            segment["route_points"] = []
        if segment["visual_type"] != "MAP":
            segment["route_points"] = []
    return block


def generate_chapter_script(topic, chapter_info, prev_hook, learning_brief):
    """Generate and checkpoint-ready validate six blocks independently.

    A malformed response only costs a retry for that block; completed blocks
    remain in memory and are never regenerated while this chapter is assembled.
    """
    chapter_num = int(chapter_info["chapter_num"])
    lessons = (learning_brief or "")[:2500]
    progress_path = os.path.join(WORK_DIR, "documentary_script_progress.json")
    blocks = []
    if os.path.exists(progress_path):
        try:
            with open(progress_path, "r", encoding="utf-8") as handle:
                saved_progress = json.load(handle)
            if saved_progress.get("topic") == topic and isinstance(saved_progress.get("blocks"), list):
                for saved_block in saved_progress["blocks"]:
                    blocks.append(_validate_chapter_block(saved_block, len(blocks) + 1))
                print(f"[Checkpoint] Resuming {len(blocks)} validated narration blocks.")
        except Exception as progress_error:
            print(f"[Checkpoint] Script progress is invalid; regenerating untrusted progress: {progress_error}")
            blocks = []
    errors = []

    for block_num in range(len(blocks) + 1, TOTAL_BLOCKS + 1):
        continuity_hook = (
            str(blocks[-1]["segments"][-1]["narration"]).strip()
            if blocks else str(prev_hook or "")
        )
        prompt = f"""
Create ONLY block {block_num} of {TOTAL_BLOCKS} for one continuous, factual, cinematic English history documentary. This is NOT a multi-chapter series.
Movie: "{topic}"
Full documentary: "{chapter_info['chapter_title']}"
Continuous narrative focus: {chapter_info['summary_focus']}
Previous chapter/block ending to continue naturally from: "{continuity_hook}"
Performance lessons (use only if supported by measurements):
{lessons}

Return one JSON object only, with this exact shape:
{{"block":{{"block_num":{block_num},"segments":[
  {{"narration":"...","emotion":"suspense","visual_type":"BROLL","visual_query":"...","route_points":[]}},
  {{"narration":"...","emotion":"dramatic","visual_type":"VFX_SCENE","visual_query":"...","route_points":[]}},
  {{"narration":"...","emotion":"solemn","visual_type":"MAP","visual_query":"...","route_points":[[0,0],[1,1]]}}
]}}}}

The block MUST have block_num={block_num} and exactly 3 complete segments.
Each narration MUST contain 58-60 spoken words (about 174-180 words total).
Write for compelling spoken performance, not an encyclopedia: vary sentence lengths,
use natural contractions where appropriate, deliberate punctuation and meaningful
pauses. Build a clear emotional beat for the selected emotion; vary intensity naturally,
avoid repetitive dramatic clichés, and never include stage directions or markdown.
Each segment must include:
- narration: original, factual spoken narration, 58-60 words
- emotion: suspense, dramatic, or solemn; fit this exact moment
- visual_type: MAP, BROLL, AI_MOTION, or VFX_SCENE
- visual_query: a specific, historically grounded shot brief with subject, period-accurate
  setting/clothing/objects, action, camera framing and lighting. Avoid vague phrases,
  generic radar graphics, abstract particles, repeated establishing shots and modern
  objects. Vary wide, medium, close-up, aerial and artifact-detail compositions.
- route_points: 2-3 real geographic coordinate pairs only for MAP; otherwise []
End segment 3 with a meaningful curiosity hook that naturally leads into the next block.
Do not invent quotations, facts, dates or evidence. Do not write any other blocks.
"""

        block_error = None
        for attempt in range(1, 4):
            try:
                generated = call_gemini_json_with_retry(prompt)
                block = _validate_chapter_block(generated, block_num)
                blocks.append(block)
                _atomic_json_write(
                    progress_path,
                    {"topic": topic, "blocks": blocks, "validated_blocks": len(blocks)}
                )
                print(
                    f"[Documentary] Block {block_num}/{TOTAL_BLOCKS} validated "
                    f"({len(block['segments'])} narration segments)."
                )
                block_error = None
                break
            except Exception as exc:
                block_error = exc
                errors.append(
                    f"block {block_num} attempt {attempt}/3: "
                    f"{type(exc).__name__}: {exc}"
                )
                print(
                    f"[Documentary] Block {block_num}/{TOTAL_BLOCKS} attempt "
                    f"{attempt}/3 failed: {type(exc).__name__}: {exc}"
                )
                if attempt < 3:
                    time.sleep(min(12, 3 * attempt))

        if block_error is not None:
            raise RuntimeError(
                f"Chapter {chapter_num} block {block_num} failed after 3 "
                f"independent attempts. No placeholder was substituted. "
                f"Details: {block_error}"
            ) from block_error

    # Final whole-chapter validation remains the gate before writing script cache.
    result = _validate_chapter_script({"blocks": blocks})
    if os.path.exists(progress_path):
        os.remove(progress_path)
    print(
        f"[Chapter {chapter_num}] Complete script validated: "
        f"{TOTAL_BLOCKS} blocks and {TOTAL_BLOCKS * 3} narration segments validated as one continuous documentary."
    )
    return result

async def synthesize_emotional_voice(text, emotion, out_mp3):
    # Edge Neural voices do not expose reliable emotion-style controls through edge-tts.
    # Use distinct natural voices, restrained prosody, and script punctuation instead
    # of pretending that a pitch-only change creates emotion.
    clean_text = " ".join(str(text or "").split())
    if not clean_text:
        raise ValueError("Narration text is empty; refusing to synthesize placeholder speech.")

    emotion_profiles = {
        "suspense": ("en-US-ChristopherNeural", "-8%", "-2Hz"),
        "dramatic": ("en-US-GuyNeural", "+3%", "+2Hz"),
        "solemn": ("en-GB-RyanNeural", "-5%", "-1Hz"),
    }
    voice, rate, pitch = emotion_profiles.get(
        emotion, emotion_profiles["solemn"]
    )

    for attempt in range(3):
        try:
            communicate = edge_tts.Communicate(
                clean_text, voice, rate=rate, pitch=pitch, volume="+0%"
            )
            await communicate.save(out_mp3)
            if os.path.exists(out_mp3) and os.path.getsize(out_mp3) > 1000:
                print(
                    f"[Narration] Emotion profile={emotion}; voice={voice}; "
                    f"rate={rate}; pitch={pitch}."
                )
                return
        except Exception as e:
            print(f"[TTS Retry {attempt + 1}/3] {e}")
            await asyncio.sleep(3)

    raise RuntimeError(
        f"Edge TTS failed for the {emotion} narration profile; refusing flat/placeholder audio."
    )


def get_audio_duration(path):
    path = resolve_audio_path(path)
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

    print("[Documentary] Generating one continuous three-hour history feature...")
    script_cache = os.path.join(WORK_DIR, f"chapter_{ch_num:02d}_script.json")
    if os.path.exists(script_cache):
        try:
            with open(script_cache, "r", encoding="utf-8") as handle:
                script_data = _validate_chapter_script(json.load(handle))
            print(f"[Checkpoint] Reusing saved Chapter {ch_num} script.")
        except Exception as cache_error:
            print(f"[Checkpoint] Saved Chapter {ch_num} script is invalid; regenerating: {cache_error}")
            script_data = generate_chapter_script(topic, chapter_info, prev_hook, learning_brief)
    else:
        script_data = generate_chapter_script(topic, chapter_info, prev_hook, learning_brief)
    _atomic_json_write(script_cache, script_data)

    # Prepare independent narration tracks concurrently before the visual-rendering
    # loop. A small cap avoids overwhelming the free Edge TTS endpoint.
    completed_segments = set()
    voice_semaphore = asyncio.Semaphore(3)

    async def prepare_voice_track(narration_text, emotion, voice_path):
        async with voice_semaphore:
            await synthesize_emotional_voice(narration_text, emotion, voice_path)
            _atomic_json_write(
                f"{voice_path}.meta.json",
                {"signature": voice_cache_signature(narration_text, emotion)},
            )

    voice_tasks = []
    preflight_counter = 0
    for block in script_data.get("blocks", []):
        for segment in block.get("segments", []):
            narration_text = str(segment.get("narration", "")).strip()
            if not narration_text:
                continue
            preflight_counter += 1
            prefix = os.path.join(WORK_DIR, f"ch{ch_num:02d}_s{preflight_counter:03d}")
            voice_path = resolve_audio_path(f"{prefix}_voice.mp3", allow_missing=True)
            voice_meta_path = f"{voice_path}.meta.json"
            merged_path = f"{prefix}_merged.mp4"
            merged_meta_path = f"{prefix}_merged.meta.json"
            expected_segment_signature = segment_cache_signature(
                segment, topic, chapter_info.get("chapter_title", "")
            )
            if (
                os.path.exists(merged_path)
                and is_valid_video(merged_path)
                and cache_metadata_matches(merged_meta_path, expected_segment_signature)
            ):
                completed_segments.add(preflight_counter)
                continue
            # Legacy merged clips without matching metadata are not trusted: they may
            # contain narration from an older, shorter cached script.
            if os.path.exists(merged_path):
                os.remove(merged_path)
            if os.path.exists(merged_meta_path):
                os.remove(merged_meta_path)

            expected_voice_signature = voice_cache_signature(
                narration_text, segment.get("emotion", "solemn")
            )
            voice_exists = (
                os.path.isfile(resolve_audio_path(voice_path, allow_missing=True))
                and os.path.getsize(resolve_audio_path(voice_path, allow_missing=True)) > 1000
            )
            if not voice_exists or not cache_metadata_matches(
                voice_meta_path, expected_voice_signature
            ):
                voice_root, _ = os.path.splitext(voice_path)
                for stale_voice in (voice_root + ".mp3", voice_root + ".wav", voice_meta_path):
                    if os.path.exists(stale_voice):
                        os.remove(stale_voice)
                voice_tasks.append(
                    prepare_voice_track(
                        narration_text,
                        segment.get("emotion", "solemn"),
                        voice_path,
                    )
                )

    if voice_tasks:
        print(f"[Narration] Preparing {len(voice_tasks)} missing voice tracks with concurrency=3.")
        await asyncio.gather(*voice_tasks)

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
            voice_mp3 = resolve_audio_path(f"{prefix}_voice.mp3", allow_missing=True)
            raw_vid = f"{prefix}_vis.mp4"
            final_seg = f"{prefix}_merged.mp4"

            last_narration = narration
            if seg_counter in completed_segments:
                print(f"[Checkpoint] Reusing completed Chapter {ch_num} segment {seg_counter}.")
                seg_files.append(final_seg)
                continue
            if not os.path.isfile(resolve_audio_path(voice_mp3, allow_missing=True)) or os.path.getsize(resolve_audio_path(voice_mp3, allow_missing=True)) <= 1000:
                await synthesize_emotional_voice(narration, seg.get("emotion", "solemn"), voice_mp3)
            voice_mp3 = resolve_audio_path(voice_mp3)
            dur = max(3.0, get_audio_duration(voice_mp3) + 0.35)

            vtype = seg.get("visual_type", "VFX_SCENE")
            # Put the real documentary subject first so image search does not index cinematic adjectives.
            vquery = " ".join((str(topic), str(chapter_info.get("chapter_title", "")), str(seg.get("visual_query", ""))))
            vid_ready = None

            visual_attempts = []
            if vtype == "MAP":
                # Model-supplied coordinates are not trusted. Use only reviewed static routes.
                verified_points = _verified_route_points(topic, chapter_info)
                visual_attempts.append(("verified route map", lambda: render_map_animation(verified_points, dur, raw_vid)))
                # If a route is absent or invalid, fall back to a subject-matched historical image.
                visual_attempts.append(("historical still image with Ken Burns camera movement (not AI video)", lambda: generate_25d_parallax_vfx(vquery, dur, raw_vid)))
            elif vtype == "BROLL":
                # Prefer a fresh, rights-verified archival video clip; only then
                # fall back to a unique subject-matched still with camera motion.
                visual_attempts.append(("Internet Archive / Wikimedia archival video", lambda: fetch_free_archival_video(vquery, dur, raw_vid)))
                visual_attempts.append(("historical still image with Ken Burns camera movement (not AI video)", lambda: generate_25d_parallax_vfx(vquery, dur, raw_vid)))
            elif vtype == "AI_MOTION":
                visual_attempts.append(("Internet Archive / Wikimedia archival video", lambda: fetch_free_archival_video(vquery, dur, raw_vid)))
                visual_attempts.append(("historical still image with Ken Burns movement (no AI video API)", lambda: generate_ai_motion_clip(vquery, dur, raw_vid)))
            else:
                visual_attempts.append(("historical still image with Ken Burns camera movement (not AI video)", lambda: generate_25d_parallax_vfx(vquery, dur, raw_vid)))

            # Last-resort offline visual: a topic-aware illustrated 2D animation.
            # It is explicitly labeled as an illustration, never as archival footage.
            visual_attempts.append(("subject-matched illustrated 2D animation fallback", lambda: render_illustrated_2d_animation(vquery, dur, raw_vid)))

            visual_diagnostics = []
            for visual_name, render_visual in visual_attempts:
                try:
                    candidate = render_visual()
                    if candidate and is_valid_video(candidate):
                        visual_label = f"chapter-{ch_num}-segment-{seg_counter}:{visual_name}"
                        requires_global_video_check = (
                            "archival video" in visual_name.lower()
                            or "verified route map" in visual_name.lower()
                        )
                        if not claim_unique_rendered_visual(
                            candidate, visual_label,
                            check_global_duplicates=requires_global_video_check,
                        ):
                            visual_diagnostics.append(f"{visual_name}:reused_or_near_duplicate_frames")
                            try:
                                os.remove(candidate)
                            except OSError:
                                pass
                            continue
                        vid_ready = candidate
                        print(f"[Visual Recovery] {visual_name} renderer succeeded with fresh frame fingerprints.")
                        break
                    reason = f"{visual_name}:empty_or_invalid_video"
                    visual_diagnostics.append(reason)
                    print(f"[Visual Diagnostic] {reason}")
                except Exception as visual_error:
                    reason = f"{visual_name}:{type(visual_error).__name__}:{str(visual_error)[:240]}"
                    visual_diagnostics.append(reason)
                    print(f"[Visual Diagnostic] {reason}")
            if not vid_ready or not is_valid_video(vid_ready):
                details = "; ".join(visual_diagnostics) or "no renderer diagnostics"
                # Never publish abstract procedural filler as historical documentary footage.
                raise RuntimeError(
                    f"VISUAL_RENDERERS_FAILED: Chapter {ch_num}, segment {seg_counter}; "
                    f"no grounded historical image/video was available; {details}"
                )

            # Standardized 24fps 1080p video + 44.1kHz stereo AAC audio (NO CAPTIONS) for safe concatenation
            sfx_file = resolve_audio_path("assets/sfx_map.mp3" if vtype == "MAP" else "assets/sfx_whoosh.mp3", allow_missing=True)
            if os.path.exists(sfx_file) and os.path.getsize(sfx_file) > 1000:
                subprocess.run([
                    "ffmpeg", "-y", "-i", vid_ready, "-i", voice_mp3, "-i", sfx_file,
                    "-filter_complex", "[1:a]aresample=44100,aformat=channel_layouts=stereo,apad[v];[2:a]aresample=44100,aformat=channel_layouts=stereo,volume=0.25[sfx];[v][sfx]amix=inputs=2:duration=first[a]",
                    "-map", "0:v", "-map", "[a]",
                    "-c:v", "copy",
                    "-c:a", "aac", "-ar", "44100", "-ac", "2", "-b:a", "192k", "-t", str(dur), final_seg
                ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            else:
                subprocess.run([
                    "ffmpeg", "-y", "-i", vid_ready, "-i", voice_mp3,
                    "-filter_complex", "[1:a]aresample=44100,aformat=channel_layouts=stereo[a]",
                    "-map", "0:v", "-map", "[a]",
                    "-c:v", "copy",
                    "-c:a", "aac", "-ar", "44100", "-ac", "2", "-b:a", "192k", "-t", str(dur), final_seg
                ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

            if is_valid_video(final_seg):
                seg_files.append(final_seg)
                _atomic_json_write(
                    f"{final_seg.rsplit('.', 1)[0]}.meta.json",
                    {
                        "signature": segment_cache_signature(
                            seg, topic, chapter_info.get("chapter_title", "")
                        )
                    },
                )

            for tmp in (voice_mp3, raw_vid):
                if os.path.exists(tmp):
                    os.remove(tmp)

    if not seg_files:
        raise RuntimeError(
            f"Chapter {ch_num} produced no historically grounded visual segments. "
            "Refusing to publish a generic procedural placeholder."
        )

    list_txt = os.path.join(WORK_DIR, f"ch{ch_num:02d}_list.txt")
    with open(list_txt, "w", encoding="utf-8") as f:
        for sf in seg_files:
            f.write(f"file '{os.path.abspath(sf)}'\n")

    raw_ch_mp4 = os.path.join(WORK_DIR, f"raw_ch_{ch_num:02d}.mp4")
    subprocess.run([
        "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", list_txt, "-c", "copy", raw_ch_mp4
    ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    bgm_file = resolve_audio_path("assets/bgm_dark.mp3" if ch_num % 2 == 1 else "assets/bgm_mystery.mp3", allow_missing=True)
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


def _atomic_json_write(path, data):
    temp_path = path + ".tmp"
    with open(temp_path, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
    os.replace(temp_path, path)


def _load_pipeline_checkpoint():
    path = os.path.join(WORK_DIR, "checkpoint.json")
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError) as exc:
        print(f"[Checkpoint] Existing checkpoint is unreadable; starting a clean run: {exc}")
        return {}


def _save_pipeline_checkpoint(checkpoint):
    checkpoint["checkpoint_saved"] = True
    checkpoint["run_succeeded"] = checkpoint.get("state") == "complete"
    _atomic_json_write(os.path.join(WORK_DIR, "checkpoint.json"), checkpoint)


def _validate_blueprint(blueprint):
    if not isinstance(blueprint, dict):
        raise ValueError("Movie blueprint must be a JSON object.")
    required = ("topic", "youtube_title", "youtube_description", "tags", "chapters")
    missing = [key for key in required if key not in blueprint]
    if missing:
        raise ValueError("Movie blueprint is missing: " + ", ".join(missing))
    if not str(blueprint["topic"]).strip() or not str(blueprint["youtube_title"]).strip():
        raise ValueError("Movie blueprint topic/title cannot be empty.")
    chapters = blueprint["chapters"]
    if not isinstance(chapters, list) or len(chapters) != TOTAL_CHAPTERS:
        raise ValueError("Movie blueprint must contain exactly one continuous documentary unit; chapter divisions are disabled.")
    for index, chapter in enumerate(chapters, start=1):
        if not isinstance(chapter, dict) or int(chapter.get("chapter_num", 0)) != index:
            raise ValueError(f"Movie blueprint chapter sequence is invalid at chapter {index}.")
        for key in ("chapter_title", "summary_focus"):
            if not str(chapter.get(key, "")).strip():
                raise ValueError(f"Chapter {index} is missing {key}.")
    if not isinstance(blueprint["tags"], list):
        blueprint["tags"] = []
    return blueprint


async def main():
    os.makedirs(WORK_DIR, exist_ok=True)
    checkpoint = _load_pipeline_checkpoint()
    current_run_id = str(os.environ.get("GITHUB_RUN_ID", "local-run"))
    recovery_source_id = str(os.environ.get("RECOVERY_SOURCE_RUN_ID", "0") or "0")
    checkpoint_run_id = str(checkpoint.get("run_marker") or "")
    checkpoint_state = str(checkpoint.get("state") or "")

    # A requested recovery must restore the exact source run's checkpoint.
    # Never silently start a new documentary when the requested cache is absent
    # or belongs to another run.
    if recovery_source_id not in {"", "0"}:
        if not checkpoint_run_id or checkpoint_run_id != recovery_source_id:
            raise RuntimeError(
                "[Recovery] Refusing to continue: the restored checkpoint is missing "
                "or does not belong to requested source run "
                f"{recovery_source_id!r} (found {checkpoint_run_id or 'none'!r})."
            )
    elif checkpoint_run_id and checkpoint_run_id != current_run_id:
        raise RuntimeError(
            "[Checkpoint] Refusing to load a checkpoint from a different workflow run: "
            f"expected {current_run_id!r}, found {checkpoint_run_id!r}."
        )

    # Migrate checkpoints written by earlier pipeline versions. A saved checkpoint
    # remains resumable even when the previous run had no visual cache.
    if checkpoint and not checkpoint.get("checkpoint_saved"):
        checkpoint["checkpoint_saved"] = True
        checkpoint["run_succeeded"] = checkpoint_state == "complete"
        _save_pipeline_checkpoint(checkpoint)
        print("[Checkpoint] Migrated legacy checkpoint markers; resume state preserved.")

    # Completed uploads are terminal. A rerun/recovery must never upload twice.
    if checkpoint_state == "complete":
        if not checkpoint.get("video_id"):
            raise RuntimeError("[Recovery] Completed checkpoint has no verified YouTube video ID.")
        print(
            f"[Recovery] Run {checkpoint_run_id} already has confirmed YouTube video "
            f"{checkpoint.get('video_id')}; skipping duplicate generation/upload."
        )
        return

    run_marker = checkpoint_run_id or (
        recovery_source_id if recovery_source_id not in {"", "0"} else current_run_id
    )
    used_topics = load_used_topics()
    learning_history = load_learning_history()
    # Core rendering consumes only the last saved learning snapshot. Live Analytics
    # refresh runs in a separate post-upload workflow job so API outages cannot block video creation.
    learning_brief = build_learning_brief({"videos": []}, learning_history)
    print("[Learning] Previous-video performance analysis prepared for the next documentary.")

    blueprint = checkpoint.get("blueprint")
    if blueprint:
        blueprint = _validate_blueprint(blueprint)
        print(f"[Checkpoint] Resuming saved documentary blueprint: {blueprint['topic']}")
    else:
        blueprint = _validate_blueprint(generate_movie_blueprint(used_topics, learning_brief))
        checkpoint = {
            "state": "building",
            "checkpoint_saved": True,
            "run_succeeded": False,
            "run_marker": run_marker,
            "blueprint": blueprint,
            "chapters": {},
        }
        _save_pipeline_checkpoint(checkpoint)
        print("[Checkpoint] Saved validated movie blueprint.")

    topic = blueprint["topic"]
    print(f"=== Producing Full Single-Run Movie: {topic} ===")
    final_movie = "final_documentary_movie.mp4"
    chapter_records = checkpoint.setdefault("chapters", {})
    chapter_files = []
    chapter_timestamps = checkpoint.get("chapter_timestamps", [])

    # If final assembly already succeeded, do not regenerate chapters that were
    # intentionally removed to free disk space before uploading.
    if os.path.exists(final_movie) and is_valid_video(final_movie):
        if not chapter_timestamps:
            chapter_timestamps = []
            elapsed = 0.0
            for chapter in blueprint["chapters"]:
                record = chapter_records.get(str(chapter["chapter_num"]), {})
                chapter_timestamps.append(
                    f"{format_timestamp(elapsed)} - {chapter['chapter_title']}"
                )
                elapsed += float(record.get("duration_seconds") or 0)
        print("[Checkpoint] Reusing the already assembled and validated final movie.")
    else:
        chapter_timestamps = []
        cumulative_sec = 0.0
        prev_hook = "In the shadows of recorded history lies a truth that defies explanation."

        for chapter in blueprint["chapters"]:
            chapter_num = int(chapter["chapter_num"])
            chapter_path = os.path.join(WORK_DIR, f"chapter_{chapter_num:02d}.mp4")
            saved = chapter_records.get(str(chapter_num), {})
            if saved and os.path.exists(chapter_path) and is_valid_video(chapter_path):
                chapter_duration = float(saved.get("duration_seconds") or get_audio_duration(chapter_path))
                prev_hook = str(saved.get("last_hook") or prev_hook)
                print(
                    f"[Checkpoint] Chapter {chapter_num}/{TOTAL_CHAPTERS} "
                    "already complete; reusing it."
                )
            else:
                if os.path.exists(chapter_path):
                    os.remove(chapter_path)
                last_error = None
                for attempt in range(1, 6):
                    try:
                        chapter_path, chapter_duration, next_hook = await build_chapter(
                            chapter, topic, prev_hook, learning_brief
                        )
                        if not os.path.exists(chapter_path) or not is_valid_video(chapter_path):
                            raise RuntimeError("Chapter renderer returned an invalid video file.")
                        prev_hook = next_hook
                        last_error = None
                        break
                    except Exception as exc:
                        last_error = exc
                        print(
                            f"[Documentary Recovery] Full feature attempt {attempt}/5 failed: "
                            f"{type(exc).__name__}: {exc}"
                        )
                        visual_failure = is_transient_visual_failure(exc)
                        if visual_failure:
                            print(
                                "[Chapter Recovery] Visual-source exhaustion can be temporary "
                                "(free AI workers, archive rate limits or network availability); "
                                "keeping the bounded retry active. Completed segments remain checkpointed."
                            )
                        if attempt < 5:
                            wait_seconds = chapter_retry_delay(attempt, visual_failure=visual_failure)
                            print(f"[Chapter Recovery] Retrying this chapter in {wait_seconds}s.")
                            await asyncio.sleep(wait_seconds)
                if last_error is not None:
                    raise RuntimeError(
                        "The single continuous documentary could not be completed after 5 attempts."
                    ) from last_error

                chapter_records[str(chapter_num)] = {
                    "duration_seconds": chapter_duration,
                    "last_hook": prev_hook,
                    "file": os.path.basename(chapter_path),
                }
                _save_pipeline_checkpoint(checkpoint)
                print("[Checkpoint] Single documentary unit safely saved.")

            chapter_timestamps.append(
                f"{format_timestamp(cumulative_sec)} - {chapter['chapter_title']}"
            )
            chapter_files.append(chapter_path)
            cumulative_sec += chapter_duration

        master_list = os.path.join(WORK_DIR, "master_list.txt")
        with open(master_list, "w", encoding="utf-8") as handle:
            for chapter_path in chapter_files:
                handle.write(f"file '{os.path.abspath(chapter_path)}'\n")

        print("[Assembly] Finalizing one continuous documentary MP4; no chapter split...")
        subprocess.run([
            "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", master_list,
            "-c", "copy", final_movie
        ], check=True)

    if not is_valid_video(final_movie):
        raise RuntimeError("Final documentary failed media validation after assembly.")
    # Do not upload a short/partial movie or a silent MP4 as a completed 3-hour documentary.
    validate_final_documentary(final_movie)

    checkpoint["state"] = "assembled"
    checkpoint["chapter_timestamps"] = chapter_timestamps
    _save_pipeline_checkpoint(checkpoint)
    print("[Checkpoint] Final movie assembled and validated.")

    # Retain only the final movie and compact checkpoint for upload recovery.
    for chapter_path in chapter_files:
        if os.path.exists(chapter_path):
            os.remove(chapter_path)

    full_description = (
        f"{blueprint['youtube_description']}\n\n"
        ""
    )
    video_id = upload_and_schedule_movie(
        video_path=final_movie,
        title=blueprint["youtube_title"],
        description=full_description,
        tags=blueprint["tags"],
        run_marker=run_marker,
    )

    # Keep the state resumable until local learning history is safely persisted.
    # If this process stops here, the next attempt finds the same YouTube upload
    # by its run marker and continues without creating a duplicate.
    checkpoint["state"] = "upload_verified"
    checkpoint["video_id"] = video_id
    _save_pipeline_checkpoint(checkpoint)

    save_used_topic(topic)
    checkpoint["state"] = "complete"
    checkpoint["run_succeeded"] = True
    _save_pipeline_checkpoint(checkpoint)
    print(f"[Success] YouTube video {video_id} verified and scheduled.")
    print("=== Daily Movie Pipeline Complete! ===")
if __name__ == "__main__":
    asyncio.run(main())
