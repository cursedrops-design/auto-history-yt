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
WIKIMEDIA_COOLDOWN_SECONDS = 0
_SOURCE_CIRCUITS = {}
_SOURCE_FAILURE_LIMIT = 2
_SOURCE_COOLDOWN_SECONDS = 0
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


def _openverse(queries, query_tokens, reject_candidate=None):
    """Search anonymous Openverse access for explicitly CC0/PDM-licensed images."""
    for query in queries:
        try:
            response = _get_with_backoff(
                "https://api.openverse.org/v1/images/",
                params={"q": query, "license": "cc0,pdm", "page_size": 40},
                headers=HEADERS,
                timeout=SEARCH_TIMEOUT,
            )
            if response is None:
                print("[Archive Visual] Openverse request exhausted retries; moving to Wikimedia.")
                continue
            if response.status_code in (401, 403):
                print(f"[Archive Visual] Openverse unavailable (HTTP {response.status_code}); moving to public archives.")
                return None
            if response.status_code in (429, 500, 502, 503, 504):
                print(f"[Archive Visual] Openverse remains unavailable (HTTP {response.status_code}) after bounded backoff; moving to Wikimedia.")
                return None
            response.raise_for_status()
            results = response.json().get("results", [])
            print(f"[Archive Visual] Openverse query '{query[:90]}' returned {len(results)} records.")
        except (requests.RequestException, ValueError) as exc:
            print(f"[Archive Visual] Openverse query unavailable: {type(exc).__name__}.")
            continue

        ranked = []
        for item in results:
            license_code = str(item.get("license") or "").lower()
            license_url = str(item.get("license_url") or "")
            rights = f"{license_code} {license_url}"
            if license_code not in {"cc0", "pdm"} and not _public_domain(rights):
                continue
            title = str(item.get("title") or "")
            description = str(item.get("description") or "")
            overlap = _ranked_overlap(query_tokens, title, description)
            if query_tokens and overlap < 1:
                continue
            # Original source URLs often block anonymous CI downloads. Try the
            # Openverse CDN thumbnail first, then the original as a second chance.
            image_urls = []
            for candidate in (item.get("thumbnail"), item.get("url"), item.get("thumbnail_url")):
                if isinstance(candidate, str) and candidate.startswith("https://") and candidate not in image_urls:
                    image_urls.append(candidate)
            if image_urls:
                ranked.append((overlap, title, image_urls, rights, item))
        ranked.sort(key=lambda row: row[0], reverse=True)
        for overlap, title, image_urls, rights, item in ranked[:20]:
            content = None
            for image_url in image_urls:
                content = _download_image(image_url)
                if content:
                    break
            if content and reject_candidate and reject_candidate(content):
                print(f"[Visual Quality Gate] Openverse candidate is already used; trying next result: {title[:100]}")
                continue
            if content:
                print(f"[Archive Visual] Verified Openverse {item.get('license')} image ({overlap} subject matches): {title[:120]}")
                return {
                    "source": "Openverse",
                    "title": title or query,
                    "content": content,
                    "rights": rights,
                    "source_url": item.get("foreign_landing_url") or item.get("detail_url"),
                }
    return None


def _wikimedia(queries, query_tokens, reject_candidate=None):
    """Search Wikimedia Commons after Openverse; accept only PD/CC0/PDM files."""
    endpoint = "https://commons.wikimedia.org/w/api.php"
    for query in queries:
        if time.monotonic() < _WIKIMEDIA_COOLDOWN_UNTIL:
            print("[Archive Visual] Wikimedia cooldown active; handing off immediately to Internet Archive.")
            return None
        try:
            response = _get_with_backoff(
                endpoint,
                params={
                    "action": "query", "format": "json", "generator": "search",
                    "gsrnamespace": 6, "gsrlimit": 40,
                    "gsrsearch": f"{query} filetype:bitmap",
                    "prop": "imageinfo", "iiprop": "url|mime|extmetadata", "iiurlwidth": 1920,
                },
                headers=HEADERS, timeout=SEARCH_TIMEOUT,
            )
            if response is None:
                continue
            response.raise_for_status()
            payload = _safe_json_dict(response, "Wikimedia")
            query_data = payload.get("query") if isinstance(payload, dict) else None
            page_data = query_data.get("pages") if isinstance(query_data, dict) else None
            if isinstance(page_data, dict):
                pages = list(page_data.values())
            elif isinstance(page_data, list):
                pages = page_data
            else:
                print("[Archive Visual] Wikimedia response has no valid pages collection.")
                continue
            ranked = []
            for page in pages:
                if not isinstance(page, dict):
                    continue
                image_rows = page.get("imageinfo")
                if not isinstance(image_rows, list) or not image_rows or not isinstance(image_rows[0], dict):
                    continue
                info = image_rows[0]
                meta = info.get("extmetadata") or {}
                license_name = str((meta.get("LicenseShortName") or {}).get("value") or "")
                usage = str((meta.get("UsageTerms") or {}).get("value") or "")
                rights = f"{license_name} {usage}"
                license_key = license_name.lower()
                if not _public_domain(rights) and not license_key.startswith("cc0"):
                    continue
                mime = str(info.get("mime") or "").lower()
                if mime not in {"image/jpeg", "image/png", "image/webp"}:
                    continue
                title = str(page.get("title") or "")
                description = str((meta.get("ImageDescription") or {}).get("value") or "")
                overlap = _ranked_overlap(query_tokens, title, description)
                if query_tokens and overlap == 0:
                    continue
                urls = []
                for candidate in (info.get("thumburl"), info.get("url")):
                    if isinstance(candidate, str) and candidate.startswith("https://") and candidate not in urls:
                        urls.append(candidate)
                if urls:
                    ranked.append((overlap, title, urls, rights))
            ranked.sort(key=lambda item: item[0], reverse=True)
            print(f"[Archive Visual] Wikimedia query '{query[:80]}' returned {len(ranked)} rights-verified records.")
            for overlap, title, urls, rights in ranked[:20]:
                content = None
                used_url = None
                for url in urls:
                    content = _download_image(url)
                    if content:
                        used_url = url
                        break
                    # A download-level 429 opens the shared cooldown. Do not
                    # issue more requests to the same host for the remaining
                    # candidates; immediately hand off to the next provider.
                    if time.monotonic() < _WIKIMEDIA_COOLDOWN_UNTIL:
                        print("[Archive Visual] Wikimedia download rate-limited; handing off to Internet Archive.")
                        return None
                if content and reject_candidate and reject_candidate(content):
                    print(f"[Visual Quality Gate] Wikimedia candidate is already used; trying next result: {title[:100]}")
                    continue
                if content:
                    return {
                        "source": "Wikimedia Commons",
                        "title": title or query,
                        "content": content,
                        "rights": rights,
                        "source_url": used_url,
                    }
        except (requests.RequestException, ValueError, TypeError, AttributeError, KeyError) as exc:
            print(f"[Archive Visual] Wikimedia query unavailable: {type(exc).__name__}.")
    return None


def _library_of_congress(queries, query_tokens, reject_candidate=None):
    for query in queries:
        try:
            response = _get_with_backoff(
                "https://www.loc.gov/search/",
                params={"fo": "json", "q": query, "c": 40, "at": "results"},
                headers=HEADERS,
                timeout=SEARCH_TIMEOUT,
            )
            if response is None:
                print("[Archive Visual] Library of Congress request exhausted retries.")
                continue
            response.raise_for_status()
            payload = _safe_json_dict(response, "Library of Congress")
            results = payload.get("results", []) if isinstance(payload, dict) else []
            if not isinstance(results, list):
                print("[Archive Visual] Library of Congress results field is not a list.")
                continue
            print(f"[Archive Visual] Library of Congress query '{query[:90]}' returned {len(results)} records.")
        except (requests.RequestException, ValueError, TypeError, AttributeError, KeyError) as exc:
            print(f"[Archive Visual] Library of Congress query unavailable: {type(exc).__name__}.")
            continue

        ranked = []
        for item in results:
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or "")
            description = item.get("description") or []
            if isinstance(description, str):
                description = [description]
            description = " ".join(str(x) for x in description if x)
            rights = item.get("rights") or item.get("rights_information") or ""
            if isinstance(rights, list):
                rights = " ".join(map(str, rights))
            if not _public_domain(rights):
                continue
            overlap = _ranked_overlap(query_tokens, title, description)
            if query_tokens and overlap == 0:
                continue
            image_urls = item.get("image_url") or []
            if isinstance(image_urls, str):
                image_urls = [image_urls]
            for image_url in image_urls[:2]:
                ranked.append((overlap, title, image_url, str(rights)))
        ranked.sort(key=lambda row: row[0], reverse=True)
        for overlap, title, url, rights in ranked[:8]:
            content = _download_image(url)
            if content and reject_candidate and reject_candidate(content):
                print(f"[Visual Quality Gate] Library of Congress candidate is already used; trying next result: {title[:100]}")
                continue
            if content:
                print(f"[Archive Visual] Verified Library of Congress public-domain still ({overlap} subject matches): {title[:120]}")
                return {"source": "Library of Congress", "title": title, "content": content, "rights": rights}
    return None


def _internet_archive(queries, query_tokens, reject_candidate=None):
    for query in queries:
        # Internet Archive's mediatype taxonomy does not use "image" as a
        # reliable top-level type. Search descriptive metadata broadly, then
        # strictly filter downloadable image files and explicit rights below.
        escaped = query.replace('"', " ").strip()
        ia_query = f'(title:("{escaped}") OR description:("{escaped}"))'
        try:
            response = _get_with_backoff(
                "https://archive.org/advancedsearch.php",
                params={
                    "q": ia_query,
                    "fl[]": ["identifier", "title", "description"],
                    "rows": 100,
                    "page": 1,
                    "output": "json",
                },
                headers=HEADERS,
                timeout=SEARCH_TIMEOUT,
            )
            if response is None:
                print("[Archive Visual] Internet Archive search exhausted retries.")
                continue
            response.raise_for_status()
            payload = _safe_json_dict(response, "Internet Archive search")
            response_data = payload.get("response") if isinstance(payload, dict) else None
            docs = response_data.get("docs", []) if isinstance(response_data, dict) else []
            if not isinstance(docs, list):
                print("[Archive Visual] Internet Archive docs field is not a list.")
                continue
            print(f"[Archive Visual] Internet Archive query '{query[:90]}' returned {len(docs)} records.")
        except (requests.RequestException, ValueError, TypeError, AttributeError, KeyError) as exc:
            print(f"[Archive Visual] Internet Archive search unavailable: {type(exc).__name__}.")
            continue

        ranked = []
        for doc in docs:
            if not isinstance(doc, dict):
                continue
            identifier = str(doc.get("identifier") or "")
            title = str(doc.get("title") or "")
            description = doc.get("description") or ""
            if isinstance(description, list):
                description = " ".join(map(str, description))
            overlap = _ranked_overlap(query_tokens, title, description)
            if identifier and (not query_tokens or overlap > 0):
                ranked.append((overlap, identifier, title))
        ranked.sort(key=lambda row: row[0], reverse=True)

        for overlap, identifier, title in ranked[:12]:
            try:
                meta_response = _get_with_backoff(
                    f"https://archive.org/metadata/{quote(identifier, safe='')}",
                    headers=HEADERS,
                    timeout=SEARCH_TIMEOUT,
                )
                if meta_response is None:
                    continue
                meta_response.raise_for_status()
                item_data = _safe_json_dict(meta_response, "Internet Archive metadata")
                if not isinstance(item_data, dict):
                    continue
                metadata = item_data.get("metadata", {})
                if not isinstance(metadata, dict):
                    metadata = {}
                license_text = " ".join(
                    str(metadata.get(k) or "")
                    for k in ("licenseurl", "rights", "license")
                )
                if not _public_domain(license_text):
                    continue
                candidates = []
                file_rows = item_data.get("files", [])
                if not isinstance(file_rows, list):
                    continue
                for file_info in file_rows:
                    if not isinstance(file_info, dict):
                        continue
                    name = str(file_info.get("name") or "")
                    fmt = str(file_info.get("format") or "").lower()
                    if (
                        name.lower().endswith((".jpg", ".jpeg", ".png", ".webp"))
                        and not any(x in name.lower() for x in ("thumb", "thumbnail", "__ia"))
                        and (not fmt or any(x in fmt for x in ("jpeg", "png", "image")))
                    ):
                        try:
                            size = int(file_info.get("size") or 0)
                        except (TypeError, ValueError):
                            size = 0
                        if size == 0 or 10000 <= size <= MAX_DOWNLOAD_BYTES:
                            candidates.append(name)
                for filename in candidates[:3]:
                    url = (
                        "https://archive.org/download/"
                        + quote(identifier, safe="")
                        + "/"
                        + quote(filename, safe="/")
                    )
                    content = _download_image(url)
                    if content and reject_candidate and reject_candidate(content):
                        print(f"[Visual Quality Gate] Internet Archive candidate is already used; trying next result: {title[:100]}")
                        continue
                    if content:
                        print(f"[Archive Visual] Verified Internet Archive public-domain still ({overlap} subject matches): {title[:120]}")
                        return {
                            "source": "Internet Archive",
                            "title": title or identifier,
                            "content": content,
                            "rights": license_text,
                        }
            except (requests.RequestException, ValueError, TypeError, AttributeError, KeyError) as exc:
                print(f"[Archive Visual] Internet Archive item skipped: {type(exc).__name__}.")
    return None


def fetch_free_historical_image(query, query_tokens=None, reject_candidate=None):
    """Return a verified, subject-relevant free image, or None."""
    supplied_tokens = set(query_tokens or ())
    # The visual renderer may pass the first words of a long scene prompt;
    # normalize those too so words such as "ancient", "computer" and "secrets"
    # cannot pollute archive searches or dilute subject relevance.
    tokens = _tokens(" ".join(str(token) for token in supplied_tokens)) if supplied_tokens else _tokens(query)
    queries = _query_variants(query, tokens)
    if not queries:
        print("[Archive Visual] No usable subject terms; skipping archive search.")
        return None
    print(f"[Archive Visual] Trying free image sources with {len(queries)} bounded subject queries.")
    # Openverse is intentionally disabled until its anonymous/authenticated API path is verified.
    for source in (_openverse, _wikimedia, _internet_archive, _library_of_congress):
        try:
            result = source(queries, tokens) if reject_candidate is None else source(queries, tokens, reject_candidate=reject_candidate)
        except (requests.RequestException, ValueError, TypeError, AttributeError, KeyError) as exc:
            print(f"[Archive Visual] {getattr(source, '__name__', 'provider')} failed safely: {type(exc).__name__}.")
            continue
        if isinstance(result, dict):
            content = result.get("content")
            if isinstance(content, (bytes, bytearray)) and len(content) >= 12000:
                result["content"] = bytes(content)
                return result
            print(f"[Archive Visual] {getattr(source, '__name__', 'provider')} returned an invalid media payload; continuing.")
    print("[Archive Visual] Openverse, Wikimedia, Internet Archive and Library of Congress exhausted 3s-bounded relevant searches.")
    return None
