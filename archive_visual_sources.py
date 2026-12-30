"""Free, keyless public-domain historical image fallbacks.

Sources:
- Library of Congress JSON search API (public endpoint; no API key).
- Internet Archive advanced search + metadata (public endpoints; no API key).

Only records with explicit public-domain / no-known-restrictions evidence are
accepted. This module deliberately does not use paid image APIs or generators.
"""
import re
import time
from urllib.parse import quote

import requests

HEADERS = {
    "User-Agent": "GlobalHistoryDocBot/1.4 (free public-domain documentary media retrieval)"
}
TIMEOUT = (8, 18)
MAX_DOWNLOAD_BYTES = 15 * 1024 * 1024


def _tokens(value):
    return {x for x in re.findall(r"[a-z0-9]+", str(value or "").lower()) if len(x) > 3}


def _public_domain(text):
    value = str(text or "").lower()
    return any(marker in value for marker in (
        "public domain",
        "no known copyright restrictions",
        "no known restrictions",
        "creativecommons.org/publicdomain",
        "creativecommons.org/licenses/publicdomain",
        "creativecommons.org/licenses/by/4.0",
    ))


def _download_image(url):
    if not isinstance(url, str) or not url.startswith("https://"):
        return None
    try:
        response = requests.get(url, headers=HEADERS, timeout=TIMEOUT, stream=True)
        response.raise_for_status()
        content_type = response.headers.get("Content-Type", "").lower()
        if not content_type.startswith("image/"):
            return None
        chunks, total = [], 0
        for chunk in response.iter_content(64 * 1024):
            if not chunk:
                continue
            total += len(chunk)
            if total > MAX_DOWNLOAD_BYTES:
                return None
            chunks.append(chunk)
        content = b"".join(chunks)
        return content if len(content) >= 12000 else None
    except requests.RequestException as exc:
        print(f"[Archive Visual] Image download skipped: {type(exc).__name__}.")
        return None


def _library_of_congress(query, query_tokens):
    try:
        response = requests.get(
            "https://www.loc.gov/search/",
            params={"fo": "json", "q": query, "c": 12, "at": "results,pagination"},
            headers=HEADERS,
            timeout=TIMEOUT,
        )
        response.raise_for_status()
        results = response.json().get("results", [])
    except (requests.RequestException, ValueError) as exc:
        print(f"[Archive Visual] Library of Congress search unavailable: {type(exc).__name__}.")
        return None

    ranked = []
    for item in results:
        title = str(item.get("title") or "")
        description = " ".join(str(x) for x in (item.get("description") or []) if x)
        rights = item.get("rights") or item.get("rights_information") or ""
        if isinstance(rights, list):
            rights = " ".join(map(str, rights))
        if not _public_domain(rights):
            continue
        haystack = title + " " + description
        overlap = len(query_tokens.intersection(_tokens(haystack)))
        if query_tokens and overlap == 0:
            continue
        image_urls = item.get("image_url") or []
        if isinstance(image_urls, str):
            image_urls = [image_urls]
        for image_url in image_urls[:2]:
            ranked.append((overlap, title, image_url, str(rights)))
    ranked.sort(key=lambda row: row[0], reverse=True)
    for overlap, title, url, rights in ranked[:5]:
        content = _download_image(url)
        if content:
            print(f"[Archive Visual] Verified Library of Congress public-domain still ({overlap} subject matches): {title[:120]}")
            return {"source": "Library of Congress", "title": title, "content": content, "rights": rights}
    return None


def _internet_archive(query, query_tokens):
    try:
        response = requests.get(
            "https://archive.org/advancedsearch.php",
            params={
                "q": f'mediatype:image AND ("{query}")',
                "fl[]": ["identifier", "title", "description"],
                "rows": 8,
                "page": 1,
                "output": "json",
            },
            headers=HEADERS,
            timeout=TIMEOUT,
        )
        response.raise_for_status()
        docs = response.json().get("response", {}).get("docs", [])
    except (requests.RequestException, ValueError) as exc:
        print(f"[Archive Visual] Internet Archive search unavailable: {type(exc).__name__}.")
        return None

    ranked = []
    for doc in docs:
        identifier = str(doc.get("identifier") or "")
        title = str(doc.get("title") or "")
        description = doc.get("description") or ""
        if isinstance(description, list):
            description = " ".join(map(str, description))
        overlap = len(query_tokens.intersection(_tokens(title + " " + str(description))))
        if identifier and (not query_tokens or overlap > 0):
            ranked.append((overlap, identifier, title))
    ranked.sort(key=lambda row: row[0], reverse=True)

    for overlap, identifier, title in ranked[:4]:
        try:
            meta_response = requests.get(
                f"https://archive.org/metadata/{quote(identifier, safe='')}",
                headers=HEADERS,
                timeout=TIMEOUT,
            )
            meta_response.raise_for_status()
            metadata = meta_response.json().get("metadata", {})
            license_text = " ".join(str(metadata.get(k) or "") for k in ("licenseurl", "rights", "description"))
            if not _public_domain(license_text):
                continue
            files = meta_response.json().get("files", [])
            candidates = []
            for file_info in files:
                name = str(file_info.get("name") or "")
                fmt = str(file_info.get("format") or "").lower()
                if (
                    name.lower().endswith((".jpg", ".jpeg", ".png", ".webp"))
                    and not any(x in name.lower() for x in ("thumb", "thumbnail", "__ia"))
                    and (not fmt or "jpeg" in fmt or "png" in fmt or "image" in fmt)
                ):
                    try:
                        size = int(file_info.get("size") or 0)
                    except (TypeError, ValueError):
                        size = 0
                    if size == 0 or 10000 <= size <= MAX_DOWNLOAD_BYTES:
                        candidates.append(name)
            for filename in candidates[:2]:
                content = _download_image(
                    "https://archive.org/download/"
                    + quote(identifier, safe="")
                    + "/"
                    + quote(filename, safe="/")
                )
                if content:
                    print(f"[Archive Visual] Verified Internet Archive public-domain still ({overlap} subject matches): {title[:120]}")
                    return {
                        "source": "Internet Archive",
                        "title": title or identifier,
                        "content": content,
                        "rights": license_text,
                    }
        except (requests.RequestException, ValueError) as exc:
            print(f"[Archive Visual] Internet Archive item skipped: {type(exc).__name__}.")
    return None


def fetch_free_historical_image(query, query_tokens=None):
    """Return the first verified, subject-relevant free archive image, or None."""
    tokens = set(query_tokens or _tokens(query))
    clean_query = " ".join(re.findall(r"[A-Za-z0-9']+", str(query or "")))[:180].strip()
    if not clean_query:
        return None
    # Each archive gets one bounded search; source failures do not trigger loops.
    result = _library_of_congress(clean_query, tokens)
    if result:
        return result
    return _internet_archive(clean_query, tokens)
