import os
import json
import math
import re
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
from documentary_duration import (
    MIN_DOCUMENTARY_SECONDS,
    calculate_batch_count, normalize_target_minutes, validate_audio_duration,
)
from script_quality import normalize_narration_length, validate_narration_length
from recovery_policy import documentary_retry_delay, is_transient_visual_failure
from ai_retry_policy import is_daily_quota_exhausted
from segment_cache import voice_cache_signature, segment_cache_signature, cache_metadata_matches
from source_narration_fallback import build_source_backed_blocks

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")
client = True if GEMINI_API_KEY else None  # Gemini is called through REST to enforce the same short HTTP timeout.

TOTAL_BLOCKS = 0  # Set from the AI-selected runtime before any script generation.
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


def _verified_route_points(topic, documentary_info):
    """Return only pre-reviewed offline coordinates for a matched historical event."""
    try:
        with open(VERIFIED_MAPS_PATH, "r", encoding="utf-8") as handle:
            maps = json.load(handle)
    except (OSError, ValueError):
        return []
    haystack = (str(topic) + " " + str(documentary_info.get("documentary_title", "")) + " " + str(documentary_info.get("narrative_focus", ""))).lower()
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
_GROQ_RATE_LIMITED_FOR_RUN = False
_GEMINI_DAILY_QUOTA_EXHAUSTED = False

def _is_retryable_ai_error(exc):
    message = str(exc).lower()
    return any(marker in message for marker in (
        "503", "unavailable", "high demand", "429", "rate limit",
        "resource_exhausted", "temporarily", "timeout", "timed out",
        "502", "500", "504", "connection"
    ))


_GROQ_NEXT_REQUEST_AT = 0.0


def _compact_provider_prompt(prompt, max_chars=14500):
    """Bound free-tier request size before sending it to providers with strict TPM limits."""
    value = str(prompt or "")
    if len(value) <= max_chars:
        return value
    head = value[:max_chars - 900]
    tail = value[-700:]
    print(f"[AI Prompt Budget] Reduced provider prompt from {len(value)} to {len(head) + len(tail)} characters.")
    return head + "\n\n[Earlier context compacted to fit free-tier token limits.]\n\n" + tail


def call_groq_json(prompt):
    """Generate strict JSON with a bounded prompt and rotate models immediately on 429."""
    prompt = _compact_provider_prompt(prompt)
    global _GROQ_RATE_LIMITED_FOR_RUN
    if _GROQ_RATE_LIMITED_FOR_RUN:
        raise RuntimeError("Groq run-level circuit breaker is open after every configured model was rate-limited.")
    api_key = os.environ.get("GROQ_API_KEY")
    if not api_key:
        raise RuntimeError("GROQ_API_KEY is not configured; cannot use Groq fallback.")

    import requests

    global _GROQ_NEXT_REQUEST_AT
    primary_model = os.environ.get("GROQ_MODEL", "openai/gpt-oss-120b").strip()
    configured_fallbacks = os.environ.get("GROQ_FALLBACK_MODELS", "").split(",")
    # Qwen 3.8 is the current Groq free-tier text fallback after GPT-OSS.
    # Llama 3.3 70B is not a dependable Free-tier model.
    default_fallbacks = (
        "openai/gpt-oss-20b",
        "qwen/qwen3.8-27b",
    )
    models = []
    for candidate in (primary_model, *configured_fallbacks, *default_fallbacks):
        candidate = candidate.strip()
        if candidate and candidate not in models:
            models.append(candidate)

    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    errors = []
    rate_limited_models = []
    unavailable_models = []

    for model in models:
        # A 429 is model/provider capacity feedback, not a JSON-format problem.
        # Do not waste further requests trying alternate JSON formats on that model.
        model_rate_limited = False
        model_unavailable = False
        for mode_name, use_json_mode, request_prompt in (
            ("json_mode", True, prompt),
            ("plain_json", False, prompt + "\n\nReturn exactly one complete valid JSON object. No markdown or explanation."),
        ):
            payload = {
                "model": model,
                "messages": [
                    {"role": "system", "content": "Return one complete valid JSON object only. No markdown or commentary."},
                    {"role": "user", "content": request_prompt},
                ],
                "temperature": 0.1,
                "max_completion_tokens": 2048,
            }
            if use_json_mode:
                payload["response_format"] = {"type": "json_object"}

            wait_for_slot = _GROQ_NEXT_REQUEST_AT - time.monotonic()
            if wait_for_slot > 0:
                pass  # No provider pacing sleep: immediately fail over within the 3s attempt budget.
            try:
                response = requests.post(
                    "https://api.groq.com/openai/v1/chat/completions",
                    headers=headers, json=payload, timeout=(1, 2),
                )
                _GROQ_NEXT_REQUEST_AT = time.monotonic()
            except Exception as exc:
                errors.append(f"{model}/{mode_name}: {type(exc).__name__}: {exc}")
                continue

            if response.status_code == 429:
                errors.append(f"{model}/{mode_name}: HTTP 429; switching model without waiting")
                rate_limited_models.append(model)
                model_rate_limited = True
                break
            if response.status_code in (500, 502, 503, 504):
                errors.append(f"{model}/{mode_name}: HTTP {response.status_code}")
                continue
            if not response.ok:
                detail = (response.text or response.reason or "")[:500]
                errors.append(f"{model}/{mode_name}: HTTP {response.status_code}: {detail}")
                # Retired or inaccessible models cannot be repaired by changing JSON mode.
                if response.status_code in (400, 404) and any(
                    marker in detail.lower()
                    for marker in ("model_not_found", "does not exist", "do not have access")
                ):
                    model_unavailable = True
                    break
                # JSON-mode incompatibility is the one case where plain JSON is useful.
                continue

            try:
                result = response.json()
                choices = result.get("choices") or []
                content = (choices[0].get("message") or {}).get("content") if choices else None
                if isinstance(content, list):
                    content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
                parsed = parse_json_response(content)
                if not isinstance(parsed, dict):
                    raise ValueError("Groq JSON response must be an object.")
                print(f"[AI Fallback] Groq model {model} returned valid JSON via {mode_name}.")
                return parsed
            except Exception as exc:
                errors.append(f"{model}/{mode_name}: invalid JSON: {type(exc).__name__}: {exc}")
                # Try the plain JSON prompt on this same model, then rotate.

        if model_rate_limited:
            print(f"[Groq Rate Limit] {model} returned HTTP 429; immediately trying the next configured model.")
            continue
        if model_unavailable:
            unavailable_models.append(model)
            print(f"[Groq Model] {model} is unavailable to this account; skipping its remaining request formats.")
            continue

    if rate_limited_models:
        if len(rate_limited_models) + len(unavailable_models) == len(models):
            _GROQ_RATE_LIMITED_FOR_RUN = True
            print("[Groq Circuit Breaker] All eligible configured models are rate-limited; bypassing Groq for the remainder of this run.")
        raise RuntimeError(
            "Groq rate-limited every attempted model; no configured model could accept the narration request. "
            "Models: " + ", ".join(rate_limited_models) + ". Details: " + " | ".join(errors[-8:])
        )
    raise RuntimeError("Groq JSON generation failed across configured model fallbacks. " + " | ".join(errors[-8:]))



def call_huggingface_json(prompt):
    """Try Hugging Face inference router as a bounded fallback."""
    prompt = _compact_provider_prompt(prompt)
    api_key = os.environ.get("HF_TOKEN") or os.environ.get("HUGGINGFACEHUB_API_TOKEN")
    if os.environ.get("HF_FREE_CREDITS_CONFIRMED", "false").strip().lower() != "true":
        raise RuntimeError("Hugging Face router skipped: free inference credits are not confirmed; paid inference is disabled by default.")
    if not api_key:
        raise RuntimeError("HF_TOKEN is not configured; cannot use Hugging Face fallback.")
    import requests
    models = [x.strip() for x in os.environ.get("HF_FALLBACK_MODELS", "Qwen/Qwen2.5-7B-Instruct;meta-llama/Llama-3.1-8B-Instruct").replace(",", ";").split(";") if x.strip()]
    errors = []
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    for model in models:
        try:
            response = requests.post("https://router.huggingface.co/v1/chat/completions", headers=headers, json={"model": model, "messages": [{"role": "system", "content": "Return one complete valid JSON object only."}, {"role": "user", "content": prompt}], "temperature": 0.1, "max_tokens": 2048}, timeout=(1, 2))
            if response.status_code == 429 or response.status_code in (500, 502, 503, 504):
                errors.append(f"{model}: HTTP {response.status_code}")
                continue
            if not response.ok:
                errors.append(f"{model}: HTTP {response.status_code}")
                continue
            payload = response.json()
            choices = payload.get("choices") or []
            content = (choices[0].get("message") or {}).get("content") if choices else None
            parsed = parse_json_response(content)
            if not isinstance(parsed, dict):
                raise ValueError("Hugging Face JSON response must be an object.")
            print(f"[AI Fallback] Hugging Face model {model} returned valid JSON.")
            return parsed
        except Exception as exc:
            errors.append(f"{model}: {type(exc).__name__}: {exc}")
    raise RuntimeError("Hugging Face inference failed. " + " | ".join(errors[-6:]))

def call_free_text_json(prompt):
    """Use Groq then Hugging Face as configured fallbacks after Gemini."""
    prompt = _compact_provider_prompt(prompt)
    errors = []
    for provider_name, provider in (("Groq", call_groq_json), ("Hugging Face", call_huggingface_json)):
        try:
            return provider(prompt)
        except Exception as exc:
            errors.append(f"{provider_name}: {exc}")
            print(f"[AI Fallback] {provider_name} unavailable: {exc}")
    raise RuntimeError("Groq and Hugging Face text generation failed. " + " | ".join(errors))

def call_gemini_json_with_retry(prompt, max_retries=1):
    """Call Gemini REST directly with a 1s connect / 2s read timeout."""
    global _GEMINI_DAILY_QUOTA_EXHAUSTED
    if not GEMINI_API_KEY or client is None:
        print("[Gemini] No Gemini API key configured; skipping to Groq and Hugging Face fallbacks.")
        return call_free_text_json(prompt)
    if _GEMINI_DAILY_QUOTA_EXHAUSTED:
        print("[Gemini Circuit Breaker] Daily free-tier quota is exhausted; skipping Gemini.")
        return call_free_text_json(prompt)

    last_error = None
    try:
        import requests
        endpoint = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{GEMINI_MODEL}:generateContent"
        )
        response = requests.post(
            endpoint,
            params={"key": GEMINI_API_KEY},
            json={
                "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                "generationConfig": {
                    "responseMimeType": "application/json",
                    "temperature": 0.2,
                },
            },
            timeout=(1, 2),
        )
        if response.status_code == 429 or (
            response.status_code == 403 and "quota" in (response.text or "").lower()
        ):
            _GEMINI_DAILY_QUOTA_EXHAUSTED = True
            raise RuntimeError(f"Gemini daily/free quota exhausted: HTTP {response.status_code}")
        if not response.ok:
            raise RuntimeError(
                f"Gemini REST request failed: HTTP {response.status_code}: "
                f"{(response.text or response.reason or '')[:500]}"
            )
        payload = response.json()
        candidates = payload.get("candidates") or []
        parts = ((candidates[0].get("content") or {}).get("parts") or []) if candidates else []
        response_text = "".join(
            str(part.get("text", "")) for part in parts if isinstance(part, dict)
        )
        parsed = parse_json_response(response_text)
        if not isinstance(parsed, dict):
            raise ValueError("Gemini JSON response must be an object.")
        print("[Gemini] REST JSON generation succeeded; connect/read timeouts are 1s/2s.")
        return parsed
    except Exception as exc:
        last_error = exc
        print(f"[Gemini] One bounded attempt failed; immediately failing over: {exc}")

    print("[AI Fallback] Switching from Gemini to Groq, then Hugging Face fallback.")
    try:
        return call_free_text_json(prompt)
    except Exception as fallback_error:
        raise RuntimeError(
            "Gemini, Groq and Hugging Face text generation failed. "
            f"Gemini error: {last_error}; fallback error: {fallback_error}"
        ) from fallback_error

def generate_movie_blueprint(used_topics, learning_brief):
    prompt = f"""
You are an elite documentary director planning one continuous global English history documentary. First assess the topic's genuine historical scope, then choose its natural runtime of at least 5 minutes; there is no configured upper duration cap. Do not default to a fixed duration.
Never repeat or overlap with these already covered topics: {json.dumps(used_topics[-50:])}
Measured channel performance:
{learning_brief[:12000]}
Use measured evidence to improve topic selection, title clarity, opening promise, pacing and visual variety. Historical accuracy comes first.
Choose one deeply fascinating, sprawling global historical mystery or forgotten civilization/event.
Return strict JSON with exactly these fields:
{{
 "topic":"Exact unique topic name",
 "youtube_title":"Cinematic documentary title under 90 characters",
 "youtube_description":"Engaging three-paragraph English summary for global viewers",
 "tags":["history documentary","unsolved mysteries","sleep documentary","ancient history"],
 "documentary":{{
   "documentary_title":"Full documentary title",
   "narrative_focus":"Complete continuous historical arc from origins through events, evidence, interpretations, consequences and unresolved questions",
   "target_duration_minutes":null
 }}
}}
Replace target_duration_minutes with an integer of at least 5. Choose it from the topic's real historical depth, number of independently meaningful events, surviving evidence and consequences. There is no configured maximum runtime. Do not stretch the story with repetition or filler. Do not return headings, titled divisions, episode splits, or multi-part structure. This is one uninterrupted narrative.
"""
    return call_gemini_json_with_retry(prompt)

def _validate_documentary_script(data):
    """Validate complete or explicitly checkpointed partial documentary scripts."""
    global TOTAL_BLOCKS
    if not isinstance(data, dict) or not isinstance(data.get("blocks"), list):
        raise ValueError("Documentary script response must contain a blocks array.")
    is_partial = bool(data.get("partial"))
    closing = "The surviving evidence does not answer every question. It does, however, show how these events shaped the world that followed. This is where the documented story ends, with the evidence we have and the questions history still leaves open."
    if is_partial and data.get("ending_appended") and data["blocks"]:
        final_narration = str(data["blocks"][-1]["segments"][-1].get("narration") or "")
        if final_narration.endswith(closing):
            data["blocks"][-1]["segments"][-1]["narration"] = final_narration[:-len(closing)].rstrip()
    if is_partial:
        minimum_blocks = calculate_batch_count(5)
        if len(data["blocks"]) < minimum_blocks:
            raise ValueError(f"Partial script has {len(data['blocks'])} blocks; at least {minimum_blocks} are required for a five-minute documentary.")
        TOTAL_BLOCKS = len(data["blocks"])
        print(f"[Recovery] Accepting {TOTAL_BLOCKS} validated narration batches as a partial documentary.")
    elif len(data["blocks"]) != TOTAL_BLOCKS:
        raise ValueError(f"Expected {TOTAL_BLOCKS} script blocks, received {len(data['blocks'])}.")
    total_segments = 0
    for block_index, block in enumerate(data["blocks"], start=1):
        if not isinstance(block, dict) or int(block.get("block_num", 0)) != block_index:
            raise ValueError(f"Documentary narration batch sequence is invalid at batch {block_index}.")
        segments = block.get("segments")
        if not isinstance(segments, list) or len(segments) != 3:
            raise ValueError(f"Block {block_index} must contain exactly 3 visual segments.")
        for segment_index, segment in enumerate(segments, start=1):
            if not isinstance(segment, dict) or not str(segment.get("narration", "")).strip():
                raise ValueError(f"Block {block_index}, segment {segment_index} has no narration.")
            segment["narration"] = normalize_narration_length(
                segment["narration"], f"documentary script batch {block_index}, segment {segment_index}"
            )
            validate_narration_length(
                segment["narration"], f"documentary script batch {block_index}, segment {segment_index}"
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
    if is_partial and not data.get("ending_appended"):
        data["blocks"][-1]["segments"][-1]["narration"] = str(data["blocks"][-1]["segments"][-1]["narration"]).rstrip() + " " + closing
        data["ending_appended"] = True
        print("[Recovery] Added a neutral, fact-safe closing narration to the partial documentary.")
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
                pass  # Immediate failover; no retry sleep.
        if last_error is not None:
            raise ValueError(
                f"Block {block_num}, segment {segment_index} could not be repaired "
                f"to 58–60 words after 3 targeted attempts: {last_error}"
            ) from last_error
    return block


def _validate_documentary_block(data, expected_block_num):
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
            segment["narration"], f"documentary batch {expected_block_num}, segment {segment_index}"
        )
        validate_narration_length(
            segment["narration"], f"documentary batch {expected_block_num}, segment {segment_index}"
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


def _coverage_index(blocks, max_items=100):
    """Build a compact, spread-out index of previously covered subjects for later prompts."""
    entries = []
    for block_index, block in enumerate(blocks, start=1):
        for segment in block.get("segments", []):
            subject = " ".join(str(segment.get("visual_query") or "").split())
            if subject:
                entries.append(f"B{block_index}: {subject[:130]}")
    if len(entries) <= max_items:
        selected = entries
    else:
        indexes = sorted({round(i * (len(entries) - 1) / (max_items - 1)) for i in range(max_items)})
        selected = [entries[index] for index in indexes]
    return " | ".join(selected)


def _narration_ngrams(text, size=3):
    words = re.findall(r"[a-z0-9']+", str(text or "").lower())
    return set(tuple(words[index:index + size]) for index in range(max(0, len(words) - size + 1)))


def _validate_narration_novelty(existing_blocks, candidate_block, block_num):
    """Reject exact or strongly overlapping narration before a batch is checkpointed."""
    previous = []
    for block in existing_blocks:        previous.extend(
            " ".join(str(segment.get("narration") or "").lower().split())
            for segment in block.get("segments", [])
        )
    previous_exact = set(previous)
    previous_ngrams = [_narration_ngrams(text) for text in previous]
    for segment_index, segment in enumerate(candidate_block.get("segments", []), start=1):
        narration = " ".join(str(segment.get("narration") or "").lower().split())
        if narration in previous_exact:
            raise ValueError(
                f"Documentary batch {block_num}, segment {segment_index} duplicates an earlier narration segment."
            )
        grams = _narration_ngrams(narration)
        for prior_grams in previous_ngrams:
            if not grams or not prior_grams:
                continue
            overlap = len(grams & prior_grams) / max(1, min(len(grams), len(prior_grams)))
            if overlap >= 0.78:
                raise ValueError(
                    f"Documentary batch {block_num}, segment {segment_index} substantially repeats earlier narration."
                )
        previous_exact.add(narration)
        previous_ngrams.append(grams)


def generate_documentary_script(topic, documentary_info, prev_hook, learning_brief):
    """Generate and checkpoint the dynamically sized narration batches for one continuous film."""
    global TOTAL_BLOCKS
    lessons = (learning_brief or "")[:1200]
    progress_path = os.path.join(WORK_DIR, "documentary_script_progress.json")
    blocks = []
    if os.path.exists(progress_path):
        try:
            with open(progress_path, "r", encoding="utf-8") as handle:
                saved = json.load(handle)
            if (saved.get("topic") == topic
                    and saved.get("target_duration_minutes") == documentary_info["target_duration_minutes"]
                    and isinstance(saved.get("blocks"), list)):
                for item in saved["blocks"]:
                    blocks.append(_validate_documentary_block(item, len(blocks) + 1))
                print(f"[Checkpoint] Resuming {len(blocks)} validated narration batches.")
        except Exception as exc:
            print(f"[Checkpoint] Discarding invalid script progress: {exc}")
            blocks = []
    for block_num in range(len(blocks) + 1, TOTAL_BLOCKS + 1):
        continuity = str(blocks[-1]["segments"][-1]["narration"]).strip()[-900:] if blocks else str(prev_hook or "")[:900]
        coverage_index = _coverage_index(blocks, max_items=40)
        prompt = f"""
Create only internal narration batch {block_num} of {TOTAL_BLOCKS} for one continuous factual cinematic English history documentary.
The AI-selected target runtime is {documentary_info['target_duration_minutes']} minutes. These are invisible production batches, not titled sections.
Film: "{topic}"
Full documentary title: "{documentary_info['documentary_title']}"
Continuous narrative focus: "{documentary_info['narrative_focus']}"
Previous narration ending to continue naturally from: "{continuity}"
Previously covered subjects and events (do not repeat): {coverage_index}
Measured performance lessons: {lessons}
Return one JSON object only:
{{"block":{{"block_num":{block_num},"segments":[
{{"narration":"...","emotion":"suspense","visual_type":"BROLL","visual_query":"...","route_points":[]}},
{{"narration":"...","emotion":"dramatic","visual_type":"VFX_SCENE","visual_query":"...","route_points":[]}},
{{"narration":"...","emotion":"solemn","visual_type":"MAP","visual_query":"...","route_points":[]}}
]}}}}
Exactly three complete segments. Every narration must contain 58–60 spoken words. Write natural spoken English with varied sentence lengths and meaningful pauses. Each visual_query must describe a specific historically grounded shot: period-accurate subject, setting, clothing/objects, action, framing and lighting. Vary compositions. Use route coordinates only when verified; otherwise []. Segment three ends with a curiosity hook that flows directly into the next batch. Across the entire film, do not repeat historical events, claims, anecdotes or explanations already covered in earlier batches. Add only distinct, relevant, fact-grounded material needed for the selected runtime. No headings, invented facts, quotations or dates. Do not write other batches.
"""
        last_error = None
        for attempt in range(1, 4):
            try:
                block = _validate_documentary_block(call_gemini_json_with_retry(prompt), block_num)
                _validate_narration_novelty(blocks, block, block_num)
                blocks.append(block)
                _atomic_json_write(progress_path, {"topic": topic, "target_duration_minutes": documentary_info["target_duration_minutes"], "blocks": blocks, "validated_blocks": len(blocks)})
                print(f"[Documentary] Narration batch {block_num}/{TOTAL_BLOCKS} validated.")
                last_error = None
                break
            except Exception as exc:
                last_error = exc
                print(f"[Documentary] Batch {block_num}/{TOTAL_BLOCKS} attempt {attempt}/3 failed: {type(exc).__name__}: {exc}")
                if any(marker in str(exc) for marker in ("All configured free text providers failed", "Gemini, Groq and Hugging Face text generation failed")):
                    print("[Provider Recovery] No free text provider is available; keeping the validated checkpoint.")
                    break
                if attempt < 3:
                    pass  # Immediate failover; no retry sleep.
        if last_error is not None:
            if any(marker in str(last_error) for marker in ("All configured free text providers failed", "Gemini, Groq and Hugging Face text generation failed")):
                if len(blocks) >= calculate_batch_count(5):
                    TOTAL_BLOCKS = len(blocks)
                    partial = {"topic": topic, "target_duration_minutes": documentary_info["target_duration_minutes"], "blocks": blocks, "validated_blocks": len(blocks), "partial": True}
                    _atomic_json_write(progress_path, partial)
                    print(f"[Partial Recovery] Provider quota failed at batch {block_num}; preserving {len(blocks)} complete batches for a coherent minimum-length film.")
                    return partial
                try:
                    print("[Source Recovery] All configured free LLM providers are unavailable; switching to attributed source-backed narration.")
                    fallback = build_source_backed_blocks(topic, documentary_info, existing_blocks=blocks)
                    fallback = _validate_documentary_script(fallback)
                    _atomic_json_write(progress_path, fallback)
                    print(f"[Source Recovery] Five-minute minimum reached with {len(fallback['blocks'])} validated batches.")
                    return fallback
                except Exception as source_error:
                    print(f"[Source Recovery] Safe source-backed fallback could not complete: {type(source_error).__name__}: {source_error}")
                    raise RuntimeError(
                        f"NON_RETRYABLE_PROVIDER_FAILURE: free providers unavailable and source-backed recovery failed; "
                        f"{len(blocks)} validated batches remain checkpointed. Source error: {source_error}"
                    ) from source_error
            raise RuntimeError(f"Documentary narration batch {block_num} failed after three attempts: {last_error}") from last_error
    result = _validate_documentary_script({"blocks": blocks})
    if os.path.exists(progress_path):
        os.remove(progress_path)
    print(f"[Documentary] Script validated: {TOTAL_BLOCKS} batches and {TOTAL_BLOCKS * 3} continuous narration segments.")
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
            await asyncio.wait_for(communicate.save(out_mp3), timeout=3.0)
            if os.path.exists(out_mp3) and os.path.getsize(out_mp3) > 1000:
                print(
                    f"[Narration] Emotion profile={emotion}; voice={voice}; "
                    f"rate={rate}; pitch={pitch}."
                )
                return
        except Exception as e:
            print(f"[TTS Retry {attempt + 1}/3] {e}")
            await asyncio.sleep(0)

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


async def build_documentary(documentary_info, topic, prev_hook, learning_brief):
    """Render all sequential narration segments into one continuous documentary MP4."""
    final_path = "continuous_documentary.mp4"
    script_cache = os.path.join(WORK_DIR, "documentary_script.json")
    if os.path.exists(script_cache):
        try:
            with open(script_cache, "r", encoding="utf-8") as handle:
                script_data = _validate_documentary_script(json.load(handle))
            print("[Checkpoint] Reusing saved continuous documentary script.")
        except Exception as exc:
            print(f"[Checkpoint] Saved script invalid; regenerating: {exc}")
            script_data = generate_documentary_script(topic, documentary_info, prev_hook, learning_brief)
    else:
        script_data = _validate_documentary_script(generate_documentary_script(topic, documentary_info, prev_hook, learning_brief))
    _atomic_json_write(script_cache, script_data)

    global TOTAL_BLOCKS
    completed_segments = set()
    voice_semaphore = asyncio.Semaphore(3)

    async def prepare_voice_track(narration_text, emotion, voice_path):
        async with voice_semaphore:
            await synthesize_emotional_voice(narration_text, emotion, voice_path)
            _atomic_json_write(f"{voice_path}.meta.json", {"signature": voice_cache_signature(narration_text, emotion)})

    min_blocks = calculate_batch_count(5)

    # Preflight TTS duration and extend only when needed to reach the five-minute minimum.
    while True:
        completed_segments = set()
        voice_tasks = []
        preflight_counter = 0
        for block in script_data["blocks"]:
            for segment in block["segments"]:
                preflight_counter += 1
                prefix = os.path.join(WORK_DIR, f"segment_{preflight_counter:03d}")
                voice_path = resolve_audio_path(f"{prefix}_voice.mp3", allow_missing=True)
                voice_meta = f"{voice_path}.meta.json"
                merged = f"{prefix}_merged.mp4"
                merged_meta = f"{merged}.meta.json"
                signature = segment_cache_signature(segment, topic, documentary_info["documentary_title"])
                if os.path.exists(merged) and is_valid_video(merged) and cache_metadata_matches(merged_meta, signature):
                    completed_segments.add(preflight_counter)
                    continue
                for stale in (merged, merged_meta):
                    if os.path.exists(stale):
                        os.remove(stale)
                voice_signature = voice_cache_signature(segment["narration"], segment.get("emotion", "solemn"))
                voice_exists = os.path.isfile(voice_path) and os.path.getsize(voice_path) > 1000
                if not voice_exists or not cache_metadata_matches(voice_meta, voice_signature):
                    root, _ = os.path.splitext(voice_path)
                    for stale in (root + ".mp3", root + ".wav", voice_meta):
                        if os.path.exists(stale):
                            os.remove(stale)
                    voice_tasks.append(prepare_voice_track(segment["narration"], segment.get("emotion", "solemn"), voice_path))
        if voice_tasks:
            print(f"[Narration] Preparing {len(voice_tasks)} missing voice tracks (concurrency=3).")
            await asyncio.gather(*voice_tasks)
        pre_render_audio_seconds = 0.0
        measured_segment_count = 0
        for block in script_data["blocks"]:
            for segment in block["segments"]:
                measured_segment_count += 1
                prefix = os.path.join(WORK_DIR, f"segment_{measured_segment_count:03d}")
                voice_path = resolve_audio_path(f"{prefix}_voice.mp3", allow_missing=True)
                merged_path = f"{prefix}_merged.mp4"
                if measured_segment_count in completed_segments:
                    pre_render_audio_seconds += get_audio_duration(merged_path)
                else:
                    if not os.path.isfile(voice_path) or os.path.getsize(voice_path) <= 1000:
                        raise RuntimeError(f"[Duration Preflight] Missing synthesized narration for segment {measured_segment_count}.")
                    pre_render_audio_seconds += get_audio_duration(voice_path)

        if pre_render_audio_seconds < MIN_DOCUMENTARY_SECONDS:
            average_segment_seconds = pre_render_audio_seconds / max(1, measured_segment_count)
            needed_segments = math.ceil((MIN_DOCUMENTARY_SECONDS * 1.03) / max(1.0, average_segment_seconds))
            expanded_blocks = max(TOTAL_BLOCKS + 1, math.ceil(needed_segments / 3))
            if expanded_blocks <= TOTAL_BLOCKS:
                raise RuntimeError("[Duration Preflight] Unable to expand narration batches safely.")
            print(f"[Duration Auto-Expansion] Actual narration is {pre_render_audio_seconds / 60:.1f} minutes; expanding {TOTAL_BLOCKS} to {expanded_blocks} batches.")
            TOTAL_BLOCKS = expanded_blocks
            _atomic_json_write(os.path.join(WORK_DIR, "duration_plan.json"), {
                "target_duration_minutes": documentary_info["target_duration_minutes"],
                "batch_count": TOTAL_BLOCKS,
            })
            previous_block_count = len(script_data["blocks"])
            script_data = generate_documentary_script(topic, documentary_info, prev_hook, learning_brief)
            if script_data.get("partial") and len(script_data["blocks"]) <= previous_block_count:
                raise RuntimeError("[Duration Preflight] Provider fallback could not add enough narration to reach the five-minute minimum; refusing an undersized upload.")
            script_data = _validate_documentary_script(script_data)
            _atomic_json_write(script_cache, script_data)
            continue

        validate_audio_duration(pre_render_audio_seconds)
        print(f"[Duration Preflight] Measured {pre_render_audio_seconds / 60.0:.1f} minutes of real narration audio across {measured_segment_count} segments.")
        break

    progress_path = os.path.join(WORK_DIR, "documentary_script_progress.json")
    if os.path.exists(progress_path):
        os.remove(progress_path)

    segment_files = []
    last_narration = prev_hook
    segment_index = 0
    for block in script_data["blocks"]:
        for segment in block["segments"]:
            segment_index += 1
            prefix = os.path.join(WORK_DIR, f"segment_{segment_index:03d}")
            voice_mp3 = resolve_audio_path(f"{prefix}_voice.mp3", allow_missing=True)
            raw_video = f"{prefix}_visual.mp4"
            final_segment = f"{prefix}_merged.mp4"
            narration = str(segment["narration"]).strip()
            last_narration = narration
            if segment_index in completed_segments:
                print(f"[Checkpoint] Reusing documentary segment {segment_index}/{TOTAL_BLOCKS * 3}.")
                segment_files.append(final_segment)
                continue
            if not os.path.isfile(resolve_audio_path(voice_mp3, allow_missing=True)) or os.path.getsize(resolve_audio_path(voice_mp3, allow_missing=True)) <= 1000:
                await synthesize_emotional_voice(narration, segment.get("emotion", "solemn"), voice_mp3)
            voice_mp3 = resolve_audio_path(voice_mp3)
            duration = max(3.0, get_audio_duration(voice_mp3) + 0.35)
            visual_type = segment.get("visual_type", "VFX_SCENE")
            visual_query = " ".join((str(topic), str(documentary_info["documentary_title"]), str(segment.get("visual_query", ""))))
            visual_attempts = []
            if visual_type == "MAP":
                points = _verified_route_points(topic, documentary_info)
                visual_attempts.append(("verified route map", lambda: render_map_animation(points, duration, raw_video)))
                visual_attempts.append(("historical still with camera movement", lambda: generate_25d_parallax_vfx(visual_query, duration, raw_video)))
            elif visual_type == "BROLL":
                visual_attempts.append(("public archival video", lambda: fetch_free_archival_video(visual_query, duration, raw_video)))
                visual_attempts.append(("historical still with camera movement", lambda: generate_25d_parallax_vfx(visual_query, duration, raw_video)))
            elif visual_type == "AI_MOTION":
                visual_attempts.append(("public archival video", lambda: fetch_free_archival_video(visual_query, duration, raw_video)))
                visual_attempts.append(("historical still with movement", lambda: generate_ai_motion_clip(visual_query, duration, raw_video)))
            else:
                visual_attempts.append(("historical still with camera movement", lambda: generate_25d_parallax_vfx(visual_query, duration, raw_video)))
            visual_attempts.append(("subject-matched illustrated 2D animation", lambda: render_illustrated_2d_animation(visual_query, duration, raw_video)))

            diagnostics = []
            ready_visual = None
            for visual_name, renderer in visual_attempts:
                try:
                    candidate = renderer()
                    if candidate and is_valid_video(candidate):
                        global_check = "archival" in visual_name or "route map" in visual_name
                        if not claim_unique_rendered_visual(candidate, f"documentary-segment-{segment_index}:{visual_name}", check_global_duplicates=global_check):
                            diagnostics.append(f"{visual_name}:duplicate_or_near_duplicate")
                            try:
                                os.remove(candidate)
                            except OSError:
                                pass
                            continue
                        ready_visual = candidate
                        print(f"[Visual Recovery] {visual_name} renderer succeeded with fresh frame fingerprints.")
                        break
                    diagnostics.append(f"{visual_name}:empty_or_invalid_video")
                except Exception as exc:
                    diagnostics.append(f"{visual_name}:{type(exc).__name__}:{str(exc)[:220]}")
            if not ready_visual:
                replacement_prompt = f"""
Replace one failed documentary narration segment with a new, fact-grounded segment that continues the same story.
Return one JSON object only with fields narration, emotion, visual_type, visual_query, route_points.
The narration must contain 58–60 spoken words, preserve historical accuracy, avoid repeating the failed line, and connect naturally to the surrounding story.
Allowed visual_type values: BROLL, AI_MOTION, VFX_SCENE, MAP. Use MAP only with two or more verified route coordinates; otherwise use VFX_SCENE.
Topic: {topic}
Documentary: {documentary_info["documentary_title"]}
Previous narration context: {last_narration[-700:]}
Failed narration to replace: {narration}
Renderer failure diagnostics: {"; ".join(diagnostics)[:1200]}
"""
                replacement = call_gemini_json_with_retry(replacement_prompt)
                if isinstance(replacement, dict) and isinstance(replacement.get("segment"), dict):
                    replacement = replacement["segment"]
                if not isinstance(replacement, dict):
                    raise RuntimeError("Replacement narration response was not a JSON object.")
                replacement_text = " ".join(str(replacement.get("narration") or "").split())
                if not 58 <= len(replacement_text.split()) <= 60:
                    raise RuntimeError("Replacement narration did not meet the 58–60 word validation.")
                validate_narration_length(replacement_text, f"replacement documentary segment {segment_index}")
                segment["narration"] = replacement_text
                segment["emotion"] = replacement.get("emotion") if replacement.get("emotion") in {"suspense", "dramatic", "solemn"} else "solemn"
                segment["visual_type"] = replacement.get("visual_type") if replacement.get("visual_type") in {"MAP", "BROLL", "AI_MOTION", "VFX_SCENE"} else "VFX_SCENE"
                segment["visual_query"] = str(replacement.get("visual_query") or f"Historically accurate illustrated scene about {topic}")[:700]
                segment["route_points"] = replacement.get("route_points") if isinstance(replacement.get("route_points"), list) else []
                if segment["visual_type"] != "MAP":
                    segment["route_points"] = []
                narration = replacement_text
                last_narration = narration
                _atomic_json_write(script_cache, script_data)
                await synthesize_emotional_voice(narration, segment["emotion"], voice_mp3)
                duration = max(3.0, get_audio_duration(resolve_audio_path(voice_mp3)) + 0.35)
                replacement_query = " ".join((str(topic), str(documentary_info["documentary_title"]), segment["visual_query"]))
                replacement_renderers = (
                    ("replacement illustrated 2D scene", lambda: render_illustrated_2d_animation(replacement_query, duration, raw_video)),
                    ("replacement historical still with camera movement", lambda: generate_25d_parallax_vfx(replacement_query, duration, raw_video)),
                )
                for replacement_name, replacement_renderer in replacement_renderers:
                    try:
                        candidate = replacement_renderer()
                        if candidate and is_valid_video(candidate) and claim_unique_rendered_visual(candidate, f"documentary-segment-{segment_index}:{replacement_name}", check_global_duplicates=False):
                            ready_visual = candidate
                            print(f"[Visual Recovery] Failed line replaced with new narration and {replacement_name}.")
                            break
                    except Exception as replacement_error:
                        diagnostics.append(f"{replacement_name}:{type(replacement_error).__name__}:{str(replacement_error)[:180]}")
                if not ready_visual:
                    diagnostic_text = "; ".join(diagnostics)
                    raise RuntimeError(f"VISUAL_RENDERERS_FAILED_AFTER_REPLACEMENT: segment {segment_index}; {diagnostic_text}")

            sfx = resolve_audio_path("assets/sfx_map.mp3" if visual_type == "MAP" else "assets/sfx_whoosh.mp3", allow_missing=True)
            if os.path.exists(sfx) and os.path.getsize(sfx) > 1000:
                subprocess.run(["ffmpeg","-y","-i",ready_visual,"-i",voice_mp3,"-i",sfx,"-filter_complex","[1:a]aresample=44100,aformat=channel_layouts=stereo,apad[v];[2:a]aresample=44100,aformat=channel_layouts=stereo,volume=0.25[s];[v][s]amix=inputs=2:duration=first[a]","-map","0:v","-map","[a]","-c:v","copy","-c:a","aac","-ar","44100","-ac","2","-b:a","192k","-t",str(duration),final_segment],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            else:
                subprocess.run(["ffmpeg","-y","-i",ready_visual,"-i",voice_mp3,"-filter_complex","[1:a]aresample=44100,aformat=channel_layouts=stereo[a]","-map","0:v","-map","[a]","-c:v","copy","-c:a","aac","-ar","44100","-ac","2","-b:a","192k","-t",str(duration),final_segment],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            if not is_valid_video(final_segment):
                raise RuntimeError(f"Documentary segment {segment_index} failed audio/video mux validation.")
            _atomic_json_write(f"{final_segment}.meta.json", {"signature": segment_cache_signature(segment, topic, documentary_info["documentary_title"])})
            segment_files.append(final_segment)
            for temp in (voice_mp3, raw_video):
                if os.path.exists(temp):
                    os.remove(temp)

    expected_segments = TOTAL_BLOCKS * 3
    if len(segment_files) != expected_segments:
        raise RuntimeError(f"Documentary assembly expected {expected_segments} valid segments; received {len(segment_files)}.")
    concat_list = os.path.join(WORK_DIR, "documentary_segments.txt")
    with open(concat_list, "w", encoding="utf-8") as handle:
        for path in segment_files:
            handle.write(f"file '{os.path.abspath(path)}'\n")
    raw_documentary = os.path.join(WORK_DIR, "documentary_raw.mp4")
    subprocess.run(["ffmpeg","-y","-f","concat","-safe","0","-i",concat_list,"-c","copy",raw_documentary],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    music = resolve_audio_path("assets/bgm_dark.mp3", allow_missing=True)
    if os.path.exists(music) and os.path.getsize(music) > 5000:
        subprocess.run(["ffmpeg","-y","-i",raw_documentary,"-stream_loop","-1","-i",music,"-filter_complex","[1:a]aresample=44100,aformat=channel_layouts=stereo,volume=0.16[bgm];[bgm][0:a]sidechaincompress=threshold=0.02:ratio=6:attack=200:release=1000[ducked];[0:a][ducked]amix=inputs=2:duration=first[outa]","-map","0:v","-map","[outa]","-c:v","copy","-c:a","aac","-ar","44100","-ac","2","-b:a","192k",final_path],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        os.remove(raw_documentary)
    else:
        os.replace(raw_documentary, final_path)
    for path in segment_files:
        if os.path.exists(path):
            os.remove(path)
    return final_path, get_audio_duration(final_path), last_narration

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
        raise ValueError("Documentary blueprint must be a JSON object.")
    required = ("topic", "youtube_title", "youtube_description", "tags", "documentary")
    if set(blueprint) != set(required):
        raise ValueError("Blueprint must contain only topic, YouTube metadata, tags and documentary metadata.")
    if not str(blueprint["topic"]).strip() or not str(blueprint["youtube_title"]).strip() or not str(blueprint["youtube_description"]).strip():
        raise ValueError("Documentary topic, YouTube title and description cannot be empty.")
    info = blueprint["documentary"]
    if not isinstance(info, dict) or set(info) != {"documentary_title", "narrative_focus", "target_duration_minutes"}:
        raise ValueError("Documentary metadata must contain title, narrative focus and target duration.")
    if not str(info["documentary_title"]).strip() or not str(info["narrative_focus"]).strip():
        raise ValueError("Documentary title and narrative focus cannot be empty.")
    try:
        target_minutes = int(info["target_duration_minutes"])
    except (TypeError, ValueError) as exc:        raise ValueError("AI-selected target_duration_minutes must be a numeric minute value of at least 5.") from exc
    target_minutes = normalize_target_minutes(target_minutes)
    info["target_duration_minutes"] = target_minutes
    if not isinstance(blueprint["tags"], list):
        raise ValueError("Documentary tags must be a list.")
    return blueprint

async def main():
    os.makedirs(WORK_DIR, exist_ok=True)
    checkpoint = _load_pipeline_checkpoint()
    current_run_id = str(os.environ.get("GITHUB_RUN_ID", "local-run"))
    recovery_source_id = str(os.environ.get("RECOVERY_SOURCE_RUN_ID", "0") or "0")
    checkpoint_run_id = str(checkpoint.get("run_marker") or "")
    checkpoint_state = str(checkpoint.get("state") or "")
    if recovery_source_id not in {"", "0"} and checkpoint_run_id != recovery_source_id:
        raise RuntimeError(f"[Recovery] Checkpoint mismatch: requested {recovery_source_id!r}, found {checkpoint_run_id or 'none'!r}.")
    if recovery_source_id in {"", "0"} and checkpoint_run_id and checkpoint_run_id != current_run_id:
        raise RuntimeError(f"[Checkpoint] Refusing checkpoint from another workflow run: {checkpoint_run_id!r}.")
    if checkpoint_state == "complete":
        if checkpoint.get("pipeline_version") != 3:
            raise RuntimeError("[Recovery] Completed checkpoint was created by the legacy segmented pipeline; it cannot verify this continuous documentary build.")
        if not checkpoint.get("video_id"):
            raise RuntimeError("[Recovery] Completed checkpoint has no verified YouTube video ID.")
        print(f"[Recovery] Continuous documentary upload {checkpoint['video_id']} already verified; skipping duplicate upload.")
        return

    run_marker = checkpoint_run_id or (recovery_source_id if recovery_source_id not in {"", "0"} else current_run_id)
    learning_history = load_learning_history()
    learning_brief = build_learning_brief({"videos": []}, learning_history)
    print("[Learning] Previous-video performance analysis prepared.")
    blueprint = checkpoint.get("blueprint")
    if blueprint:
        if checkpoint.get("pipeline_version") != 3:
            raise RuntimeError("[Recovery] Saved checkpoint belongs to the legacy segmented architecture; start a fresh continuous-documentary run instead of mixing caches.")
        blueprint = _validate_blueprint(blueprint)
        print(f"[Checkpoint] Resuming continuous documentary: {blueprint['topic']}")
    else:
        blueprint = _validate_blueprint(generate_movie_blueprint(load_used_topics(), learning_brief))
        checkpoint = {"pipeline_version":3,"state":"building","checkpoint_saved":True,"run_succeeded":False,"run_marker":run_marker,"blueprint":blueprint}
        _save_pipeline_checkpoint(checkpoint)
        print("[Checkpoint] Saved continuous documentary blueprint.")

    topic = blueprint["topic"]
    global TOTAL_BLOCKS
    TOTAL_BLOCKS = calculate_batch_count(blueprint["documentary"]["target_duration_minutes"])
    duration_plan_path = os.path.join(WORK_DIR, "duration_plan.json")
    if os.path.exists(duration_plan_path):
        try:
            saved_plan = json.loads(open(duration_plan_path, "r", encoding="utf-8").read())
            if saved_plan.get("target_duration_minutes") == blueprint["documentary"]["target_duration_minutes"]:
                saved_count = int(saved_plan.get("batch_count", 0))
                if saved_count >= calculate_batch_count(5):
                    TOTAL_BLOCKS = saved_count
                    print(f"[Duration Plan] Resuming measured runtime plan with {TOTAL_BLOCKS} internal batches.")
        except (OSError, ValueError, TypeError):
            print("[Duration Plan] Ignoring invalid saved duration plan.")
    _atomic_json_write(duration_plan_path, {
        "target_duration_minutes": blueprint["documentary"]["target_duration_minutes"],
        "batch_count": TOTAL_BLOCKS,
    })
    print(f"[Duration Plan] AI selected {blueprint['documentary']['target_duration_minutes']} minutes; planning {TOTAL_BLOCKS} internal narration batches ({TOTAL_BLOCKS * 3} segments).")
    final_movie = "continuous_documentary.mp4"
    if not (os.path.exists(final_movie) and is_valid_video(final_movie)):
        last_error = None
        for attempt in range(1, 6):
            try:
                if os.path.exists(final_movie):
                    os.remove(final_movie)
                built_path, _, _ = await build_documentary(
                    blueprint["documentary"], topic,
                    "In the shadows of recorded history lies a truth that defies explanation.",
                    learning_brief,
                )
                if built_path != final_movie or not is_valid_video(final_movie):
                    raise RuntimeError("Continuous documentary renderer returned an invalid MP4.")
                last_error = None
                break
            except Exception as exc:
                last_error = exc
                print(f"[Documentary Recovery] Full production attempt {attempt}/5 failed: {type(exc).__name__}: {exc}")
                if "NON_RETRYABLE_PROVIDER_FAILURE" in str(exc):
                    print("[Documentary Recovery] Stopping immediately; provider quota exhaustion cannot be fixed by repeating the entire build.")
                    break
                if attempt < 5:
                    delay = documentary_retry_delay(attempt, visual_failure=is_transient_visual_failure(exc))
                    print("[Documentary Recovery] Retrying immediately; completed segment cache is retained.")
                    await asyncio.sleep(0)
        if last_error is not None:
            raise RuntimeError("Continuous documentary production failed after five attempts.") from last_error

    validate_final_documentary(final_movie)
    checkpoint["state"] = "assembled"
    _save_pipeline_checkpoint(checkpoint)
    print("[Checkpoint] One continuous final MP4 passed the five-minute minimum audio/video quality gate.")
    video_id = upload_and_schedule_movie(
        video_path=final_movie,
        title=blueprint["youtube_title"],
        description=(
            str(blueprint["youtube_description"]).strip()
            + (
                "\n\n" + str(blueprint["documentary"].get("source_attribution")).strip()
                if blueprint["documentary"].get("source_attribution") else ""
            )
        ),
        tags=blueprint["tags"],
        run_marker=run_marker,
    )
    checkpoint["state"] = "upload_verified"
    checkpoint["video_id"] = video_id
    _save_pipeline_checkpoint(checkpoint)
    save_used_topic(topic)
    checkpoint["state"] = "complete"
    checkpoint["run_succeeded"] = True
    _save_pipeline_checkpoint(checkpoint)
    print(f"[Success] YouTube video {video_id} verified and scheduled.")
    print("=== Continuous Documentary Pipeline Complete! ===")

if __name__ == "__main__":
    asyncio.run(main())