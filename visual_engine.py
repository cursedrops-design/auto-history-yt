import os
import math
import json
import hashlib
import time
import random
import re
import requests
import cv2
import numpy as np
import subprocess
from PIL import Image
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from archive_visual_sources import fetch_free_historical_image
def run_cmd(cmd):
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# Wikimedia Commons asks clients to avoid burst traffic. Keep requests spaced
# across every visual segment in this process and respect server Retry-After.
_COMMONS_NEXT_REQUEST_AT = 0.0
_COMMONS_BLOCKED_UNTIL = 0.0


def commons_get(url, **kwargs):
    global _COMMONS_NEXT_REQUEST_AT, _COMMONS_BLOCKED_UNTIL
    headers = dict(kwargs.pop("headers", {}) or {})
    headers.setdefault("User-Agent", "GlobalHistoryDocBot/1.3 (documentary media retrieval)")
    kwargs["headers"] = headers

    now = time.monotonic()
    if now < _COMMONS_BLOCKED_UNTIL:
        blocked = requests.Response()
        blocked.status_code = 429
        blocked.url = url
        blocked._content = b"Wikimedia circuit breaker is open"
        blocked.headers["Retry-After"] = str(max(1, int(_COMMONS_BLOCKED_UNTIL - now)))
        print("[Visual] Wikimedia circuit breaker open; skipping further requests for this cooldown.")
        return blocked

    wait = _COMMONS_NEXT_REQUEST_AT - time.monotonic()
    if wait > 0:
        time.sleep(wait)
    response = requests.get(url, **kwargs)
    _COMMONS_NEXT_REQUEST_AT = time.monotonic() + 1.5
    if response.status_code == 429:
        retry_after = response.headers.get("Retry-After", "")
        try:
            cooldown = float(retry_after) if retry_after else 120.0
        except (TypeError, ValueError):
            cooldown = 120.0
        _COMMONS_BLOCKED_UNTIL = time.monotonic() + min(300.0, max(60.0, cooldown))
        print(f"[Visual] Wikimedia HTTP 429; opening {int(_COMMONS_BLOCKED_UNTIL - time.monotonic())}s circuit breaker.")
    return response


def _commons_used_assets_path(out_mp4):
    return os.path.join(os.path.dirname(os.path.abspath(out_mp4)), "used_commons_visuals.json")


def _load_used_commons_assets(out_mp4):
    path = _commons_used_assets_path(out_mp4)
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        if isinstance(data, dict):
            return {
                "titles": list(data.get("titles", [])),
                "sha256": list(data.get("sha256", [])),
            }
    except (OSError, json.JSONDecodeError):
        pass
    return {"titles": [], "sha256": []}


def _remember_commons_asset(out_mp4, title, content, source="Wikimedia Commons"):
    path = _commons_used_assets_path(out_mp4)
    data = _load_used_commons_assets(out_mp4)
    title_key = str(title).strip().lower()
    digest = hashlib.sha256(content).hexdigest()
    if title_key and title_key not in data["titles"]:
        data["titles"].append(title_key)
    if digest not in data["sha256"]:
        data["sha256"].append(digest)
    temp = path + ".tmp"
    with open(temp, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
    os.replace(temp, path)

    # Keep the original, verified subject-matched stills in this run's build
    # cache so a temporary Commons outage does not force chapter regeneration.
    pool_dir = os.path.join(os.path.dirname(os.path.abspath(out_mp4)), "verified_historical_image_pool")
    os.makedirs(pool_dir, exist_ok=True)
    # Bound the reusable cache: reject unusually large originals and retain
    # only the newest 80 verified stills to keep Actions cache size controlled.
    if len(content) > 15 * 1024 * 1024:
        print("[Visual Cache] Skipping oversized historical still (>15 MB).")
        return
    image_path = os.path.join(pool_dir, f"{digest}.img")
    if not os.path.exists(image_path):
        temp_image = image_path + ".tmp"
        with open(temp_image, "wb") as handle:
            handle.write(content)
        os.replace(temp_image, image_path)
    manifest_path = os.path.join(pool_dir, f"{digest}.json")
    manifest_tmp = manifest_path + ".tmp"
    with open(manifest_tmp, "w", encoding="utf-8") as handle:
        json.dump({"title": str(title), "sha256": digest, "source": str(source), "saved_at": time.time()}, handle, ensure_ascii=False)
    os.replace(manifest_tmp, manifest_path)

    manifests = []
    for filename in os.listdir(pool_dir):
        if filename.endswith(".json"):
            try:
                with open(os.path.join(pool_dir, filename), "r", encoding="utf-8") as handle:
                    entry = json.load(handle)
                manifests.append((float(entry.get("saved_at", 0)), filename, str(entry.get("sha256", ""))))
            except (OSError, ValueError, TypeError):
                continue
    manifests.sort(reverse=True)
    for _, filename, old_digest in manifests[80:]:
        for stale_path in (
            os.path.join(pool_dir, filename),
            os.path.join(pool_dir, f"{old_digest}.img"),
        ):
            try:
                os.remove(stale_path)
            except OSError:
                pass


def _reuse_cached_historical_image(out_mp4, query_tokens, used_hashes):
    pool_dir = os.path.join(os.path.dirname(os.path.abspath(out_mp4)), "verified_historical_image_pool")
    if not os.path.isdir(pool_dir):
        return None
    candidates = []
    for name in os.listdir(pool_dir):
        if not name.endswith(".json"):
            continue
        meta_path = os.path.join(pool_dir, name)
        try:
            with open(meta_path, "r", encoding="utf-8") as handle:
                meta = json.load(handle)
            title = str(meta.get("title", ""))
            digest = str(meta.get("sha256", ""))
            title_tokens = set(re.findall(r"[a-z0-9]+", title.lower()))
            matches = len(query_tokens.intersection(title_tokens))
            image_path = os.path.join(pool_dir, f"{digest}.img")
            if digest and os.path.isfile(image_path) and matches > 0:
                candidates.append((matches, title, digest, image_path))
        except (OSError, ValueError, TypeError):
            continue
    if not candidates:
        return None
    # Prefer the strongest title match; rotate deterministically across matches.
    candidates.sort(
        key=lambda item: (
            -item[0],
            -os.path.getmtime(item[3]),
            item[2],
        )
    )
    selected = candidates[0]
    with open(selected[3], "rb") as source, open(f"{out_mp4}_base.png", "wb") as target:
        target.write(source.read())
    if not is_valid_image(f"{out_mp4}_base.png"):
        try:
            os.remove(f"{out_mp4}_base.png")
        except OSError:
            pass
        return None
    print(
        "[Visual] Reusing cached verified historical still "
        f"({selected[0]} subject-token matches): {selected[1][:120]}"
    )
    return selected[1]


def is_valid_video(path):
    """Verifies that the generated video exists, is non-empty, and is NOT a blank/black screen."""
    if not path or not os.path.exists(path) or os.path.getsize(path) < 15000:
        return False
    try:
        cap = cv2.VideoCapture(path)
        if not cap.isOpened():
            cap.release()
            return False
        frame_count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        if frame_count < 5:
            cap.release()
            return False
        non_blank_frames = 0
        for pos in [0, frame_count // 2, max(0, frame_count - 2)]:
            cap.set(cv2.CAP_PROP_POS_FRAMES, pos)
            ret, frame = cap.read()
            if ret and frame is not None:
                if np.mean(frame) > 12.0 and np.std(frame) > 8.0:
                    non_blank_frames += 1
        cap.release()
        return non_blank_frames >= 2
    except Exception:
        return False


def render_guaranteed_procedural_scene(seed_text, duration_sec, out_mp4):
    """
    100% offline, zero-API-dependency dynamic historical radar/parchment motion scene.
    Guarantees the screen NEVER goes black or fails even if every external API is down.
    """
    fps = 24
    total_frames = max(int(round(float(duration_sec) * fps)), 1)
    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    raw_mp4 = f"{out_mp4}_proc_raw.mp4"
    writer = cv2.VideoWriter(raw_mp4, fourcc, fps, (1920, 1080))
    if not writer.isOpened():
        raise RuntimeError("Could not open 1920x1080/24fps emergency scene writer.")

    rng = np.random.default_rng(abs(hash(seed_text)) % (2**32))
    base_bg = np.zeros((1080, 1920, 3), dtype=np.uint8)
    base_bg[:, :] = (28, 36, 48)
    noise = rng.integers(-12, 12, (1080, 1920, 3), dtype=np.int16)
    base_bg = np.clip(base_bg.astype(np.int16) + noise, 15, 75).astype(np.uint8)

    centers = [(int(rng.integers(300, 1620)), int(rng.integers(200, 880))) for _ in range(4)]
    num_particles = 110
    px = rng.uniform(0, 1920, num_particles)
    py = rng.uniform(0, 1080, num_particles)
    pvx = rng.uniform(0.6, 2.2, num_particles)
    pvy = rng.uniform(-1.5, -0.3, num_particles)

    for f in range(total_frames):
        frame = base_bg.copy()
        progress = f / float(total_frames)

        shift_x = int(progress * 120) % 120
        shift_y = int(progress * 80) % 120
        for gx in range(shift_x, 1920, 120):
            cv2.line(frame, (gx, 0), (gx, 1080), (55, 68, 85), 1)
        for gy in range(shift_y, 1080, 120):
            cv2.line(frame, (0, gy), (1920, gy), (55, 68, 85), 1)

        for idx, (cx, cy) in enumerate(centers):
            for r_step in range(1, 5):
                radius = int((r_step * 95 + progress * 140 + idx * 30) % 420)
                cv2.circle(frame, (cx, cy), radius, (65, 115, 165), 2)

        angle = progress * 2 * math.pi
        end_x = int(960 + 850 * math.cos(angle))
        end_y = int(540 + 850 * math.sin(angle))
        cv2.line(frame, (960, 540), (end_x, end_y), (80, 165, 220), 2)
        cv2.circle(frame, (960, 540), 180, (70, 140, 195), 2)

        px = (px + pvx) % 1920
        py = (py + pvy) % 1080
        for i in range(num_particles):
            cv2.circle(frame, (int(px[i]), int(py[i])), 3, (140, 195, 245), -1)

        writer.write(frame)

    writer.release()
    run_cmd([
        "ffmpeg", "-y", "-i", raw_mp4,
        "-t", str(max(float(duration_sec), 0.1)),
        "-vf", "scale=1920:1080:force_original_aspect_ratio=decrease,pad=1920:1080:(ow-iw)/2:(oh-ih)/2,fps=24",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
        "-pix_fmt", "yuv420p", "-r", "24", out_mp4
    ])
    if os.path.exists(raw_mp4):
        os.remove(raw_mp4)
    return out_mp4


def render_map_animation(route_points, duration_sec, out_mp4):
    """Creates an animated map with moving route line, glowing arrow head, and location labels."""
    try:
        fps = 24
        total_frames = max(int(duration_sec * fps), 24)
        frames_dir = f"{out_mp4}_frames"
        os.makedirs(frames_dir, exist_ok=True)

        valid_pts = []
        if isinstance(route_points, list):
            for p in route_points:
                if isinstance(p, dict) and "lat" in p and "lon" in p:
                    try:
                        valid_pts.append({
                            "name": str(p.get("name", "Location"))[:28],
                            "lat": float(p["lat"]),
                            "lon": float(p["lon"]),
                        })
                    except Exception:
                        pass

        if len(valid_pts) < 2:
            # Never invent a generic route for an unrelated historical scene.
            print("[Visual Quality Gate] MAP segment has no verified route coordinates; skipping map.")
            return None

        lats = [p["lat"] for p in valid_pts]
        lons = [p["lon"] for p in valid_pts]
        pad_lat = max(12.0, (max(lats) - min(lats)) * 0.6)
        pad_lon = max(18.0, (max(lons) - min(lons)) * 0.6)

        min_lat, max_lat = min(lats) - pad_lat, max(lats) + pad_lat
        min_lon, max_lon = min(lons) - pad_lon, max(lons) + pad_lon

        dense_lons, dense_lats = [], []
        steps_per_leg = max(1, total_frames // (len(valid_pts) - 1))
        for i in range(len(valid_pts) - 1):
            p1, p2 = valid_pts[i], valid_pts[i + 1]
            for s in range(steps_per_leg):
                t = s / float(steps_per_leg)
                dense_lons.append(p1["lon"] + (p2["lon"] - p1["lon"]) * t)
                dense_lats.append(p1["lat"] + (p2["lat"] - p1["lat"]) * t)
        dense_lons.append(valid_pts[-1]["lon"])
        dense_lats.append(valid_pts[-1]["lat"])

        for f_idx in range(total_frames):
            idx = min(f_idx, len(dense_lons) - 1)
            fig, ax = plt.subplots(figsize=(12.8, 7.2), dpi=150)
            fig.patch.set_facecolor("#1e1915")
            ax.set_facecolor("#29221c")

            ax.grid(True, color="#524538", linestyle="--", linewidth=0.8, alpha=0.7)
            ax.set_xlim(min_lon, max_lon)
            ax.set_ylim(min_lat, max_lat)
            ax.tick_params(colors="#b5a391", labelsize=8)

            ax.plot(dense_lons[: idx + 1], dense_lats[: idx + 1], color="#e63946", linewidth=4.0, zorder=4)

            if idx > 0:
                dx = dense_lons[idx] - dense_lons[max(0, idx - 3)]
                dy = dense_lats[idx] - dense_lats[max(0, idx - 3)]
                ax.annotate(
                    "",
                    xy=(dense_lons[idx], dense_lats[idx]),
                    xytext=(dense_lons[idx] - dx * 0.1, dense_lats[idx] - dy * 0.1),
                    arrowprops=dict(arrowstyle="-|>", color="#ffb703", lw=4, mutation_scale=24),
                    zorder=6,
                )

            for p in valid_pts:
                ax.scatter(p["lon"], p["lat"], color="#ffb703", s=95, edgecolors="#14110f", linewidth=2, zorder=5)
                ax.text(
                    p["lon"],
                    p["lat"] + (pad_lat * 0.08),
                    p["name"].upper(),
                    color="#f1faee",
                    fontsize=12,
                    fontweight="bold",
                    ha="center",
                    bbox=dict(boxstyle="round,pad=0.3", facecolor="#14110f", edgecolor="#e63946", alpha=0.9),
                    zorder=7,
                )

            plt.tight_layout(pad=0.5)
            frame_path = os.path.join(frames_dir, f"frame_{f_idx:05d}.png")
            plt.savefig(frame_path, facecolor=fig.get_facecolor())
            plt.close(fig)

        run_cmd([
            "ffmpeg", "-y", "-framerate", str(fps),
            "-i", os.path.join(frames_dir, "frame_%05d.png"),
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
            "-pix_fmt", "yuv420p", "-r", "24", out_mp4
        ])
        for f in os.listdir(frames_dir):
            os.remove(os.path.join(frames_dir, f))
        os.rmdir(frames_dir)
        if is_valid_video(out_mp4):
            return out_mp4
    except Exception:
        pass
    return None


def fetch_wikimedia_broll(query, duration_sec, out_mp4):
    """Fetches archival video from Wikimedia with concise queries and bounded 429 backoff."""
    raw_vid = f"{out_mp4}_raw.webm"
    headers = {"User-Agent": "GlobalHistoryDocBot/1.1 (documentary media retrieval)"}
    stop_words = {
        "cinematic", "historical", "documentary", "scene", "footage", "visual", "wide", "shot",
        "photorealistic", "lighting", "dramatic", "detailed", "detail", "camera", "framing",
        "golden", "hour", "torchlight", "illumination", "period", "accurate", "setting",
        "clothing", "objects", "action", "portrait", "aging", "faded", "featuring", "showing",
        "with", "from", "into", "over", "under", "the", "and", "for", "that", "this",
    }
    words = []
    for word in str(query or "").replace("/", " ").replace("-", " ").split():
        clean = "".join(ch for ch in word if ch.isalnum() or ch in "'")
        if clean and len(clean) > 2 and clean.lower() not in stop_words and clean.lower() not in {w.lower() for w in words}:
            words.append(clean[:32])
        if len(words) >= 5:
            break
    search_term = " ".join(words) or "history archive"
    url = "https://commons.wikimedia.org/w/api.php"
    params = {
        "action": "query", "format": "json", "generator": "search",
        "gsrnamespace": 6, "gsrlimit": 4,
        "gsrsearch": f"{search_term} filetype:video",
        "prop": "imageinfo", "iiprop": "url",
    }
    try:
        response = None
        try:
            response = commons_get(url, params=params, headers=headers, timeout=15)
            response.raise_for_status()
        except requests.RequestException as search_error:
            print(f"[Visual] Wikimedia B-roll search unavailable: {type(search_error).__name__}.")
            return None
        if response is None or response.status_code >= 400:
            print("[Visual] Wikimedia B-roll search unavailable; using the next visual fallback.")
            return None
        pages = response.json().get("query", {}).get("pages", {})
        print(f"[Visual] Wikimedia B-roll query '{search_term}' returned {len(pages)} files.")
        for page in pages.values():
            info = (page.get("imageinfo") or [{}])[0]
            vid_url = info.get("url", "")
            if not vid_url.lower().endswith((".webm", ".ogv", ".mp4")):
                continue
            try:
                r = commons_get(vid_url, headers=headers, timeout=30)
                if r.status_code == 429 or r.status_code >= 500:
                    print(f"[Visual] Wikimedia media HTTP {r.status_code}; skipping to avoid wasting scene time.")
                    continue
                r.raise_for_status()
                if len(r.content) <= 50000:
                    continue
                with open(raw_vid, "wb") as f:
                    f.write(r.content)
                run_cmd([
                    "ffmpeg", "-y", "-stream_loop", "-1", "-i", raw_vid,
                    "-t", str(duration_sec),
                    "-vf", "scale=1920:1080:force_original_aspect_ratio=increase,crop=1920:1080,eq=brightness=0.05:contrast=1.1:saturation=0.9",
                    "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
                    "-pix_fmt", "yuv420p", "-r", "24", out_mp4
                ])
                if is_valid_video(out_mp4):
                    return out_mp4
            except Exception as exc:
                print(f"[Visual] Skipping Wikimedia B-roll candidate: {type(exc).__name__}: {exc}")
            finally:
                if os.path.exists(raw_vid):
                    os.remove(raw_vid)
    except Exception as exc:
        print(f"[Visual Diagnostic] Wikimedia B-roll failed: {type(exc).__name__}: {exc}")
    return None

def is_valid_image(img_path):
    if not os.path.exists(img_path) or os.path.getsize(img_path) < 10000:
        return False
    img = cv2.imread(img_path)
    if img is None:
        return False
    return np.mean(img) > 15.0 and np.std(img) > 10.0


def generate_25d_parallax_vfx(prompt, duration_sec, out_mp4):
    """Animates a subject-matched Wikimedia historical image with fast FFmpeg camera motion."""
    img_path = f"{out_mp4}_base.png"
    generated = False
    # Wikimedia Commons is the only visual source: no hosted image-generation endpoint.
    stop_words = {
        "cinematic", "historical", "documentary", "scene", "footage", "visual", "wide", "shot",
        "photorealistic", "lighting", "dramatic", "detailed", "detail", "camera", "framing",
        "golden", "hour", "torchlight", "illumination", "period", "accurate", "setting",
        "clothing", "objects", "action", "portrait", "aging", "faded", "featuring", "showing",
        "with", "from", "into", "over", "under", "the", "and", "for", "that", "this",
    }
    words = []
    for raw_word in str(prompt or "").replace("/", " ").replace("-", " ").split():
        word = "".join(ch for ch in raw_word.strip(".,:;()[]{}") if ch.isalnum() or ch in "'")
        if word and len(word) > 2 and word.lower() not in stop_words and word.lower() not in {w.lower() for w in words}:
            words.append(word[:32])
        if len(words) >= 8:
            break

    query_tokens = {word.lower() for word in words if len(word) > 3}
    used_assets = _load_used_commons_assets(out_mp4)
    used_titles = set(used_assets.get("titles", []))
    used_hashes = set(used_assets.get("sha256", []))
    subject_words = words or ["history", "archive"]
    search_terms = list(dict.fromkeys([
        " ".join(subject_words),
        " ".join(subject_words[:5]),
        " ".join(subject_words[:3]),
        " ".join(subject_words[:2]),
    ]))
    search_url = "https://commons.wikimedia.org/w/api.php"
    headers = {"User-Agent": "GlobalHistoryDocBot/1.2 (documentary media retrieval)"}

    for search_term in search_terms:
        search_params = {
            "action": "query", "format": "json", "generator": "search",
            "gsrnamespace": 6, "gsrlimit": 12,
            "gsrsearch": f"{search_term} filetype:bitmap",
            "prop": "imageinfo", "iiprop": "url|mime",
        }
        response = None
        try:
            response = commons_get(search_url, params=search_params, headers=headers, timeout=20)
            response.raise_for_status()
        except requests.RequestException as search_error:
            print(f"[Visual] Wikimedia search failed after rate-aware retries: {type(search_error).__name__}: {search_error}")
            response = None

        if response is None:
            continue
        pages = list(response.json().get("query", {}).get("pages", {}).values())
        print(f"[Visual] Wikimedia image search '{search_term[:90]}' returned {len(pages)} files.")

        # Search ranking alone is not enough: require at least one meaningful
        # subject-token match in the Commons filename/title before downloading.
        def relevance(page):
            title_tokens = set(re.findall(r"[a-z0-9]+", str(page.get("title", "")).lower()))
            return len(query_tokens.intersection(title_tokens))

        pages.sort(key=relevance, reverse=True)
        for page in pages:
            title = str(page.get("title", "untitled"))
            if title.strip().lower() in used_titles:
                print(f"[Visual Quality Gate] Skipping already-used Commons file: {title[:120]}")
                continue
            if query_tokens and relevance(page) < 1:
                print(f"[Visual Quality Gate] Skipping weak Commons title match: {title[:120]}")
                continue
            info = (page.get("imageinfo") or [{}])[0]
            mime, image_url = info.get("mime", ""), info.get("url", "")
            if mime not in ("image/jpeg", "image/png", "image/webp") or not image_url:
                continue

            image_response = None
            try:
                image_response = commons_get(image_url, headers=headers, timeout=25)
                image_response.raise_for_status()
            except requests.RequestException as download_error:
                print(f"[Visual] Skipping unavailable Wikimedia file after rate-aware retries: {type(download_error).__name__}.")
                image_response = None

            if image_response is None or len(image_response.content) < 12000:
                continue
            digest = hashlib.sha256(image_response.content).hexdigest()
            if digest in used_hashes:
                print(f"[Visual Quality Gate] Skipping duplicate Commons image bytes: {title[:120]}")
                continue
            with open(img_path, "wb") as image_file:
                image_file.write(image_response.content)
            if is_valid_image(img_path):
                generated = True
                _remember_commons_asset(out_mp4, title, image_response.content)
                used_titles.add(title.strip().lower())
                used_hashes.add(digest)
                print(f"[Visual] Using unique subject-matched Wikimedia Commons image ({relevance(page)} title-token matches): {title[:140]}")
                break
        if generated:
            break

    if not generated:
        if os.path.exists(img_path):
            os.remove(img_path)

        # Try independent, free public-domain archives before reusing an older
        # cached still. Both sources are keyless and have bounded request counts.
        archive_query = " ".join(subject_words[:6])
        print(f"[Archive Visual] Commons yielded no usable still; starting independent archive fallback for: {archive_query[:120]}")
        try:
            archive_asset = fetch_free_historical_image(archive_query, query_tokens)
        except Exception as archive_error:
            # Archive failures must never prevent the validated cache fallback.
            print(f"[Archive Visual] Unexpected archive fallback error: {type(archive_error).__name__}; checking verified cache next.")
            archive_asset = None
        if archive_asset:
            archive_bytes = archive_asset.get("content", b"")
            try:
                with open(img_path, "wb") as image_file:
                    image_file.write(archive_bytes)
                if is_valid_image(img_path):
                    generated = True
                    _remember_commons_asset(
                        out_mp4,
                        archive_asset.get("title") or archive_query,
                        archive_bytes,
                        source=archive_asset.get("source") or "Public archive",
                    )
                    print(
                        "[Visual] Using verified free public-domain archive image: "
                        f"{archive_asset.get('source')} — {str(archive_asset.get('title', ''))[:120]}"
                    )
                else:
                    print("[Archive Visual] Archive candidate failed image validation; checking verified cache next.")
                    try:
                        os.remove(img_path)
                    except OSError:
                        pass
            except OSError as archive_write_error:
                print(f"[Archive Visual] Could not stage archive image: {type(archive_write_error).__name__}; checking verified cache next.")
                archive_asset = None

        if not generated:
            cached_title = None
        if not generated:
            cached_title = _reuse_cached_historical_image(out_mp4, query_tokens, used_hashes)
        if not generated and cached_title:
            generated = True
            print("[Visual Quality Gate] Cached still passed subject-title relevance and image validation.")
        elif not generated:
            print("[Visual Quality Gate] No relevant verified public-domain archive or cached image was available; refusing abstract placeholder visuals.")
            return None

    try:
        # Render camera motion in FFmpeg instead of drawing every frame in Python.
        # The source remains a real, subject-matched Wikimedia image; no abstract
        # particles or synthetic overlays are added over historical material.
        total_frames = max(int(round(float(duration_sec) * 24)), 24)
        motion_variant = sum(str(prompt).encode("utf-8")) % 4
        center_x = "iw/2-(iw/zoom/2)"
        center_y = "ih/2-(ih/zoom/2)"
        pan_x = [
            center_x,
            f"(iw-iw/zoom)*on/{total_frames}",
            f"(iw-iw/zoom)*(1-on/{total_frames})",
            center_x,
        ][motion_variant]
        pan_y = [
            center_y,
            center_y,
            center_y,
            f"(ih-ih/zoom)*on/{total_frames}",
        ][motion_variant]

        run_cmd([
            "ffmpeg", "-y",
            "-loop", "1", "-framerate", "24", "-i", img_path,
            "-t", str(max(float(duration_sec), 0.1)),
            "-vf",
            "scale=2160:1215:force_original_aspect_ratio=increase,"
            "crop=1920:1080,"
            f"zoompan=z='min(zoom+0.0001,1.12)':x='{pan_x}':y='{pan_y}':"
            "d=1:s=1920x1080:fps=24",
            "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
            "-pix_fmt", "yuv420p", "-r", "24", out_mp4,
        ])
        if os.path.exists(img_path):
            os.remove(img_path)
        if is_valid_video(out_mp4):
            print(f"[Visual] Historical still rendered with FFmpeg camera motion (variant {motion_variant + 1}/4).")
            return out_mp4
    except Exception as render_error:
        print(f"[Visual Diagnostic] FFmpeg historical-image motion failed: {type(render_error).__name__}: {render_error}")
        if os.path.exists(img_path):
            os.remove(img_path)

    print("[Visual Quality Gate] Historical image animation failed; no generic placeholder will be rendered.")
    return None


def generate_ai_motion_clip(prompt, duration_sec, out_mp4):
    """Uses a subject-matched Wikimedia still with FFmpeg camera motion; no AI video API is called."""
    print("[Visual] AI video generation is not used; rendering a Commons-image camera-motion fallback.")
    return generate_25d_parallax_vfx(prompt, duration_sec, out_mp4)
