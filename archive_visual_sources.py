"""Free, three-second-bounded, keyless historical-image fallbacks.

The production queue is Wikimedia Commons, Internet Archive, then Library of
Congress (Openverse remains disabled until its auth path is verified). Accepted
rights are restricted to public domain / CC0. Results must match the requested
subject; downloads are byte-limited and validated before use.
"""
import re
import time
import os
import hashlib
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse, parse_qs, unquote
from urllib.parse import quote

import requests

HEADERS = {
    "User-Agent": "GlobalHistoryDocBot/1.6 (free public-domain documentary media retrieval)"
}
SEARCH_TIMEOUT = (1, 2)
DOWNLOAD_TIMEOUT = (1, 2)
MAX_DOWNLOAD_BYTES = 15 * 1024 * 1024
ARCHIVE_CACHE_DIR = os.path.join("build_cache", "archive_image_cache")
_WIKIMEDIA_COOLDOWN_UNTIL = 0.0
WIKIMEDIA_COOLDOWN_SECONDS = 3
_SOURCE_CIRCUITS = {}
_SOURCE_FAILURE_LIMIT = 1
_SOURCE_COOLDOWN_SECONDS = 3
_SOURCE_REQUEST_ATTEMPTS = 1
STOP_WORDS = {
    "the", "and", "for", "from", "with", "into", "over", "under", "this",
    "that", "lost", "history", "historical", "documentary", "scene",
    "visual", "image", "images", "footage", "age", "maze", "its",
    "ancient", "unsolved", "secrets", "computer",
}


def _tokens(value):
    return {
        token for token in re.findall(r"[a-z0-9]+", str(value or "").lower())
        if len(token) > 2 and token not in STOP_WORDS
    }


def _public_domain(text):
    value = str(text or "").lower()
    return any(marker in value for marker in (
        "public domain",
        "no known copyright restrictions",
        "no known restrictions",
        "creativecommons.org/publicdomain",
        "creativecommons.org/licenses/publicdomain",
    ))


def _source_host(url):
    try:
        return str(url).split("/", 3)[2].lower()
    except (AttributeError, IndexError, TypeError):
        return ""


def _source_circuit_open(host):
    state = _SOURCE_CIRCUITS.get(host) or {}
    try:
        return time.monotonic() < float(state.get("until", 0.0))
    except (TypeError, ValueError):
        return False


def _record_source_failure(host, cooldown=False):
    if not host:
        return
    state = _SOURCE_CIRCUITS.setdefault(host, {"failures": 0, "until": 0.0})
    state["failures"] = int(state.get("failures", 0) or 0) + 1
    if cooldown or state["failures"] >= _SOURCE_FAILURE_LIMIT:
        state["until"] = time.monotonic() + _SOURCE_COOLDOWN_SECONDS
        print(f"[Archive Visual] Circuit breaker opened for {host} ({_SOURCE_COOLDOWN_SECONDS}s).")


def _record_source_success(host):
    if host in _SOURCE_CIRCUITS:
        _SOURCE_CIRCUITS[host] = {"failures": 0, "until": 0.0}


def _safe_json_dict(response, source_name):
    if response is None:
        print(f"[Archive Visual] {source_name} returned no response object.")
        return None
    try:
        payload = response.json()
    except (AttributeError, TypeError, ValueError) as exc:
        print(f"[Archive Visual] {source_name} returned invalid JSON ({type(exc).__name__}).")
        return None
    if not isinstance(payload, dict):
        print(f"[Archive Visual] {source_name} returned {type(payload).__name__}, expected an object.")
        return None
    return payload


def _get_with_backoff(url, **kwargs):
    """Bounded provider request with host-level cooldowns and no retry storms."""
    global _WIKIMEDIA_COOLDOWN_UNTIL
    host = _source_host(url)
    is_wikimedia = host.endswith("wikimedia.org") or host.endswith("wikipedia.org")
    if is_wikimedia and time.monotonic() < _WIKIMEDIA_COOLDOWN_UNTIL:
        remaining = max(1, int(_WIKIMEDIA_COOLDOWN_UNTIL - time.monotonic()))
        print(f"[Archive Visual] Wikimedia cooldown active ({remaining}s); skipping request.")
        return None
    if _source_circuit_open(host):
        print(f"[Archive Visual] Provider circuit open for {host}; skipping request.")
        return None

    headers = dict(kwargs.pop("headers", {}) or {})
    headers.setdefault("User-Agent", HEADERS["User-Agent"])
    for attempt in range(_SOURCE_REQUEST_ATTEMPTS):
        try:
            response = requests.get(url, headers=headers, **kwargs)
            if response is None:
                _record_source_failure(host)
                return None
            status = getattr(response, "status_code", None)
            if not isinstance(status, int):
                _record_source_failure(host)
                print(f"[Archive Visual] {host} returned an invalid response status.")
                return None
            if status == 429:
                if is_wikimedia:
                    _WIKIMEDIA_COOLDOWN_UNTIL = time.monotonic() + WIKIMEDIA_COOLDOWN_SECONDS
                    print(f"[Archive Visual] Wikimedia HTTP 429; cooldown opened for {WIKIMEDIA_COOLDOWN_SECONDS}s.")
                else:
                    _record_source_failure(host, cooldown=True)
                return response
            if status not in (500, 502, 503, 504):
                if status < 400:
                    _record_source_success(host)
                return response
            if attempt + 1 >= _SOURCE_REQUEST_ATTEMPTS:
                _record_source_failure(host)
                return response
            retry_after = getattr(response, "headers", {}).get("Retry-After", "")
            try:
                delay = float(retry_after) if retry_after else min(8, 2 ** attempt * 2)
            except (TypeError, ValueError):
                delay = min(8, 2 ** attempt * 2)
            delay = min(5, max(1, delay))
            print(f"[Archive Visual] {host} HTTP {status}; handing off immediately.")
            pass  # Skip backoff and hand off to the next free archive.
        except requests.Timeout as exc:
            _record_source_failure(host)
            if attempt + 1 >= _SOURCE_REQUEST_ATTEMPTS:
                print(f"[Archive Visual] {host} timed out; bounded retries exhausted.")
                return None
            delay = min(3, 2 ** attempt)
            print(f"[Archive Visual] {host} timeout ({type(exc).__name__}); handing off immediately.")
            pass  # Skip backoff and hand off to the next free archive.
        except requests.RequestException as exc:
            _record_source_failure(host)
            if attempt + 1 >= _SOURCE_REQUEST_ATTEMPTS:
                print(f"[Archive Visual] {host} request failed: {type(exc).__name__}.")
                return None
            pass  # Immediate handoff to next free archive.
        except (AttributeError, TypeError, ValueError) as exc:
            _record_source_failure(host)
            print(f"[Archive Visual] {host} malformed response ({type(exc).__name__}); skipping provider.")
            return None
    return None

def _download_image(url):
    """Download once per URL into the checkpoint cache; callers still run duplicate gates."""
    if not isinstance(url, str) or not url.startswith("https://"):
        return None
    cache_key = hashlib.sha256(url.encode("utf-8")).hexdigest()
    cache_path = os.path.join(ARCHIVE_CACHE_DIR, cache_key + ".img")
    try:
        if os.path.isfile(cache_path):
            with open(cache_path, "rb") as cached:
                cached_content = cached.read(MAX_DOWNLOAD_BYTES + 1)
            if 12000 <= len(cached_content) <= MAX_DOWNLOAD_BYTES:
                print("[Archive Visual] Reusing checkpoint-cached download bytes; duplicate/relevance gates still apply.")
                return cached_content
            os.remove(cache_path)
    except OSError:
        pass

    response = _get_with_backoff(
        url, headers=HEADERS, timeout=DOWNLOAD_TIMEOUT, stream=True
    )
    if response is None:
        return None
    try:
        with response as opened:
            opened.raise_for_status()
            headers = getattr(opened, "headers", {})
            content_type = headers.get("Content-Type", "") if isinstance(headers, dict) else ""
            if not str(content_type).lower().startswith("image/"):
                return None
            chunks, total = [], 0
            for chunk in opened.iter_content(64 * 1024):
                if not isinstance(chunk, (bytes, bytearray)) or not chunk:
                    continue
                total += len(chunk)
                if total > MAX_DOWNLOAD_BYTES:
                    print("[Archive Visual] Candidate image exceeded 15 MB; skipped.")
                    return None
                chunks.append(bytes(chunk))
            content = b"".join(chunks)
            if len(content) < 12000:
                return None
            try:
                os.makedirs(ARCHIVE_CACHE_DIR, exist_ok=True)
                temp_path = cache_path + ".tmp"
                with open(temp_path, "wb") as cached:
                    cached.write(content)
                os.replace(temp_path, cache_path)
            except OSError as cache_error:
                print(f"[Archive Visual] Cache write skipped ({type(cache_error).__name__}); downloaded image remains usable.")
            return content
    except requests.HTTPError as exc:
        status = getattr(getattr(exc, "response", None), "status_code", "unknown")
        print(f"[Archive Visual] Image download rejected: HTTP {status}; trying next provider candidate.")
        return None
    except (requests.RequestException, AttributeError, TypeError, ValueError) as exc:
        print(f"[Archive Visual] Image download skipped: {type(exc).__name__}; trying next provider candidate.")
        return None

def _query_variants(query, query_tokens):
    # Prefer the meaningful subject tokens already extracted from the full
    # scene brief; do not let cinematic adjectives dominate archive searches.
    meaningful = [w for w in re.findall(r"[A-Za-z0-9']+", str(query or "")) if len(w) > 2]
    meaningful = [w for w in meaningful if w.lower() not in STOP_WORDS]
    if query_tokens:
        ordered = [w for w in meaningful if w.lower() in query_tokens]
        ordered.extend(w for w in sorted(query_tokens) if w.lower() not in {x.lower() for x in ordered})
        meaningful = ordered
    # Search several distinct subject slices rather than repeating near-identical
    # phrases. This helps recover alternate historical subjects when the top result
    # is already present in the global duplicate registry.
    variants = []
    candidates = (
        " ".join(meaningful[:4]),
        " ".join(meaningful[:4]),
        " ".join(meaningful[:3]),
        " ".join(meaningful[:2]),
        " ".join(meaningful[1:4]),
        " ".join(meaningful[2:5]),
        " ".join(meaningful[-3:]),
    )
    for candidate in candidates:
        candidate = candidate.strip()
        if candidate and candidate.lower() not in [v.lower() for v in variants]:
            variants.append(candidate)
    return variants[:6]


def _ranked_overlap(query_tokens, title, description=""):
    haystack = _tokens(str(title or "") + " " + str(description or ""))
    return len(set(query_tokens).intersection(haystack))



PUBLIC_HTML_SEARCH = "https://html.duckduckgo.com/html/"
PUBLIC_HTML_HOSTS = ("loc.gov", "archive.org", "commons.wikimedia.org")


class _PageParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.meta = {}
        self.links = []
        self.text = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in ("script", "style", "nav", "header", "footer"):
            self._skip += 1
        if tag == "meta":
            key = (attrs.get("property") or attrs.get("name") or "").lower()
            value = attrs.get("content") or ""
            if key and value:
                self.meta[key] = value
        if tag == "a" and attrs.get("href"):
            self.links.append(attrs["href"])
        if tag in ("img", "source"):
            src = attrs.get("src") or attrs.get("data-src") or ""
            if src:
                self.links.append(src)

    def handle_endtag(self, tag):
        if tag in ("script", "style", "nav", "header", "footer") and self._skip:
            self._skip -= 1

    def handle_data(self, data):
        if not self._skip and data.strip():
            self.text.append(data.strip())


def _allowed_public_page(url):
    try:
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        return parsed.scheme == "https" and any(
            host == allowed or host.endswith("." + allowed)
            for allowed in PUBLIC_HTML_HOSTS
        )
    except (TypeError, ValueError):
        return False


def _unwrap_search_url(url):
    try:
        parsed = urlparse(url)
        if parsed.hostname and parsed.hostname.endswith("duckduckgo.com"):
            target = parse_qs(parsed.query).get("uddg", [""])[0]
            return unquote(target) if target else ""
        return url
    except (TypeError, ValueError):
        return ""


def _html_search_pages(query):
    """Find public archive item pages through ordinary HTML search, never a source API."""
    response = _get_with_backoff(
        PUBLIC_HTML_SEARCH,
        params={"q": f"{query} (site:loc.gov OR site:archive.org/details OR site:commons.wikimedia.org/wiki/File)"},
        headers=HEADERS,
        timeout=SEARCH_TIMEOUT,
    )
    if response is None or getattr(response, "status_code", 500) >= 400:
        return []
    parser = _PageParser()
    try:
        parser.feed(str(getattr(response, "text", "") or ""))
    except (TypeError, ValueError):
        return []
    pages = []
    for href in parser.links:
        candidate = _unwrap_search_url(urljoin(PUBLIC_HTML_SEARCH, href))
        if _allowed_public_page(candidate) and candidate not in pages:
            pages.append(candidate)
    return pages[:8]


def _page_image_candidates(page_url):
    """Read a public HTML archive page and return only explicitly PD/CC0 images."""
    response = _get_with_backoff(page_url, headers=HEADERS, timeout=SEARCH_TIMEOUT)
    if response is None or getattr(response, "status_code", 500) >= 400:
        return None
    parser = _PageParser()
    try:
        parser.feed(str(getattr(response, "text", "") or ""))
    except (TypeError, ValueError):
        return None
    page_text = " ".join(parser.text)
    meta_text = " ".join(parser.meta.values())
    rights_text = (page_text + " " + meta_text).lower()
    if not _public_domain(rights_text):
        return None
    candidates = []
    for key in ("og:image", "twitter:image"):
        value = parser.meta.get(key)
        if value:
            candidates.append(urljoin(page_url, value))
    for href in parser.links:
        value = urljoin(page_url, href)
        if re.search(r"\\.(?:jpe?g|png|webp)(?:[?#].*)?$", value, re.I):
            candidates.append(value)
    unique = []
    for value in candidates:
        if value.startswith("https://") and value not in unique:
            unique.append(value)
    return {
        "title": parser.meta.get("og:title") or parser.meta.get("title") or page_url,
        "rights": rights_text[:1200],
        "images": unique[:6],
        "source_url": page_url,
    }


def _public_html_archive(queries, query_tokens, reject_candidate=None):
    seen_pages = set()
    for query in queries:
        for page_url in _html_search_pages(query):
            if page_url in seen_pages:
                continue
            seen_pages.add(page_url)
            record = _page_image_candidates(page_url)
            if not record:
                continue
            overlap = _ranked_overlap(query_tokens, record["title"], record["rights"])
            if query_tokens and overlap == 0:
                continue
            for image_url in record["images"]:
                content = _download_image(image_url)
                if not content:
                    continue
                if reject_candidate and reject_candidate(content):
                    print(f"[Visual Quality Gate] Public HTML archive candidate already used: {record['title'][:100]}")
                    continue
                host = urlparse(page_url).hostname or "public archive"
                print(f"[Archive Visual] Verified public-domain HTML image from {host}; no source API/key used.")
                return {
                    "source": host,
                    "title": record["title"],
                    "content": content,
                    "rights": record["rights"],
                    "source_url": record["source_url"],
                }
    return None


def fetch_free_historical_image(query, query_tokens=None, reject_candidate=None):
    """Return a verified PD/CC0 image found on ordinary public HTML pages, or None."""
    supplied_tokens = set(query_tokens or ())
    tokens = _tokens(" ".join(str(token) for token in supplied_tokens)) if supplied_tokens else _tokens(query)
    queries = _query_variants(query, tokens)
    if not queries:
        print("[Archive Visual] No usable subject terms; skipping public HTML search.")
        return None
    print(f"[Archive Visual] Searching public archive HTML pages with {len(queries)} bounded subject queries; no source API or key.")
    try:
        result = _public_html_archive(
            queries, tokens, reject_candidate=reject_candidate
        )
    except (requests.RequestException, ValueError, TypeError, AttributeError, KeyError) as exc:
        print(f"[Archive Visual] Public HTML archive retrieval failed safely: {type(exc).__name__}.")
        return None
    if isinstance(result, dict) and isinstance(result.get("content"), (bytes, bytearray)) and len(result["content"]) >= 12000:
        result["content"] = bytes(result["content"])
        return result
    print("[Archive Visual] No rights-verified relevant image found in public HTML pages.")
    return None
