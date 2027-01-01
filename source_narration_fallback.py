"""No-LLM narration recovery from attributed Wikipedia source extracts.

Used only after Gemini, Groq and confirmed-free HF inference are unavailable.
Narration is assembled from retrieved source text; it does not invent facts.
"""
import re

import requests

WIKIPEDIA_API = "https://en.wikipedia.org/w/api.php"
USER_AGENT = "AutoHistoryYT/1.0 (documentary research fallback; contact: repository maintainer)"
MIN_WORDS = 58
MAX_WORDS = 60
MIN_SEGMENTS = 21  # seven batches x three segments; runtime buffer for faster TTS voices


def _clean_extract(value):
    value = re.sub(r"\[\d+\]", "", str(value or ""))
    return re.sub(r"\s+", " ", value).strip()


def _search_queries(topic, documentary_info):
    """Try independent, progressively broader terms; AND-ing title and topic often yields zero hits."""
    candidates = (
        topic,
        documentary_info.get("documentary_title", ""),
        documentary_info.get("narrative_focus", ""),
    )
    queries = []
    for candidate in candidates:
        value = re.sub(r"\s+", " ", str(candidate or "")).strip()
        if value and value.casefold() not in {item.casefold() for item in queries}:
            queries.append(value)
    return queries


def fetch_source_extracts(topic, documentary_info=None, session=requests):
    """Fetch relevant Wikipedia extracts without an API key or paid inference."""
    documentary_info = documentary_info or {}
    queries = _search_queries(topic, documentary_info)
    if not queries:
        raise ValueError("A documentary topic is required for source-backed recovery.")

    results = []
    seen_pageids = set()
    errors = []
    for query in queries:
        try:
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
            payload = response.json()
            query_data = payload.get("query") or {}
            pages = query_data.get("pages") or []
            # MediaWiki formatversion=2 normally returns a list; tolerate the
            # object form as well so an API response shape change is not fatal.
            if isinstance(pages, dict):
                pages = list(pages.values())
            for page in pages if isinstance(pages, list) else []:
                if not isinstance(page, dict):
                    continue
                title = str(page.get("title") or "").strip()
                extract = _clean_extract(page.get("extract"))
                pageid = page.get("pageid")
                if title and extract and isinstance(pageid, int) and pageid not in seen_pageids:
                    seen_pageids.add(pageid)
                    results.append({
                        "title": title,
                        "url": f"https://en.wikipedia.org/?curid={pageid}",
                        "extract": extract,
                    })
            # One topic-specific result set is preferable to mixing unrelated
            # pages from title/focus searches. Broaden only when search is empty.
            if results:
                break
        except Exception as exc:
            errors.append(f"{query}: {type(exc).__name__}: {str(exc)[:180]}")

    if not results:
        detail = "; ".join(errors[:3])
        suffix = f" Search errors: {detail}" if detail else ""
        raise RuntimeError(
            "Wikipedia returned no usable source extracts after trying the topic, "
            "documentary title and narrative focus." + suffix
        )
    return results


def _word_chunks(text, source_title):
    """Split source material into complete 59-word narration chunks."""
    words = text.split()
    chunks = []
    for offset in range(0, len(words) - MIN_WORDS + 1, 59):
        piece = words[offset:offset + 59]
        narration = " ".join(piece).strip()
        if narration and narration[-1] not in ".!?":
            narration = narration.rstrip(" ,;:") + "."
        count = len(narration.split())
        if MIN_WORDS <= count <= MAX_WORDS:
            chunks.append((narration, source_title))
    return chunks


def build_source_backed_blocks(topic, documentary_info, existing_blocks=None, session=requests):
    """Build a minimum-length, non-duplicated documentary from retrieved source extracts."""
    existing_blocks = existing_blocks or []
    sources = fetch_source_extracts(topic, documentary_info, session=session)
    used_text = {
        " ".join(str(segment.get("narration") or "").lower().split())
        for block in existing_blocks
        for segment in block.get("segments", [])
    }
    chunks = []
    for source in sources:
        for narration, source_title in _word_chunks(source["extract"], source["title"]):
            normalized = " ".join(narration.lower().split())
            if normalized not in used_text:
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
        "ending_appended": False,
    }
