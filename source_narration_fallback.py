"""No-key public-web narration recovery using ordinary HTML pages (no source APIs).

The fallback searches a public HTML search page, then reads ordinary public-domain
or government-hosted web pages. It does not call Wikipedia/MediaWiki or other
content APIs. It fails closed if it cannot retrieve enough attributable material.
"""
import re
from html.parser import HTMLParser
from urllib.parse import parse_qs, quote_plus, unquote, urlparse

import requests

USER_AGENT = "AutoHistoryYT/1.0 (documentary research fallback)"
SEARCH_URL = "https://html.duckduckgo.com/html/"
ALLOWED_HOST_SUFFIXES = (".gov", "loc.gov", "gutenberg.org")
MIN_WORDS = 58
MAX_WORDS = 60
MIN_SEGMENTS = 21
MAX_PAGES = 12


def _clean_text(value):
    value = re.sub(r"\[[0-9]+\]", "", str(value or ""))
    return re.sub(r"\s+", " ", value).strip()


class _SearchParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []
        self._href = None
        self._parts = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = attrs.get("class", "").split()
        if tag == "a" and ("result__a" in classes or "result-link" in classes):
            self._href = attrs.get("href")
            self._parts = []

    def handle_data(self, data):
        if self._href is not None:
            self._parts.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self._href is not None:
            title = _clean_text(" ".join(self._parts))
            url = self._normalise_result_url(self._href)
            if title and url:
                self.links.append((title, url))
            self._href = None
            self._parts = []

    @staticmethod
    def _normalise_result_url(value):
        if not value:
            return None
        parsed = urlparse(value)
        if parsed.hostname and parsed.hostname.endswith("duckduckgo.com"):
            target = parse_qs(parsed.query).get("uddg", [])
            value = unquote(target[0]) if target else value
        parsed = urlparse(value)
        if parsed.scheme != "https" or not parsed.hostname:
            return None
        host = parsed.hostname.lower()
        if not any(host == suffix.lstrip(".") or host.endswith(suffix) for suffix in ALLOWED_HOST_SUFFIXES):
            return None
        return value


class _PageTextParser(HTMLParser):
    SKIP_TAGS = {"script", "style", "nav", "footer", "header", "aside", "form", "noscript"}

    def __init__(self):
        super().__init__()
        self.skip_depth = 0
        self.parts = []
        self.in_text = False

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP_TAGS:
            self.skip_depth += 1
        elif self.skip_depth == 0 and tag in {"p", "h1", "h2", "h3", "li"}:
            self.in_text = True

    def handle_endtag(self, tag):
        if tag in self.SKIP_TAGS and self.skip_depth:
            self.skip_depth -= 1
        elif tag in {"p", "h1", "h2", "h3", "li"}:
            self.in_text = False

    def handle_data(self, data):
        if self.skip_depth == 0 and self.in_text:
            value = _clean_text(data)
            if value:
                self.parts.append(value)


def _search_queries(topic, documentary_info):
    candidates = (topic, documentary_info.get("documentary_title", ""), documentary_info.get("narrative_focus", ""))
    queries = []
    for candidate in candidates:
        value = re.sub(r"\s+", " ", str(candidate or "")).strip()
        if value and value.casefold() not in {item.casefold() for item in queries}:
            queries.append(value)
    return queries


def _get_html(session, url, params=None):
    response = session.get(
        url, params=params, headers={"User-Agent": USER_AGENT, "Accept": "text/html"},
        timeout=(2, 8),
    )
    response.raise_for_status()
    content_type = str(getattr(response, "headers", {}).get("Content-Type", "text/html")).lower()
    if "html" not in content_type and content_type:
        raise RuntimeError("Public source did not return an HTML page.")
    return response.text


def fetch_source_extracts(topic, documentary_info=None, session=requests):
    """Discover and fetch ordinary public HTML pages; no source API endpoints or keys."""
    documentary_info = documentary_info or {}
    queries = _search_queries(topic, documentary_info)
    if not queries:
        raise ValueError("A documentary topic is required for public-source recovery.")

    results, seen_urls, errors = [], set(), []
    for query in queries:
        try:
            html = _get_html(session, SEARCH_URL, params={"q": f"{query} (site:gov OR site:loc.gov OR site:gutenberg.org)"})
            parser = _SearchParser()
            parser.feed(html)
            candidates = [(title, url) for title, url in parser.links if url not in seen_urls]
            for title, url in candidates[:MAX_PAGES]:
                seen_urls.add(url)
                try:
                    page_html = _get_html(session, url)
                    page_parser = _PageTextParser()
                    page_parser.feed(page_html)
                    extract = _clean_text(" ".join(page_parser.parts))
                    if len(extract.split()) >= MIN_WORDS:
                        results.append({"title": title, "url": url, "extract": extract})
                except Exception as exc:
                    errors.append(f"{url}: {type(exc).__name__}: {str(exc)[:120]}")
            if results:
                break
        except Exception as exc:
            errors.append(f"{query}: {type(exc).__name__}: {str(exc)[:160]}")

    if not results:
        detail = "; ".join(errors[:3])
        suffix = f" Retrieval errors: {detail}" if detail else ""
        raise RuntimeError("No usable no-key public HTML sources were found." + suffix)
    return results


def _word_chunks(text, source_title):
    words = text.split()
    chunks = []
    for offset in range(0, len(words) - MIN_WORDS + 1, 59):
        narration = " ".join(words[offset:offset + 59]).strip()
        if narration and narration[-1] not in ".!?":
            narration = narration.rstrip(" ,;:") + "."
        count = len(narration.split())
        if MIN_WORDS <= count <= MAX_WORDS:
            chunks.append((narration, source_title))
    return chunks


def build_source_backed_blocks(topic, documentary_info, existing_blocks=None, session=requests):
    existing_blocks = existing_blocks or []
    sources = fetch_source_extracts(topic, documentary_info, session=session)
    used_text = {
        " ".join(str(segment.get("narration") or "").lower().split())
        for block in existing_blocks for segment in block.get("segments", [])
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
            f"No-key public HTML recovery found {len(chunks)} distinct narration segments; "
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
        f"Source: {source['title']} ({source['url']})" for source in sources
    ]
    documentary_info["source_attribution"] = (
        "Fallback research was retrieved from publicly accessible government/public-domain "
        "HTML pages (no source API or API key). Source pages and rights should be checked "
        "before publication; attribution follows.\n"
        + "\n".join(attribution)
    )
    print(
        f"[Source Recovery] Built {len(blocks)} batches / {len(blocks) * 3} narration segments "
        f"from {len(sources)} public HTML pages; no source API, API key, LLM or paid inference used."
    )
    return {
        "topic": topic, "target_duration_minutes": 5, "blocks": blocks,
        "validated_blocks": len(blocks), "partial": True,
        "source_backed": True, "ending_appended": False,
    }
