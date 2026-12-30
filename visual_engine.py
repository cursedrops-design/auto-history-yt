import os
import hashlib
import math
import time
import random
import requests
import cv2
import numpy as np
import subprocess
from PIL import Image
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
def run_cmd(cmd):
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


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


def _wikimedia_query_variants(query):
    """Build short, factual Commons searches, excluding narration and shot directions."""
    stop = {
        "cinematic","historical","history","documentary","scene","footage","visual","wide","shot",
        "photorealistic","lighting","dramatic","detailed","detail","camera","framing","golden",
        "hour","torchlight","illumination","period","accurate","setting","clothing","objects",
        "action","portrait","aging","faded","featuring","showing","sweeping","drone","piled",
        "rows","lure","search","depicting","illustrating","view","closeup","close","with",
        "from","into","over","under","the","and","for","that","this","during","after","before",
        "against","across","near","while","where",
    }
    words = []
    for raw in str(query or "").replace("/", " ").replace("-", " ").split():
        word = "".join(ch for ch in raw.strip(".,:;()[]{}!?") if ch.isalnum() or ch in "'")
        if word and len(word) > 2 and word.lower() not in stop and word.lower() not in {w.lower() for w in words}:
            words.append(word[:32])
    variants = []
    for candidate in (" ".join(words[:7]), " ".join(words[:4]), " ".join(words[:2]), " ".join(words)):
        if candidate and candidate.lower() not in {x.lower() for x in variants}:
            variants.append(candidate)
    return variants[:4]


def fetch_wikimedia_broll(query, duration_sec, out_mp4):
    """Fetch archival video using several short, subject-only Wikimedia Commons queries."""
    raw_vid = f"{out_mp4}_raw.webm"
    headers = {"User-Agent": "GlobalHistoryDocBot/1.2 (documentary media retrieval)"}
    url = "https://commons.wikimedia.org/w/api.php"
    seen_pages = set()
    try:
        for search_term in (_wikimedia_query_variants(query) or ["history archive"]):
            params = {
                "action": "query", "format": "json", "generator": "search",
                "gsrnamespace": 6, "gsrlimit": 10, "gsrsearch": search_term,
                "prop": "imageinfo", "iiprop": "url|mime",
            }
            response = None
            for attempt in range(2):
                response = requests.get(url, params=params, headers=headers, timeout=15)
                if response.status_code != 429 and response.status_code < 500:
                    response.raise_for_status()
                    break
                if attempt == 0:
                    retry_after = response.headers.get("Retry-After", "")
                    try:
                        delay = min(8, max(2, int(retry_after))) if retry_after else 3
                    except ValueError:
                        delay = 3
                    print(f"[Visual] Wikimedia search HTTP {response.status_code}; retrying in {delay}s.")
                    time.sleep(delay)
            if response is None or response.status_code >= 400:
                print("[Visual] Wikimedia B-roll query unavailable; trying a shorter subject query.")
                continue
            pages = response.json().get("query", {}).get("pages", {})
            print(f"[Visual] Wikimedia B-roll query '{search_term}' returned {len(pages)} files.")
            for page in pages.values():
                page_id = page.get("pageid")
                if page_id in seen_pages:
                    continue
                seen_pages.add(page_id)
                info = (page.get("imageinfo") or [{}])[0]
                vid_url = info.get("url", "")
                mime = info.get("mime", "")
                if not (vid_url.lower().endswith((".webm", ".ogv", ".mp4")) or mime in ("video/webm", "video/ogg", "video/mp4")):
                    continue
                try:
                    r = requests.get(vid_url, headers=headers, timeout=30)
                    if r.status_code == 429 or r.status_code >= 500:
                        print(f"[Visual] Wikimedia media HTTP {r.status_code}; skipping candidate.")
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


def generate_25d_parallax_vfx(prompt, duration_sec, out_mp4, search_query=None):
    """Generates a high-res historical scene and applies 2.5D depth parallax + moving dust/embers VFX."""
    img_path = f"{out_mp4}_base.png"
    full_prompt = f"Cinematic historical documentary still, {prompt}, warm golden hour and torchlight illumination, rich detail, 8k film grain, photorealistic, no text"

    generated = False
    # Paid Hugging Face FLUX inference is disabled (HTTP 402; no billing).
    cache_dir = os.path.join("build_cache", "pollinations_image_cache")
    os.makedirs(cache_dir, exist_ok=True)
    cache_key = hashlib.sha256(full_prompt.encode("utf-8")).hexdigest()
    cache_path = os.path.join(cache_dir, cache_key + ".jpg")
    subject_cache_path = None
    if search_query:
        subject_key = hashlib.sha256(str(search_query).encode("utf-8")).hexdigest()
        subject_cache_path = os.path.join(cache_dir, "subject_" + subject_key + ".jpg")
    if os.path.exists(cache_path) and os.path.getsize(cache_path) > 12000 and is_valid_image(cache_path):
        try:
            import shutil
            shutil.copy2(cache_path, img_path)
            generated = is_valid_image(img_path)
            if generated:
                print("[Visual] Pollinations disk cache hit.")
        except Exception as cache_error:
            print(f"[Visual] Pollinations cache read skipped: {type(cache_error).__name__}.")

    # Primary no-key image provider: Pollinations (bounded retries, no billing).
    if not generated:
        for attempt in range(2):
            try:
                safe_q = requests.utils.quote(full_prompt[:900])
                seed = int(cache_key[:8], 16) % 999999 + 1
                image_response = requests.get(
                    f"https://image.pollinations.ai/prompt/{safe_q}?width=1920&height=1080&seed={seed}&nologo=true&enhance=true",
                    headers={"User-Agent": "GlobalHistoryDocBot/1.0"},
                    timeout=45,
                )
                content_type = image_response.headers.get("Content-Type", "")
                print(f"[Visual] Pollinations attempt {attempt + 1}: HTTP {image_response.status_code}, type={content_type}, bytes={len(image_response.content)}.")
                if image_response.status_code in (401, 402, 403):
                    print("[Visual] Pollinations is unavailable without payment/auth; skipping provider.")
                    break
                if image_response.status_code == 429 or image_response.status_code >= 500:
                    if attempt == 0:
                        time.sleep(1.5)
                    continue
                if image_response.status_code == 200 and content_type.startswith("image/") and len(image_response.content) > 12000:
                    with open(img_path, "wb") as image_file:
                        image_file.write(image_response.content)
                    if is_valid_image(img_path):
                        generated = True
                        try:
                            import shutil
                            shutil.copy2(img_path, cache_path)
                            if subject_cache_path:
                                shutil.copy2(img_path, subject_cache_path)
                        except Exception as cache_error:
                            print(f"[Visual] Pollinations cache write skipped: {type(cache_error).__name__}.")
                        print("[Visual] Pollinations historical image generation succeeded and cached.")
                        break
            except Exception as image_error:
                print(f"[Visual] Pollinations attempt {attempt + 1} failed: {type(image_error).__name__}: {image_error}")
                if attempt == 0:
                    time.sleep(1.5)

    # If Pollinations is rate-limited later in the same chapter, reuse a verified
    # chapter-subject image generated earlier in this run before going to Commons.
    if not generated and subject_cache_path and os.path.exists(subject_cache_path) and is_valid_image(subject_cache_path):
        try:
            import shutil
            shutil.copy2(subject_cache_path, img_path)
            generated = is_valid_image(img_path)
            if generated:
                print("[Visual] Pollinations unavailable; reusing verified chapter-subject image cache.")
        except Exception as cache_error:
            print(f"[Visual] Chapter-subject cache reuse skipped: {type(cache_error).__name__}.")

    # Secondary fallback: Wikimedia Commons, only when Pollinations and subject cache did not work.
    if not generated:
        try:
            search_url = "https://commons.wikimedia.org/w/api.php"
            # Commons searches use only the factual subject, not narration or shot directions.
            search_terms = _wikimedia_query_variants(search_query or prompt) or ["history archive"]
            seen_pages = set()
            for search_term in search_terms:
                search_params = {
                    "action": "query",
                    "format": "json",
                    "generator": "search",
                    "gsrnamespace": 6,
                    "gsrlimit": 10,
                    "gsrsearch": search_term,
                    "prop": "imageinfo",
                    "iiprop": "url|mime",
                }
                response = requests.get(
                    search_url, params=search_params,
                    headers={"User-Agent": "GlobalHistoryDocBot/1.0 (documentary media retrieval)"},
                    timeout=20,
                )
                response.raise_for_status()
                pages = response.json().get("query", {}).get("pages", {})
                print(f"[Visual] Wikimedia image search '{search_term[:90]}' returned {len(pages)} files.")
                for page in pages.values():
                    page_id = page.get("pageid")
                    if page_id in seen_pages:
                        continue
                    seen_pages.add(page_id)
                    info = (page.get("imageinfo") or [{}])[0]
                    mime, image_url = info.get("mime", ""), info.get("url", "")
                    if mime not in ("image/jpeg", "image/png", "image/webp") or not image_url:
                        continue
                    image_response = None
                    for download_attempt in range(3):
                        try:
                            image_response = requests.get(
                                image_url, headers={"User-Agent": "GlobalHistoryDocBot/1.1"},
                                timeout=25,
                            )
                            if image_response.status_code == 429 or image_response.status_code >= 500:
                                if download_attempt < 2:
                                    retry_after = image_response.headers.get("Retry-After", "")
                                    try:
                                        delay = min(20, max(1, int(retry_after))) if retry_after else 2 ** download_attempt
                                    except ValueError:
                                        delay = 2 ** download_attempt
                                    print(f"[Visual] Wikimedia download HTTP {image_response.status_code}; retrying in {delay}s.")
                                    time.sleep(delay)
                                    continue
                            image_response.raise_for_status()
                            break
                        except requests.RequestException as download_error:
                            print(f"[Visual] Skipping unavailable Wikimedia file: {type(download_error).__name__}.")
                            image_response = None
                            break
                    if image_response is None or len(image_response.content) < 12000:
                        continue
                    with open(img_path, "wb") as image_file:
                        image_file.write(image_response.content)
                    if is_valid_image(img_path):
                        generated = True
                        print("[Visual] Using Wikimedia Commons image: " + str(page.get("title", "untitled"))[:140])
                        break
                if generated:
                    break
        except Exception as image_error:
            print(f"[Visual] Wikimedia image fallback unavailable: {type(image_error).__name__}: {image_error}")

    if not generated:
        if os.path.exists(img_path):
            os.remove(img_path)
        print("[Visual Quality Gate] No real or generated historical image was available; refusing abstract placeholder visuals.")
        return None

    try:
        base = cv2.imread(img_path)
        base = cv2.resize(base, (2160, 1215))
        h, w, _ = base.shape

        fg_mask = np.zeros((h, w), dtype=np.float32)
        cv2.ellipse(fg_mask, (w // 2, int(h * 0.6)), (int(w * 0.28), int(h * 0.45)), 0, 0, 360, 1.0, -1)
        fg_mask = cv2.GaussianBlur(fg_mask, (151, 151), 0)
        fg_mask_3c = np.repeat(fg_mask[:, :, np.newaxis], 3, axis=2)

        fps = 24
        total_frames = max(int(duration_sec * fps), 24)
        fourcc = cv2.VideoWriter_fourcc(*"mp4v")
        raw_mp4 = f"{out_mp4}_raw.mp4"
        writer = cv2.VideoWriter(raw_mp4, fourcc, fps, (1920, 1080))

        num_particles = 90
        px = np.random.uniform(0, 1920, num_particles)
        py = np.random.uniform(0, 1080, num_particles)
        pvx = np.random.uniform(0.5, 2.5, num_particles)
        pvy = np.random.uniform(-1.8, -0.4, num_particles)
        psize = np.random.randint(2, 5, num_particles)

        for f in range(total_frames):
            progress = f / float(total_frames)
            bg_dx = int(20 + 80 * progress)
            bg_dy = int(10 + 30 * math.sin(progress * math.pi))
            fg_dx = int(10 + 160 * progress)
            fg_dy = int(10 + 50 * math.sin(progress * math.pi))

            bg_crop = base[bg_dy : bg_dy + 1080, bg_dx : bg_dx + 1920]
            fg_crop = base[fg_dy : fg_dy + 1080, fg_dx : fg_dx + 1920]
            mask_crop = fg_mask_3c[fg_dy : fg_dy + 1080, fg_dx : fg_dx + 1920]

            frame = (fg_crop * mask_crop + bg_crop * (1.0 - mask_crop)).astype(np.uint8)

            px = (px + pvx) % 1920
            py = (py + pvy) % 1080
            for i in range(num_particles):
                cv2.circle(frame, (int(px[i]), int(py[i])), int(psize[i]), (180, 210, 255), -1)

            flicker = 1.0 + 0.03 * math.sin(f * 0.7)
            frame = np.clip(frame * flicker, 0, 255).astype(np.uint8)
            writer.write(frame)

        writer.release()
        run_cmd([
            "ffmpeg", "-y", "-i", raw_mp4,
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
            "-pix_fmt", "yuv420p", "-r", "24", out_mp4
        ])
        if os.path.exists(raw_mp4):
            os.remove(raw_mp4)
        if os.path.exists(img_path):
            os.remove(img_path)

        if is_valid_video(out_mp4):
            return out_mp4
    except Exception:
        pass

    print("[Visual Quality Gate] Historical image animation failed; no generic placeholder will be rendered.")
    return None


def generate_ai_motion_clip(prompt, duration_sec, out_mp4, search_query=None):
    """Uses the no-key historical image/parallax route; paid HF video inference is disabled."""
    print("[Visual] Paid Hugging Face text-to-video is disabled; using free historical image fallback.")
    return generate_25d_parallax_vfx(prompt, duration_sec, out_mp4, search_query=search_query)
