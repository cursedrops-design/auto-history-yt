"""No-LLM narration recovery from attributed public-domain/CC-licensed source extracts.

This is a last-resort path used only after Gemini, Groq and confirmed-free HF
inference are unavailable. It never fabricates facts: narration is assembled
from source text, with source attribution carried into the YouTube description.
"""
import re
from urllib.parse import quote

import requests

WIKIPEDIA_API = "https://en.wikipedia.org/w/api.php"
USER_AGENT = "AutoHistoryYT/1.0 (documentary research fallback; contact: repository maintainer)"
MIN_WORDS = 58
MAX_WORDS = 60
MIN_SEGMENTS = 15  # five batches x three segments; safely exceeds five minutes at planned rate


def _clean_extract(value):
    value = re.sub(r"\[\d+\]", "", str(value or ""))
    value = re.sub(r"\s+", " ", value).strip()
    return value


def fetch_source_extracts(topic, documentary_title="", session=requests):
    """Fetch relevant Wikipedia extracts without an API key or paid inference."""
    query = " ".join(x for x in (str(topic or "").strip(), str(documentary_title or "").strip()) if x)
    if not query:
        raise ValueError("A documentary topic is required for source-backed recovery.")
    response = session.get(
        WIKIPEDIA_API,
        params={
            "action": "query",
            "generator": "search",
            "gsrsearch": query,
            "gsrnamespace": 0,
            "gsrlimit": 10,
            "prop": "extracts",
            "explaintext": 1,
            "exchars": 18000,
            "exlimit": "max",
            "format": "json",
            "formatversion": 2,
        },
        headers={"User-Agent": USER_AGENT},
        timeout=(1, 3),
    )
    response.raise_for_status()
    pages = (response.json().get("query") or {}).get("pages") or []
    results = []
    for page in pages:
        title = str(page.get("title") or "").strip()
        extract = _clean_extract(page.get("extract"))
        pageid = page.get("pageid")
        if title and extract and isinstance(pageid, int):
            results.append({
                "title": title,
                "url": f"https://en.wikipedia.org/?curid={pageid}",
                "extract": extract,
            })
    if not results:
        raise RuntimeError("Wikipedia returned no usable source extracts for this documentary topic.")
    return results


def _word_chunks(text, source_title):
    """Split source material into complete 59-word narration chunks."""
    words = text.split()
    chunks = []
    for offset in range(0, len(words) - MIN_WORDS + 1, 59):
        piece = words[offset:offset + 59]
        if len(piece) < MIN_WORDS:
            continue
        narration = " ".join(piece).strip()
        if narration and narration[-1] not in ".!?":
            narration = narration.rstrip(" ,;:") + "."
        count = len(narration.split())
        if MIN_WORDS <= count <= MAX_WORDS:
            chunks.append((narration, source_title))
    return chunks


def build_source_backed_blocks(topic, documentary_info, existing_blocks=None, session=requests):
    """Build a minimum-length, non-duplicated documentary from public source extracts."""
    existing_blocks = existing_blocks or []
    sources = fetch_source_extracts(
        topic,
        documentary_info.get("documentary_title", ""),
        session=session,
    )
    used_text = {
        " ".join(str(segment.get("narration") or "").lower().split())
        for block in existing_blocks
        for segment in block.get("segments", [])
    }
    chunks = []
    for source in sources:
        for narration, source_title in _word_chunks(source["extract"], source["title"]):
            normalized = " ".join(narration.lower().split())
            if normalized in used_text:
                continue
            used_text.add(normalized)
            chunks.append((narration, source_title))
    required_segments = max(0, MIN_SEGMENTS - len(existing_blocks) * 3)
    if len(chunks) < required_segments:
        raise RuntimeError(
            f"Source-backed recovery found {len(chunks)} distinct narration segments; "
            f"{required_segments} additional segments are required for the five-minute minimum."
        )

    blocks = list(existing_blocks)
    first_new_block = len(blocks) + 1
    new_block_count = (required_segments + 2) // 3
    for block_offset in range(new_block_count):
        block_index = first_new_block + block_offset
        segments = []
        for segment_index in range(3):
            chunk_index = block_offset * 3 + segment_index
            if chunk_index >= required_segments:
                break
            narration, source_title = chunks[chunk_index]
            segments.append({
                "narration": narration,
                "emotion": ("suspense", "dramatic", "solemn")[segment_index],
                "visual_type": "VFX_SCENE" if segment_index != 2 else "BROLL",
                "visual_query": (
                    f"Historically accurate documentary illustration related to {source_title}; "
                    f"topic: {topic}; period-accurate materials, architecture and clothing"
                ),
                "route_points": [],
            })
        if len(segments) == 3:
            blocks.append({"block_num": block_index, "segments": segments})

    attribution = [
        "Source: Wikipedia contributors, " + source["title"] + " (" + source["url"] + ")"
        for source in sources
    ]
    documentary_info["source_attribution"] = (
        "Fallback narration is assembled from Wikipedia article extracts, available under "
        "the Creative Commons Attribution-ShareAlike license.\n"
        + "\n".join(attribution)
        + "\nLicense: https://creativecommons.org/licenses/by-sa/4.0/"
    )
    closing = "The surviving evidence does not answer every question. It does, however, show how these events shaped the world that followed. This is where the documented story ends, with the evidence we have and the questions history still leaves open."
    last_segment = blocks[-1]["segments"][-1]
    prefix = " ".join(last_segment["narration"].split()[:30])
    last_segment["narration"] = (prefix + " " + closing).strip()
    while len(last_segment["narration"].split()) > MAX_WORDS:
        prefix_words = prefix.split()
        prefix_words.pop()
        prefix = " ".join(prefix_words)
        last_segment["narration"] = (prefix + " " + closing).strip()
    print(
        f"[Source Recovery] Built {len(blocks)} batches / {len(blocks) * 3} narration segments "
        f"from {len(sources)} attributed Wikipedia source pages; no LLM or paid inference used."
    )
    return {
        "topic": topic,
        "target_duration_minutes": 5,
        "blocks": blocks,
        "validated_blocks": len(blocks),
        "partial": True,
        "source_backed": True,
        "ending_appended": True,
    }
