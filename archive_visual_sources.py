"""Free, bounded, keyless public-domain historical image fallbacks.

Searches the Library of Congress and Internet Archive independently. Search
terms broaden once when exact/long queries return no usable records. A still is
accepted only when its record explicitly states public-domain/no-known-
restrictions status, matches the scene subject, and passes image validation.
"""
import re
from urllib.parse import quote

import requests

HEADERS = {
    "User-Agent": "GlobalHistoryDocBot/1.5 (free public-domain documentary media retrieval)"
}
SEARCH_TIMEOUT = (4, 9)
DOWNLOAD_TIMEOUT = (5, 12)
MAX_DOWNLOAD_BYTES = 15 * 1024 * 1024
STOP_WORDS = {
    "the", "and", "for", "from", "with", "into", "over", "under", "this",
    "that", "lost", "history", "historical", "documentary", "scene",
    "visual", "image", "images", "footage", "age", "maze",
}


def _tokens(value):
    return {
        x for x in re.findall(r"[a-z0-9]+", str(value or "").lower())
        if len(x) > 2 and x not in STOP_WORDS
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


def _download_image(url):
    if not isinstance(url, str) or not url.startswith("https://"):
        return None
    try:
        with requests.get(
            url, headers=HEADERS, timeout=DOWNLOAD_TIMEOUT, stream=True
        ) as response:
            response.raise_for_status()
            if not response.headers.get("Content-Type", "").lower().startswith("image/"):
                return None
            chunks, total = [], 0
            for chunk in response.iter_content(64 * 1024):
                if not chunk:
                    continue
                total += len(chunk)
                if total > MAX_DOWNLOAD_BYTES:
                    print("[Archive Visual] Candidate image exceeded 15 MB; skipped.")
                    return None
                chunks.append(chunk)
            content = b"".join(chunks)
            return content if len(content) >= 12000 else None
    except requests.RequestException as exc:
        print(f"[Archive Visual] Image download skipped: {type(exc).__name__}.")
        return None


def _query_variants(query):
    words = [w for w in re.findall(r"[A-Za-z0-9']+", str(query or "")) if len(w) > 2]
    variants = []
    for candidate in (" ".join(words[:7]), " ".join(words[:3])):
        candidate = candidate.strip()
        if candidate and candidate.lower() not in [v.lower() for v in variants]:
            variants.append(candidate)
    return variants[:2]


def _library_of_congress(queries, query_tokens):
    for query in queries:
        try:
            response = requests.get(
                "https://www.loc.gov/search/",
                params={"fo": "json", "q": query, "c": 20, "at": "results"},
                headers=HEADERS,
                timeout=SEARCH_TIMEOUT,
            )
            response.raise_for_status()
            results = response.json().get("results", [])
            print(f"[Archive Visual] Library of Congress query '{query[:90]}' returned {len(results)} records.")
        except (requests.RequestException, ValueError) as exc:
            print(f"[Archive Visual] Library of Congress query unavailable: {type(exc).__name__}.")
            continue

        ranked = []
        for item in results:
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
            overlap = len(query_tokens.intersection(_tokens(title + " " + description)))
            if query_tokens and overlap == 0:
                continue
            image_urls = item.get("image_url") or []
            if isinstance(image_urls, str):
                image_urls = [image_urls]
            for image_url in image_urls[:2]:
                ranked.append((overlap, title, image_url, str(rights)))
        ranked.sort(key=lambda row: row[0], reverse=True)
        for overlap, title, url, rights in ranked[:4]:
            content = _download_image(url)
            if content:
                print(f"[Archive Visual] Verified Library of Congress public-domain still ({overlap} subject matches): {title[:120]}")
                return {"source": "Library of Congress", "title": title, "content": content, "rights": rights}
    return None


def _internet_archive(queries, query_tokens):
    for query in queries:
        # Search title and description rather than requiring an exact quoted
        # phrase. Many Archive records are catalogued under a shorter subject.
        escaped = query.replace('"', " ").strip()
        ia_query = f'mediatype:image AND (title:("{escaped}") OR description:("{escaped}"))'
        try:
            response = requests.get(
                "https://archive.org/advancedsearch.php",
                params={
                    "q": ia_query,
                    "fl[]": ["identifier", "title", "description"],
                    "rows": 12,
                    "page": 1,
                    "output": "json",
                },
                headers=HEADERS,
                timeout=SEARCH_TIMEOUT,
            )
            response.raise_for_status()
            docs = response.json().get("response", {}).get("docs", [])
            print(f"[Archive Visual] Internet Archive query '{query[:90]}' returned {len(docs)} records.")
        except (requests.RequestException, ValueError) as exc:
            print(f"[Archive Visual] Internet Archive search unavailable: {type(exc).__name__}.")
            continue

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

        for overlap, identifier, title in ranked[:5]:
            try:
                meta_response = requests.get(
                    f"https://archive.org/metadata/{quote(identifier, safe='')}",
                    headers=HEADERS,
                    timeout=SEARCH_TIMEOUT,
                )
                meta_response.raise_for_status()
                item_data = meta_response.json()
                metadata = item_data.get("metadata", {})
                license_text = " ".join(
                    str(metadata.get(k) or "")
                    for k in ("licenseurl", "rights", "license")
                )
                if not _public_domain(license_text):
                    continue
                candidates = []
                for file_info in item_data.get("files", []):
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
    """Return a verified, subject-relevant archive still, or None."""
    tokens = set(query_tokens or _tokens(query))
    queries = _query_variants(query)
    if not queries:
        print("[Archive Visual] No usable subject terms; skipping archive search.")
        return None
    print(f"[Archive Visual] Trying free archives with {len(queries)} bounded subject queries.")
    result = _library_of_congress(queries, tokens)
    if result:
        return result
    result = _internet_archive(queries, tokens)
    if result:
        return result
    print("[Archive Visual] Both free archive sources exhausted their bounded relevant searches.")
    return None
