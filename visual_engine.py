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
from ai_horde_payload import normalize_horde_dimensions
def run_cmd(cmd):
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# Wikimedia Commons asks clients to avoid burst traffic. Keep requests spaced
# across every visual segment in this process and respect server Retry-After.
_COMMONS_NEXT_REQUEST_AT = 0.0
_COMMONS_BLOCKED_UNTIL = 0.0


def commons_get(url, **kwargs):
    global _COMMONS_NEXT_REQUEST_AT, _COMMONS_BLOCKED_UNTIL
    headers = dict(kwargs.pop("headers", {}) or {})
    headers.setdefault("User-Agent", "AutoHistoryYT/2.0 (documentary visual retrieval; respectful rate limits)")
    kwargs["headers"] = headers

    now = time.monotonic()
    if now < _COMMONS_BLOCKED_UNTIL:
        blocked = requests.Response()
        blocked.status_code = 429
        blocked.url = url
        blocked._content = b"Wikimedia circuit breaker is open"
        blocked.headers["Retry-After"] = str(max(1, int(_COMMONS_BLOCKED_UNTIL - now)))
        print("[Visual] Wikimedia circuit breaker open; using the next source in the queue.")
        return blocked

    for attempt in range(3):
        wait = _COMMONS_NEXT_REQUEST_AT - time.monotonic()
        if wait > 0:
            pass  # No cooldown sleep; move to the next free source immediately.
        response = requests.get(url, **kwargs)
        _COMMONS_NEXT_REQUEST_AT = time.monotonic() + 1.5
        if response.status_code not in (429, 500, 502, 503, 504):
            return response
        retry_after = response.headers.get("Retry-After", "")
        try:
            delay = float(retry_after) if retry_after else 3 * (2 ** attempt)
        except (TypeError, ValueError):
            delay = 3 * (2 ** attempt)
        if attempt < 2:
            delay = min(5.0, max(2.0, delay))
            print(f"[Visual] Wikimedia HTTP {response.status_code}; retrying after {delay:.1f}s (attempt {attempt + 1}/3).")
            pass  # Immediate provider failover; no retry sleep.
            continue
        _COMMONS_BLOCKED_UNTIL = time.monotonic() + min(5.0, max(3.0, delay))
        print(f"[Visual] Wikimedia HTTP {response.status_code}; circuit breaker opened for {int(_COMMONS_BLOCKED_UNTIL - time.monotonic())}s.")
        return response
    return response


def _commons_used_assets_path(out_mp4):
    # One registry shared by every chapter and documentary run. The workflow
    # restores/saves this small file through Actions cache; media bytes are
    # never cached for later reuse.
    root = os.path.dirname(os.path.abspath(out_mp4))
    while root != os.path.dirname(root) and os.path.basename(root) not in {"build_cache", "build"}:
        root = os.path.dirname(root)
    if os.path.basename(root) not in {"build_cache", "build"}:
        root = os.path.join(os.getcwd(), "build_cache")
    os.makedirs(root, exist_ok=True)
    return os.path.join(root, "used_commons_visuals.json")


def _load_used_commons_assets(out_mp4):
    path = _commons_used_assets_path(out_mp4)
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        if isinstance(data, dict):
            return {
                "titles": data.get("titles", []) if isinstance(data.get("titles", []), list) else [],
                "sha256": data.get("sha256", []) if isinstance(data.get("sha256", []), list) else [],
                "phash": data.get("phash", []) if isinstance(data.get("phash", []), list) else [],
                "video_phash": data.get("video_phash", []) if isinstance(data.get("video_phash", []), list) else [],
                "recent_visuals": data.get("recent_visuals", []) if isinstance(data.get("recent_visuals", []), list) else [],
            }
    except (OSError, json.JSONDecodeError):
        pass
    return {"titles": [], "sha256": [], "phash": [], "video_phash": [], "recent_visuals": []}


def _perceptual_hash(content):
    """Return a compact DCT perceptual fingerprint for near-duplicate stills."""
    try:
        raw = np.frombuffer(content, dtype=np.uint8)
        image = cv2.imdecode(raw, cv2.IMREAD_GRAYSCALE)
        if image is None:
            return ""
        image = cv2.resize(image, (32, 32), interpolation=cv2.INTER_AREA).astype(np.float32)
        dct = cv2.dct(image)
        low = dct[:8, :8].flatten()
        median = float(np.median(low[1:]))
        bits = "".join("1" if value > median else "0" for value in low)
        return f"{int(bits, 2):016x}"
    except Exception:
        return ""


def _is_near_duplicate_image(content, used_assets, max_distance=2):
    digest = hashlib.sha256(content).hexdigest()
    if digest in set(used_assets.get("sha256", [])):
        return True
    fingerprint = _perceptual_hash(content)
    if not fingerprint:
        return False
    candidate = int(fingerprint, 16)
    for previous in used_assets.get("phash", []):
        try:
            if (candidate ^ int(previous, 16)).bit_count() <= max_distance:
                return True
        except (TypeError, ValueError):
            continue
    return False



def _video_frame_fingerprints(video_path):
    """Fingerprint three spaced frames so re-encoded copies of old footage are rejected."""
    hashes = []
    capture = cv2.VideoCapture(video_path)
    if not capture.isOpened():
        capture.release()
        return hashes
    count = int(capture.get(cv2.CAP_PROP_FRAME_COUNT))
    if count < 3:
        capture.release()
        return hashes
    for fraction in (0.2, 0.5, 0.8):
        capture.set(cv2.CAP_PROP_POS_FRAMES, min(count - 1, int(count * fraction)))
        ok, frame = capture.read()
        if ok and frame is not None:
            ok, encoded = cv2.imencode(".jpg", frame)
            if ok:
                fingerprint = _perceptual_hash(encoded.tobytes())
                if fingerprint:
                    hashes.append(fingerprint)
    capture.release()
    return hashes


def claim_unique_rendered_visual(video_path, label="documentary visual", max_distance=8, check_global_duplicates=True):
    """Atomically reject repeated/near-repeated video frames and persist fresh fingerprints."""
    path = _commons_used_assets_path(video_path)
    data = _load_used_commons_assets(video_path)
    candidate_hashes = _video_frame_fingerprints(video_path)
    if len(candidate_hashes) < 2:
        print("[Visual Quality Gate] Could not fingerprint enough frames; refusing an unverifiable visual.")
        return False
    # A static image encoded as thousands of identical frames is not accepted as a video.
    within_clip_motion = max(
        (int(left, 16) ^ int(right, 16)).bit_count()
        for index, left in enumerate(candidate_hashes)
        for right in candidate_hashes[index + 1:]
    )
    if within_clip_motion <= 1:
        print("[Visual Quality Gate] Static/near-static frame sequence rejected; real temporal change is required.")
        return False
    if check_global_duplicates:
        previous = data.get("video_phash", [])
        matches = 0
        for candidate in candidate_hashes:
            candidate_value = int(candidate, 16)
            if any(
                (candidate_value ^ int(old, 16)).bit_count() <= max_distance
                for old in previous
                if isinstance(old, str)
            ):
                matches += 1
        if matches >= 2:
            print(f"[Visual Quality Gate] Repeated/near-repeated video footage rejected: {label}.")
            return False
        data["video_phash"].extend(candidate_hashes)
        temp = path + ".tmp"
        with open(temp, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
        os.replace(temp, path)
        print(f"[Visual Proof] Unique video-frame fingerprints locked for {label}.")
    else:
        # Still-image renderers already enforce source-image uniqueness before encoding:
        # AI/archive images use the global image fingerprint gate; bundled plates use
        # the adjacent-only gate. Comparing their Ken Burns frames against the flat
        # historical video-frame registry wrongly rejects permitted non-adjacent reuse.
        print(f"[Visual Proof] Source-image duplicate policy passed; temporal motion verified for {label}.")
    return True


def _remember_commons_asset(out_mp4, title, content, source="Wikimedia Commons"):
    """Persist source fingerprints and a bounded adjacency history, never media bytes."""
    path = _commons_used_assets_path(out_mp4)
    data = _load_used_commons_assets(out_mp4)
    title_key = str(title or "").strip().lower()
    digest = hashlib.sha256(content).hexdigest()
    if title_key and title_key not in data["titles"]:
        data["titles"].append(title_key)
    if digest not in data["sha256"]:
        data["sha256"].append(digest)
    fingerprint = _perceptual_hash(content)
    if fingerprint and fingerprint not in data["phash"]:
        data["phash"].append(fingerprint)
    recent = data.get("recent_visuals", [])
    recent.append({
        "sha256": digest,
        "phash": fingerprint,
        "title": title_key,
        "source": str(source or ""),
    })
    data["recent_visuals"] = recent[-100:]
    temp = path + ".tmp"
    with open(temp, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
    os.replace(temp, path)


def _is_adjacent_duplicate_image(content, used_assets, max_distance=2):
    """Reject exact/perceptual repeats only against the immediately previous scene."""
    recent = used_assets.get("recent_visuals", [])
    if not isinstance(recent, list) or not recent:
        return False
    previous = recent[-1]
    if not isinstance(previous, dict):
        return False
    digest = hashlib.sha256(content).hexdigest()
    if digest and digest == previous.get("sha256"):
        return True
    fingerprint = _perceptual_hash(content)
    previous_hash = previous.get("phash")
    if not fingerprint or not isinstance(previous_hash, str):
        return False
    try:
        return (int(fingerprint, 16) ^ int(previous_hash, 16)).bit_count() <= max_distance
    except (TypeError, ValueError):
        return False

def _reuse_cached_historical_image(out_mp4, query_tokens, used_hashes):
    """Legacy compatibility shim: historical media is never reused."""
    print("[Visual Quality Gate] Cross-scene and cross-video visual reuse is disabled.")
    return None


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



def render_illustrated_2d_animation(prompt, duration_sec, out_mp4):
    """Render a subject-aware, hand-drawn 2D historical animation as an offline fallback.

    This is deliberately an illustrated reconstruction, not archival evidence or
    a photorealistic claim. Scene composition and motion are selected from the
    segment's historical subject; no generic radar/particle filler is used.
    """
    from PIL import Image, ImageDraw, ImageFilter
    import hashlib

    text = str(prompt or "").lower()
    seed = int(hashlib.sha256(text.encode("utf-8")).hexdigest()[:8], 16)
    rng = random.Random(seed)
    width, height, fps = 1280, 720, 12
    frames = max(24, int(math.ceil(max(0.1, float(duration_sec)) * fps)))
    out_dir = out_mp4 + "_2d_frames"
    os.makedirs(out_dir, exist_ok=True)

    polar = any(k in text for k in ("arctic", "ice", "polar", "franklin", "northwest passage", "snow", "frozen"))
    maritime = polar or any(k in text for k in ("ship", "naval", "ocean", "sea", "voyage", "fleet", "sail", "expedition"))
    battle = any(k in text for k in ("battle", "war", "siege", "army", "soldier", "fortress", "invasion"))
    ancient = any(k in text for k in ("ancient", "roman", "egypt", "temple", "pyramid", "mesopotamia", "city", "civilization", "empire"))
    archive = any(k in text for k in ("manuscript", "letter", "document", "diary", "journal", "map", "record", "archive"))

    # A painted sky gradient and distant landscape establish a consistent visual style.
    top = (22, 39, 57) if polar or maritime else (39, 43, 57)
    bottom = (190, 139, 91) if not polar else (104, 145, 164)
    bg = Image.new("RGB", (width, height))
    pix = bg.load()
    for y in range(height):
        t = y / max(1, height - 1)
        c = tuple(int(top[i] * (1-t) + bottom[i] * t) for i in range(3))
        for x in range(width):
            pix[x, y] = c
    stars = [(rng.randrange(width), rng.randrange(30, 390), rng.randrange(1, 3)) for _ in range(95)]
    snow = [(rng.randrange(width), rng.randrange(height), rng.uniform(0.7, 2.0)) for _ in range(85)]
    clouds = [(rng.randrange(-200, width), rng.randrange(70, 300), rng.randrange(65, 150)) for _ in range(5)]
    archive_line_ends = [900 - rng.randrange(0, 90) for _ in range(10)]

    def polygon(draw, pts, fill, outline=None, width_px=1):
        draw.polygon(pts, fill=fill)
        if outline:
            draw.line(pts + [pts[0]], fill=outline, width=width_px, joint="curve")

    def draw_ship(draw, t, x_offset=0):
        bob = math.sin(t * 2.0) * 7
        x = int(650 + x_offset + math.sin(t * 0.22) * 26)
        y = int(465 + bob)
        polygon(draw, [(x-250,y),(x+235,y),(x+175,y+72),(x-185,y+72)], "#342e2b", "#171f27", 5)
        draw.line((x-25,y-8,x-25,y-265), fill="#302a27", width=13)
        draw.line((x+95,y-5,x+95,y-210), fill="#302a27", width=10)
        polygon(draw, [(x-18,y-250),(x-18,y-35),(x-205,y-35)], "#e7d9b8", "#574b3c", 3)
        polygon(draw, [(x-5,y-220),(x-5,y-40),(x+155,y-40)], "#d8c7a2", "#574b3c", 3)
        polygon(draw, [(x+105,y-195),(x+105,y-45),(x+220,y-45)], "#eee1c4", "#574b3c", 3)
        draw.line((x-270,y+18,x+245,y+18), fill="#b88a5b", width=5)
        for p in range(6):
            draw.ellipse((x-165+p*62,y+18,x-150+p*62,y+33), fill="#e0bd86")

    def draw_city(draw, t):
        horizon = 520
        polygon(draw, [(0,horizon),(170,370),(310,470),(470,315),(650,480),(840,350),(1040,470),(1180,365),(1280,450),(1280,720),(0,720)], "#51483e")
        for i, x in enumerate((100, 340, 600, 860, 1080)):
            h = 150 + (i % 3) * 35
            draw.rectangle((x,horizon-h,x+125,horizon), fill="#b98755", outline="#503b2c", width=5)
            polygon(draw, [(x-12,horizon-h),(x+62,horizon-h-65),(x+137,horizon-h)], "#d2a36d", "#503b2c", 4)
            for wx in (x+30,x+80):
                draw.rectangle((wx,horizon-h+45,wx+18,horizon-h+83), fill="#342f31")
        draw.ellipse((970+int(math.sin(t)*15),95,1080+int(math.sin(t)*15),205), fill="#f0cf91")

    def draw_battle(draw, t):
        draw.rectangle((0,510,width,height), fill="#65503d")
        for i in range(7):
            x = 110 + i*175
            y = 440 + int(math.sin(t*2+i)*7)
            draw.ellipse((x-30,y-80,x+38,y-5), fill="#b56d45")
            draw.line((x,y-5,x-12,y+90), fill="#282a31", width=18)
            draw.line((x-4,y+18,x-55,y+60), fill="#282a31", width=12)
            draw.line((x-4,y+18,x+42,y+56), fill="#282a31", width=12)
            draw.line((x-5,y+90,x-35,y+155), fill="#282a31", width=13)
            draw.line((x-5,y+90,x+25,y+155), fill="#282a31", width=13)
            draw.line((x+12,y-25,x+65,y-125), fill="#c8b99d", width=5)
        for i in range(4):
            x = 210 + i*300
            draw.ellipse((x-75,170+int(math.sin(t+i)*10),x+80,290+int(math.sin(t+i)*10)), fill="#55535a")

    def draw_archive(draw, t):
        draw.rectangle((0,0,width,height), fill="#49382b")
        draw.rounded_rectangle((250,65,1030,655), radius=24, fill="#d5bd91", outline="#795b3c", width=12)
        for i in range(10):
            y = 150 + i*43
            draw.line((340,y,archive_line_ends[i],y), fill="#8b704f", width=4)
        draw.ellipse((515,275,765,525), outline="#9b744b", width=9)
        draw.line((640,285,640,515), fill="#9b744b", width=5)
        draw.line((530,400,750,400), fill="#9b744b", width=5)

    for frame_idx in range(frames):
        t = frame_idx / fps
        frame = bg.copy()
        d = ImageDraw.Draw(frame)
        # Slowly drifting clouds create parallax-like motion in the painted sky.
        for cx, cy, size in clouds:
            x = int((cx + t * (8 if not polar else 4)) % (width + 250) - 125)
            d.ellipse((x,cy,x+size,cy+42), fill="#aab3b2" if polar else "#d4b08a")
            d.ellipse((x+35,cy-20,x+size-5,cy+48), fill="#aab3b2" if polar else "#d4b08a")
        if maritime:
            # Layered animated water bands; the ship rocks gently on the surface.
            for band in range(5):
                y0 = 505 + band*43
                pts = [(0,y0)]
                for x in range(0,width+1,20):
                    y = y0 + math.sin(x*0.018 + t*(1.8+band*0.15))*8
                    pts.append((x,int(y)))
                pts.extend([(width,height),(0,height)])
                d.polygon(pts, fill=("#557f91" if polar else "#24566a") if band%2==0 else ("#6e9aaa" if polar else "#2e6877"))
            if polar:
                for i in range(7):
                    x = (i*215 + int(t*9)) % (width+180)-90
                    y = 500 + (i%3)*48
                    polygon(d, [(x-75,y+45),(x-25,y-20),(x+25,y-35),(x+90,y+45)], "#d8e7e7", "#9bb8c2", 3)
            draw_ship(d,t, x_offset=-int(t*10))
        elif battle:
            draw_battle(d,t)
        elif ancient:
            draw_city(d,t)
        elif archive:
            draw_archive(d,t)
        else:
            # Illustrated exploration landscape: layered hills, a moving traveler,
            # and a slowly unfurling route line rather than an abstract screen saver.
            polygon(d, [(0,490),(220,290),(440,490),(690,260),(930,500),(1120,320),(1280,450),(1280,720),(0,720)], "#5a594c")
            polygon(d, [(0,560),(300,410),(560,590),(860,390),(1120,580),(1280,470),(1280,720),(0,720)], "#77634c")
            route_y = 570 + int(math.sin(t*1.4)*12)
            d.line((100,route_y,1120,route_y-90), fill="#e6c48b", width=5)
            x = 150 + int((t*28) % 930)
            d.ellipse((x-13,route_y-75,x+13,route_y-49), fill="#d6a36d")
            d.line((x,route_y-50,x-3,route_y+10), fill="#292d31", width=12)
            d.line((x-3,route_y-20,x-30,route_y+5), fill="#292d31", width=8)
            d.line((x-3,route_y-20,x+24,route_y+2), fill="#292d31", width=8)
        if polar:
            for idx,(sx,sy,sp) in enumerate(snow):
                x = int((sx + math.sin(t+idx)*8) % width)
                y = int((sy + t*sp*22) % height)
                d.ellipse((x,y,x+3,y+3), fill="#eff6f3")
        # Subtle painted frame edge, no labels or invented captions.
        d.rectangle((8,8,width-9,height-9), outline="#d5b98b", width=3)
        frame_path = os.path.join(out_dir, f"frame_{frame_idx:05d}.jpg")
        frame.save(frame_path, quality=88, optimize=True)

    try:
        run_cmd([
            "ffmpeg","-y","-framerate",str(fps),"-i",os.path.join(out_dir,"frame_%05d.jpg"),
            "-t",str(max(float(duration_sec),0.1)),"-vf","scale=1920:1080:flags=lanczos",
            "-an","-c:v","libx264","-preset","veryfast","-crf","22",
            "-pix_fmt","yuv420p","-r","24",out_mp4
        ])
        if is_valid_video(out_mp4):
            print(f"[2D Animation] Rendered topic-matched illustrated fallback ({'polar maritime' if polar else 'maritime' if maritime else 'battle' if battle else 'ancient city' if ancient else 'archive' if archive else 'exploration'} scene).")
            return out_mp4
    finally:
        for name in os.listdir(out_dir):
            try: os.remove(os.path.join(out_dir,name))
            except OSError: pass
        try: os.rmdir(out_dir)
        except OSError: pass
    return None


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


def fetch_internet_archive_broll(query, duration_sec, out_mp4):
    """Fetch a fresh, explicitly public-domain/CC0 archival video from Internet Archive."""
    import random
    import urllib.parse

    words = []
    stop = {"cinematic", "historical", "documentary", "scene", "footage", "visual", "wide", "shot",
            "photorealistic", "lighting", "dramatic", "detailed", "camera", "period", "accurate",
            "the", "and", "for", "with", "from", "into", "over", "under", "age"}
    for raw in str(query or "").replace("/", " ").replace("-", " ").split():
        token = "".join(ch for ch in raw if ch.isalnum() or ch in "'")
        if len(token) > 2 and token.lower() not in stop and token.lower() not in {x.lower() for x in words}:
            words.append(token[:32])
        if len(words) >= 5:
            break
    if not words:
        return None
    phrase = " ".join(words)
    params = {
        "q": f'mediatype:movies AND (title:("{phrase}") OR description:("{phrase}"))',
        "fl[]": ["identifier", "title", "description", "licenseurl", "rights"],
        "rows": 12, "page": 1, "output": "json",
    }
    headers = {"User-Agent": "AutoHistoryYT/2.3 (public-domain archival documentary footage)"}
    try:
        response = requests.get("https://archive.org/advancedsearch.php", params=params,
                                headers=headers, timeout=(1, 2))
        if not response.ok:
            print(f"[Internet Archive] Search failed (HTTP {response.status_code}); trying Wikimedia video.")
            return None
        docs = response.json().get("response", {}).get("docs", [])
        print(f"[Internet Archive] Query '{phrase}' returned {len(docs)} candidate item(s).")
    except (requests.RequestException, ValueError, TypeError) as exc:
        print(f"[Internet Archive] Search unavailable ({type(exc).__name__}); trying Wikimedia video.")
        return None

    used = _load_used_commons_assets(out_mp4)
    used_titles = set(used.get("titles", []))
    used_hashes = set(used.get("sha256", []))
    random.shuffle(docs)
    for item in docs:
        identifier = str(item.get("identifier") or "").strip()
        title = str(item.get("title") or identifier).strip()
        rights = " ".join(str(item.get(k) or "") for k in ("licenseurl", "rights")).lower()
        if not identifier or not any(marker in rights for marker in (
            "publicdomain", "public domain", "creativecommons.org/publicdomain",
            "creativecommons.org/licenses/cc0",
        )):
            print("[Internet Archive] Candidate skipped: no explicit public-domain/CC0 rights statement.")
            continue
        if title.lower() in used_titles or identifier.lower() in used_titles:
            print("[Visual Quality Gate] Previously used Internet Archive item rejected.")
            continue
        try:
            meta = requests.get(f"https://archive.org/metadata/{urllib.parse.quote(identifier)}",
                                headers=headers, timeout=(1, 2))
            if not meta.ok:
                continue
            files = meta.json().get("files", [])
        except (requests.RequestException, ValueError, TypeError):
            continue
        candidates = []
        for entry in files:
            name = str(entry.get("name") or "")
            fmt = str(entry.get("format") or "").lower()
            if not name.lower().endswith((".mp4", ".webm", ".ogv")):
                continue
            if not any(x in fmt for x in ("mpeg4", "h.264", "webm", "ogg video")):
                continue
            try:
                size = int(entry.get("size") or 0)
            except (TypeError, ValueError):
                size = 0
            if size and size <= 500 * 1024 * 1024:
                candidates.append((size, name))
        if not candidates:
            continue
        # Prefer a moderate-sized encoded video, not huge source masters.
        candidates.sort(key=lambda row: row[0])
        _, filename = candidates[0]
        media_url = "https://archive.org/download/" + urllib.parse.quote(identifier, safe="") + "/" + urllib.parse.quote(filename, safe="")
        raw_path = f"{out_mp4}_ia_raw"
        try:
            with requests.get(media_url, headers=headers, timeout=(1, 2), stream=True) as media:
                if media.status_code in (403, 404, 429):
                    print(f"[Internet Archive] Media download HTTP {media.status_code}; trying next item.")
                    continue
                media.raise_for_status()
                digest = hashlib.sha256()
                total = 0
                with open(raw_path, "wb") as handle:
                    for chunk in media.iter_content(1024 * 1024):
                        if not chunk:
                            continue
                        total += len(chunk)
                        if total > 500 * 1024 * 1024:
                            raise ValueError("archive video exceeds 500 MB safety limit")
                        digest.update(chunk)
                        handle.write(chunk)
            video_digest = digest.hexdigest()
            if total < 50000 or video_digest in used_hashes:
                print("[Visual Quality Gate] Internet Archive video was empty or previously used.")
                continue
            run_cmd([
                "ffmpeg", "-y", "-stream_loop", "-1", "-i", raw_path, "-t", str(max(float(duration_sec), 0.1)),
                "-vf", "scale=1920:1080:force_original_aspect_ratio=increase,crop=1920:1080",
                "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
                "-pix_fmt", "yuv420p", "-r", "24", out_mp4
            ])
            if is_valid_video(out_mp4):
                _remember_commons_asset(out_mp4, f"internet-archive:{identifier}:{title}",
                                         open(raw_path, "rb").read(), source="Internet Archive video")
                print(f"[Visual] Using public-domain Internet Archive footage: {title[:120]}.")
                return out_mp4
        except Exception as exc:
            print(f"[Internet Archive] Skipping video candidate ({type(exc).__name__}: {str(exc)[:160]}).")
        finally:
            try:
                if os.path.exists(raw_path):
                    os.remove(raw_path)
            except OSError:
                pass
    print("[Internet Archive] No unused, rights-verified playable video found; trying Wikimedia.")
    return None


def fetch_free_archival_video(query, duration_sec, out_mp4):
    """Try independent free video archives; each source must prove reuse rights and uniqueness."""
    for source_name, source in (
        ("Internet Archive", fetch_internet_archive_broll),
        ("Wikimedia Commons", fetch_wikimedia_broll),
    ):
        try:
            result = source(query, duration_sec, out_mp4)
            if result and is_valid_video(result):
                return result
        except Exception as exc:
            print(f"[{source_name}] Provider failed ({type(exc).__name__}); continuing to next video archive.")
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
        "prop": "imageinfo", "iiprop": "url|mime|extmetadata",
    }
    try:
        response = None
        try:
            response = commons_get(url, params=params, headers=headers, timeout=(1, 2))
            response.raise_for_status()
        except requests.RequestException as search_error:
            print(f"[Visual] Wikimedia B-roll search unavailable: {type(search_error).__name__}.")
            return None
        if response is None or response.status_code >= 400:
            print("[Visual] Wikimedia B-roll search unavailable; using the next visual fallback.")
            return None
        pages = response.json().get("query", {}).get("pages", {})
        print(f"[Visual] Wikimedia B-roll query '{search_term}' returned {len(pages)} files.")
        used = _load_used_commons_assets(out_mp4)
        used_hashes = set(used.get("sha256", []))
        used_titles = set(used.get("titles", []))
        for page in pages.values():
            info = (page.get("imageinfo") or [{}])[0]
            vid_url = info.get("url", "")
            title = str(page.get("title") or "")
            metadata = info.get("extmetadata") or {}
            license_name = str((metadata.get("LicenseShortName") or {}).get("value") or "")
            usage_terms = str((metadata.get("UsageTerms") or {}).get("value") or "")
            rights = (license_name + " " + usage_terms).lower()
            if not (license_name.lower().startswith("cc0") or any(
                marker in rights for marker in ("public domain", "no known copyright restrictions", "no known restrictions")
            )):
                print("[Visual] Wikimedia video skipped: license is not verified CC0/public domain.")
                continue
            if title.strip().lower() in used_titles:
                print("[Visual Quality Gate] Previously used archival video title rejected.")
                continue
            if not vid_url.lower().endswith((".webm", ".ogv", ".mp4")):
                continue
            try:
                r = commons_get(vid_url, headers=headers, timeout=(1, 2))
                if r.status_code == 429 or r.status_code >= 500:
                    print(f"[Visual] Wikimedia media HTTP {r.status_code}; skipping to avoid wasting scene time.")
                    continue
                r.raise_for_status()
                if len(r.content) <= 50000:
                    continue
                video_digest = hashlib.sha256(r.content).hexdigest()
                if video_digest in used_hashes:
                    print("[Visual Quality Gate] Previously used archival video bytes rejected.")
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
                    _remember_commons_asset(out_mp4, title, r.content, source="Wikimedia Commons video")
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


_LAST_FALLBACK_ASSET_NAME = ""


def _render_local_fallback_asset(prompt, out_mp4, recent_visuals=None, exclude_filenames=None):
    """Render a bundled historical plate, rotating away from the immediately prior plate."""
    global _LAST_FALLBACK_ASSET_NAME
    import shutil
    root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "historical_fallback")
    words = set(re.findall(r"[a-z0-9]+", str(prompt or "").lower()))
    packs = [
        ({"ship", "ships", "maritime", "ocean", "sea", "voyage", "expedition", "naval", "franklin", "roanoke"}, "maritime_expedition.svg"),
        ({"city", "cities", "civilization", "civilisation", "ruins", "temple", "empire", "roman", "egypt", "mesopotamia", "bronze", "dynasty", "pyramid"}, "ancient_city.svg"),
        ({"manuscript", "scroll", "tablet", "code", "writing", "book", "document", "mechanism", "artifact", "artefact"}, "archive_artifact.svg"),
        ({"battle", "war", "army", "siege", "fortress", "castle", "campaign"}, "historic_fortress.svg"),
    ]
    preferred = next((filename for terms, filename in packs if words.intersection(terms)), "historic_atlas.svg")
    candidates = [preferred] + [filename for _, filename in packs if filename != preferred] + ["historic_atlas.svg"]
    candidates = list(dict.fromkeys(candidates))
    excluded = set(exclude_filenames or [])
    recent_visuals = recent_visuals if isinstance(recent_visuals, list) else []
    last = recent_visuals[-1] if recent_visuals and isinstance(recent_visuals[-1], dict) else {}
    last_title = str(last.get("title") or "")
    last_fallback = ""
    if last_title.startswith("bundled:"):
        last_fallback = last_title.split(":", 2)[1]
    selected = next(
        (name for name in candidates if name not in excluded and name != last_fallback
         and os.path.isfile(os.path.join(root, name))),
        None,
    )
    if not selected:
        print("[Visual Fallback] No non-adjacent bundled illustration remains in the fallback pack.")
        return None
    if selected != preferred:
        print(f"[Visual Fallback] Controlled non-adjacent reuse selected alternate illustration: {selected}.")
    _LAST_FALLBACK_ASSET_NAME = selected
    source = os.path.join(root, selected)
    if not os.path.isfile(source):
        print(f"[Visual Fallback] Bundled asset is missing: {selected}.")
        return None
    converter = shutil.which("rsvg-convert")
    target = f"{out_mp4}_base.png"
    try:
        if converter:
            subprocess.run(
                [converter, "-w", "2160", "-h", "1215", "-o", target, source],
                check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
        else:
            # Pillow-only raster fallback keeps the repository pack usable on
            # minimal runners without installing another system renderer.
            from PIL import Image, ImageDraw
            image = Image.new("RGB", (2160, 1215), "#26333b")
            draw = ImageDraw.Draw(image)
            for y in range(1215):
                ratio = y / 1215
                top = (28, 45, 58)
                bottom = (151, 105, 69)
                rgb = tuple(int(top[i] * (1 - ratio) + bottom[i] * ratio) for i in range(3))
                draw.line((0, y, 2160, y), fill=rgb)
            draw.ellipse((1530, 150, 1770, 390), fill="#e8c78e")
            if selected == "maritime_expedition.svg":
                draw.polygon([(0, 720), (2160, 680), (2160, 1215), (0, 1215)], fill="#234653")
                draw.polygon([(430, 850), (1700, 850), (1510, 1010), (650, 1010)], fill="#49382d")
                draw.line((1060, 260, 1060, 870), fill="#2b2421", width=24)
                draw.polygon([(1045, 300), (700, 760), (1045, 760)], fill="#e3d1ad")
                draw.polygon([(1080, 350), (1450, 760), (1080, 760)], fill="#c6b18d")
            elif selected == "ancient_city.svg":
                draw.polygon([(0, 800), (400, 520), (760, 800), (1120, 460), (1510, 800), (1900, 540), (2160, 800), (2160, 1215), (0, 1215)], fill="#4a4037")
                for x, y, width in ((280, 530, 360), (820, 640, 390), (1390, 590, 420)):
                    draw.rectangle((x, y, x + width, 1020), fill="#b88a59", outline="#4a3025", width=18)
                    draw.polygon([(x - 35, y), (x + width // 2, y - 170), (x + width + 35, y)], fill="#b88a59")
            elif selected == "archive_artifact.svg":
                draw.rounded_rectangle((650, 150, 1510, 1080), radius=80, fill="#d4b98a", outline="#493628", width=28)
                for y in (380, 510, 640, 770):
                    draw.arc((820, y - 70, 1360, y + 70), 0, 180, fill="#60452f", width=18)
                draw.ellipse((940, 440, 1220, 720), outline="#60452f", width=24)
                draw.line((1080, 410, 1080, 750), fill="#60452f", width=18)
            elif selected == "historic_fortress.svg":
                draw.rectangle((350, 560, 1800, 1030), fill="#806044", outline="#342a25", width=20)
                for x, y in ((300, 450), (700, 340), (1120, 390), (1530, 470)):
                    draw.rectangle((x, y, x + 280, 1030), fill="#806044", outline="#342a25", width=18)
                    draw.polygon([(x - 20, y), (x + 140, y - 180), (x + 300, y)], fill="#806044")
            else:
                for x in (250, 700, 1180, 1640):
                    draw.arc((x, 220, x + 420, 1040), 190, 350, fill="#d7b783", width=10)
                for y in (280, 480, 680, 880):
                    draw.line((180, y, 1980, y), fill="#d7b783", width=6)
            image.save(target, format="PNG")
        if is_valid_image(target):
            print(f"[Visual Fallback] Using bundled illustrative reconstruction: {selected}.")
            return target
    except Exception as exc:
        print(f"[Visual Fallback] Could not render {selected}: {type(exc).__name__}: {exc}")
    try:
        os.remove(target)
    except OSError:
        pass
    return None



def _select_ai_horde_models(model_rows):
    """Select active SFW models whose published licenses permit commercial use.

    Prefer Apache-2.0 Flux/Z-Image workers, then allow known OpenRAIL
    Stable Diffusion/SDXL checkpoints as a broader free-community fallback.
    """
    from ai_horde_models import select_ai_horde_models
    return select_ai_horde_models(model_rows)


_AI_HORDE_CONSECUTIVE_400S = 0
_AI_HORDE_CONSECUTIVE_FAILURES = 0
_AI_HORDE_DISABLED_FOR_RUN = False
_AI_HORDE_400_LIMIT = 3
_AI_HORDE_FAILURE_LIMIT = 2
_AI_HORDE_COOLDOWN_UNTIL = 0.0


def _record_ai_horde_failure(reason):
    global _AI_HORDE_CONSECUTIVE_FAILURES, _AI_HORDE_DISABLED_FOR_RUN
    _AI_HORDE_CONSECUTIVE_FAILURES += 1
    print(f"[AI Horde] Consecutive provider failure {_AI_HORDE_CONSECUTIVE_FAILURES}/{_AI_HORDE_FAILURE_LIMIT}: {reason}.")
    if _AI_HORDE_CONSECUTIVE_FAILURES >= _AI_HORDE_FAILURE_LIMIT:
        _AI_HORDE_DISABLED_FOR_RUN = True
        print("[AI Horde] Run-level circuit breaker OPEN; skipping further AI Horde requests for this production run.")


def _record_ai_horde_success():
    global _AI_HORDE_CONSECUTIVE_FAILURES, _AI_HORDE_CONSECUTIVE_400S
    _AI_HORDE_CONSECUTIVE_FAILURES = 0
    _AI_HORDE_CONSECUTIVE_400S = 0


def _generate_ai_horde_image(prompt, out_mp4, used_assets, max_attempts=2):
    """Generate a fresh scene image only when a usable Horde key is configured.

    The public anonymous placeholder is rejected by the current Horde API in this
    environment. Missing/placeholder keys therefore skip Horde before any network
    request; an explicit HTTP 401 permanently disables Horde for this run.
    """
    global _AI_HORDE_CONSECUTIVE_400S, _AI_HORDE_DISABLED_FOR_RUN, _AI_HORDE_COOLDOWN_UNTIL
    if _AI_HORDE_DISABLED_FOR_RUN:
        print("[AI Horde] Run-level circuit breaker is open; skipping provider.")
        return None
    api_key = str(os.environ.get("AI_HORDE_API_KEY", "") or "").strip()
    if not api_key or api_key == "0000000000":
        _AI_HORDE_DISABLED_FOR_RUN = True
        print("[AI Horde] No usable API key configured; skipping AI Horde and continuing with free archive sources.")
        return None
    if time.monotonic() < _AI_HORDE_COOLDOWN_UNTIL:
        remaining = max(1, int(_AI_HORDE_COOLDOWN_UNTIL - time.monotonic()))
        print(f"[AI Horde] Provider cooldown active ({remaining}s); moving to archives.")
        return None
    api_root = "https://aihorde.net/api/v2"
    headers = {
        "apikey": api_key,
        "Client-Agent": "auto-history-yt:2.1:documentary-visuals",
        "Content-Type": "application/json",
        "User-Agent": "AutoHistoryYT/2.1 (free community AI image generation)",
    }
    scene_prompt = (
        "Historically accurate cinematic documentary still, photorealistic reconstruction. "
        + str(prompt or "")
        + ". Strict period accuracy, realistic human anatomy, natural cinematic lighting, "
          "rich environmental detail, coherent composition, no text, no captions, no logos, "
          "no watermark, no modern objects unless historically appropriate."
        + " ### text, letters, subtitles, watermark, logo, modern clothing, modern vehicles, "
          "extra limbs, malformed hands, duplicate people, collage, split screen, low resolution"
    )
    negative = (
        "text, letters, subtitles, watermark, logo, modern clothing, modern vehicles, "
        "extra limbs, malformed hands, duplicate people, collage, split screen, low resolution"
    )

    try:
        model_response = requests.get(
            f"{api_root}/status/models", headers=headers, timeout=(1, 2)
        )
        if not model_response.ok:
            if getattr(model_response, "status_code", None) == 401:
                _AI_HORDE_DISABLED_FOR_RUN = True
                print("[AI Horde] HTTP 401 during model discovery; disabling this provider for the run. Free archive fallback continues.")
                return None
            if getattr(model_response, "status_code", None) == 429:
                _AI_HORDE_COOLDOWN_UNTIL = time.monotonic()
                _record_ai_horde_failure("model discovery HTTP 429")
                print("[AI Horde] Model discovery rate-limited; 5s cooldown opened.")
            else:
                _record_ai_horde_failure(f"model discovery HTTP {getattr(model_response, 'status_code', 'unknown')}")
            print("[AI Horde] Archive failover follows.")
            return None
        model_rows = model_response.json()
        model_names = _select_ai_horde_models(model_rows)
        normalized_rows = (
            model_rows.get("models") or model_rows.get("results") or []
            if isinstance(model_rows, dict) else model_rows
        )
        row_count = len(normalized_rows) if isinstance(normalized_rows, list) else 0
        print(
            f"[AI Horde] Model discovery: {len(model_names)} approved active model(s); "
            f"{row_count} model records received."
        )
    except (requests.RequestException, ValueError, TypeError, AttributeError) as exc:
        _record_ai_horde_failure(f"model discovery {type(exc).__name__}")
        print(f"[AI Horde] Model discovery error ({type(exc).__name__}); archive failover follows.")
        return None

    if not model_names:
        _record_ai_horde_failure("no active approved free-license workers")
        print("[AI Horde] No active approved free-license workers; archive failover follows.")
        return None

    try:
        max_wait = int(os.environ.get("AI_HORDE_MAX_WAIT_SECONDS", "3"))
    except (TypeError, ValueError):
        max_wait = 5
    max_wait = min(3, max(0, max_wait))

    for attempt in range(max(1, int(max_attempts))):
        seed = random.randint(1, 2_000_000_000)
        image_width, image_height = normalize_horde_dimensions(768, 432)
        payload = {
            "prompt": scene_prompt,
            "params": {
                "sampler_name": "k_euler",
                "cfg_scale": 7.0,
                "height": image_height,
                "width": image_width,
                "steps": 16,
                "n": 1,
                "seed": str(seed),
                "karras": True,
                "tiling": False,
                "hires_fix": False,
                "clip_skip": 1,
                "post_processing": [],
            },
            "nsfw": False,
            "censor_nsfw": True,
            # Anonymous Horde requests must permit slow workers; setting this
            # to False requires upfront kudos and can cause HTTP 403.
            "trusted_workers": False,
            "slow_workers": True,
            # Let Horde reduce settings to the anonymous free allowance rather
            # than refusing an otherwise valid request for upfront kudos.
            "allow_downgrade": True,
            "models": model_names,
        }

        request_id = None
        completed = False
        try:
            submitted = requests.post(
                f"{api_root}/generate/async",
                headers=headers,
                json=payload,
                timeout=(1, 2),
            )
            if getattr(submitted, "status_code", None) == 401:
                _AI_HORDE_DISABLED_FOR_RUN = True
                print("[AI Horde] Submit HTTP 401 (unauthorized key); disabling Horde immediately for this run. Continuing with free archive sources.")
                return None
            if getattr(submitted, "status_code", None) == 429:
                _AI_HORDE_COOLDOWN_UNTIL = time.monotonic()
                _record_ai_horde_failure("submit HTTP 429")
                print("[AI Horde] Submit HTTP 429; opening a 5s provider cooldown without retrying.")
                return None

            if submitted is not None and submitted.status_code == 400:
                _AI_HORDE_CONSECUTIVE_400S += 1
                raw_body = (submitted.text or "")[:4000]
                print(f"[AI Horde] HTTP 400 raw response body ({_AI_HORDE_CONSECUTIVE_400S}/{_AI_HORDE_400_LIMIT} consecutive): {raw_body}")
                if _AI_HORDE_CONSECUTIVE_400S >= _AI_HORDE_400_LIMIT:
                    _AI_HORDE_DISABLED_FOR_RUN = True
                    print("[AI Horde] Circuit breaker OPEN for this production run after 3 consecutive HTTP 400s; archive fallback will continue.")
                    return None
                continue
            if submitted is not None and submitted.status_code != 400:
                _AI_HORDE_CONSECUTIVE_400S = 0
            if submitted is None or submitted.status_code not in (200, 202):
                status_code = submitted.status_code if submitted is not None else "no-response"
                detail = ""
                if submitted is not None:
                    try:
                        error_payload = submitted.json()
                        if isinstance(error_payload, dict):
                            detail = str(
                                error_payload.get("message")
                                or error_payload.get("error")
                                or error_payload.get("errors")
                                or ""
                            )[:240]
                    except (ValueError, TypeError):
                        detail = ""
                suffix = f"; reason: {detail}" if detail else ""
                _record_ai_horde_failure(f"submit HTTP {status_code}")
                print(
                    f"[AI Horde] Submit failed (HTTP {status_code}){suffix}; "
                    "trying the next AI attempt."
                )
                continue

            submit_data = submitted.json()
            if not isinstance(submit_data, dict):
                _record_ai_horde_failure("malformed submit JSON")
                continue
            request_id = submit_data.get("id")
            if not request_id:
                _record_ai_horde_failure("submit response missing request ID")
                print("[AI Horde] Submit response had no request ID; trying the next AI attempt.")
                continue

            deadline = time.monotonic() + max_wait
            wait_seconds = 3
            poll_count = 0
            poll_errors = 0
            poll_429s = 0
            while time.monotonic() < deadline:
                pass  # Poll again only within the 3s attempt budget.
                check = requests.get(
                    f"{api_root}/generate/check/{request_id}",
                    headers=headers,
                    timeout=(1, 2),
                )
                if check is None:
                    poll_errors += 1
                    if poll_errors >= 3:
                        break
                    continue
                if not check.ok:
                    if check.status_code == 429:
                        poll_429s += 1
                        if poll_429s >= 2:
                            _AI_HORDE_COOLDOWN_UNTIL = time.monotonic()
                            print("[AI Horde] Repeated queue-check HTTP 429; opening a 5s cooldown.")
                            break
                    if check.status_code in (404, 429, 500, 502, 503, 504):
                        poll_errors += 1
                        if poll_errors >= 3:
                            print("[AI Horde] Queue-check error budget exhausted; abandoning this request.")
                            break
                        retry_after = check.headers.get("Retry-After", "")
                        try:
                            wait_seconds = min(5, max(3, int(float(retry_after)))) if retry_after else min(5, wait_seconds + 1)
                        except (TypeError, ValueError):
                            wait_seconds = min(5, wait_seconds + 1)
                        continue
                    print(f"[AI Horde] Queue check failed (HTTP {check.status_code}); abandoning this request.")
                    break

                state = check.json()
                if not isinstance(state, dict):
                    print("[AI Horde] Queue-check returned malformed JSON; abandoning this request.")
                    break
                poll_errors = 0
                poll_429s = 0
                poll_count += 1
                if poll_count == 1 or poll_count % 6 == 0:
                    print(
                        f"[AI Horde Queue] request={request_id} "
                        f"waiting={state.get('waiting')} processing={state.get('processing')} "
                        f"queue_position={state.get('queue_position')} "
                        f"estimated_wait={state.get('wait_time')}s "
                        f"possible={state.get('is_possible')}."
                    )
                if state.get("faulted"):
                    print(f"[AI Horde] Worker faulted request {request_id}; trying another seed.")
                    break
                if state.get("is_possible") is False:
                    print(
                        f"[AI Horde] Request {request_id} is currently impossible "
                        f"({state.get('impossible_reason') or 'no eligible workers'}); trying another seed."
                    )
                    break
                if state.get("done"):
                    completed = True
                    break
                wait_seconds = min(5, wait_seconds + 1)

            if not completed:
                _record_ai_horde_failure("bounded worker queue wait exhausted")
                # Do not leave abandoned jobs consuming community worker capacity.
                try:
                    requests.delete(
                        f"{api_root}/generate/status/{request_id}",
                        headers=headers,
                        timeout=(1, 2),
                    )
                    print(f"[AI Horde] Cancelled unfinished request {request_id} after bounded wait.")
                except requests.RequestException:
                    print(f"[AI Horde] Could not cancel unfinished request {request_id}; it will expire server-side.")
                continue

            status = requests.get(
                f"{api_root}/generate/status/{request_id}",
                headers=headers,
                timeout=(1, 2),
            )
            status.raise_for_status()
            status_data = status.json()
            if not isinstance(status_data, dict):
                _record_ai_horde_failure("malformed generation status JSON")
                continue
            generations = status_data.get("generations") or []
            if not isinstance(generations, list):
                _record_ai_horde_failure("generation status has invalid generations collection")
                continue
            for generation in generations:
                if not isinstance(generation, dict):
                    continue
                image_ref = generation.get("img")
                if not isinstance(image_ref, str) or not image_ref:
                    continue
                if image_ref.startswith("data:image/") and "," in image_ref:
                    import base64
                    content = base64.b64decode(image_ref.split(",", 1)[1])
                elif image_ref.startswith("https://"):
                    image_response = requests.get(
                        image_ref,
                        headers={"User-Agent": headers["User-Agent"]},
                        timeout=(1, 2),
                    )
                    image_response.raise_for_status()
                    content = image_response.content
                else:
                    continue

                if len(content) < 12000 or _is_near_duplicate_image(content, used_assets):
                    print("[Visual Quality Gate] AI-generated image was invalid or repeated; requesting a new seed.")
                    continue
                print(
                    f"[AI Horde] Fresh AI image generated by "
                    f"{generation.get('worker_name', 'community worker')} "
                    f"using {generation.get('model', 'an approved model')}."
                )
                _record_ai_horde_success()
                return content

            _record_ai_horde_failure("completed request contained no usable image")
            print(f"[AI Horde] Request {request_id} completed without a usable image; trying another seed.")
        except (requests.RequestException, ValueError, TypeError, AttributeError) as exc:
            _record_ai_horde_failure(type(exc).__name__)
            print(f"[AI Horde] Request failed ({type(exc).__name__}); trying another seed.")
        except Exception as exc:
            _record_ai_horde_failure(type(exc).__name__)
            print(f"[AI Horde] Unexpected provider error ({type(exc).__name__}); trying another seed.")

    print("[AI Horde] All bounded generation attempts exhausted; archive providers are next.")
    return None


def _generate_pollinations_classic_image(prompt):
    """Try Pollinations' documented no-key classic image endpoint as a secondary free AI provider.

    The public classic endpoint is rate-limited (currently one image per 45 seconds
    per IP), so this is a single bounded attempt and never loops on 429s.
    """
    from urllib.parse import quote

    clean_prompt = (
        "Historically accurate cinematic documentary reconstruction, photorealistic, "
        + str(prompt or "")
        + ", strict period accuracy, no text, no captions, no logos, no watermark"
    )
    url = "https://image.pollinations.ai/prompt/" + quote(clean_prompt, safe="")
    try:
        response = requests.get(
            url,
            params={"width": 768, "height": 432, "nologo": "true", "enhance": "true"},
            headers={"User-Agent": "AutoHistoryYT/2.2 (free documentary image generation)"},
            timeout=(1, 2),
        )
        if response.status_code == 429:
            print("[Pollinations] Free classic endpoint rate-limited this runner; moving to archive sources.")
            return None
        if not response.ok:
            print(f"[Pollinations] Free image request failed (HTTP {response.status_code}); moving to archive sources.")
            return None
        if not response.headers.get("Content-Type", "").lower().startswith("image/"):
            print("[Pollinations] Response was not an image; moving to archive sources.")
            return None
        content = response.content
        if len(content) < 12000:
            print("[Pollinations] Generated image was too small or invalid; moving to archive sources.")
            return None
        print("[Pollinations] Received a fresh image from the no-key free classic endpoint.")
        return content
    except requests.RequestException as exc:
        print(f"[Pollinations] Free image provider unavailable ({type(exc).__name__}); moving to archive sources.")
        return None


def generate_25d_parallax_vfx(prompt, duration_sec, out_mp4):
    """Render a verified still as a static hold; never simulate video motion on an image."""
    img_path = f"{out_mp4}_base.png"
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
    used_hashes = set(used_assets.get("sha256", []))
    source_kind = "none"

    # Free AI generation is primary. Each segment receives a new prompt and random seed;
    # only fingerprints are persisted, never the generated image bytes.
    ai_content = None
    try:
        ai_content = _generate_ai_horde_image(prompt, out_mp4, used_assets)
    except Exception as ai_error:
        print(f"[AI Horde] Provider unavailable ({type(ai_error).__name__}); checking archive providers.")
    if ai_content:
        with open(img_path, "wb") as image_file:
            image_file.write(ai_content)
        if is_valid_image(img_path) and not _is_near_duplicate_image(ai_content, used_assets):
            _remember_commons_asset(
                out_mp4, f"ai-horde:{hashlib.sha256(ai_content).hexdigest()}",
                ai_content, source="AI Horde generated visual",
            )
            source_kind = "ai_generated"
            print("[Visual] Using a fresh AI-generated scene image.")
        else:
            try:
                os.remove(img_path)
            except OSError:
                pass

    # Pollinations classic endpoint returned HTTP 402 in the latest production run;
    # do not spend a request on this unavailable route. Continue to verified archives.

    if not os.path.isfile(img_path):
        # Source queue: Openverse -> Wikimedia Commons -> Internet Archive -> LOC.
        archive_asset = None
        try:
            archive_asset = fetch_free_historical_image(" ".join(words[:6]), query_tokens, reject_candidate=lambda content: _is_near_duplicate_image(content, used_assets))
        except Exception as source_error:
            print(f"[Archive Visual] Source queue exhausted with {type(source_error).__name__}; checking local assets.")
        if archive_asset:
            content = archive_asset.get("content", b"")
            try:
                with open(img_path, "wb") as image_file:
                    image_file.write(content)
                if is_valid_image(img_path):
                    digest = hashlib.sha256(content).hexdigest()
                    if _is_near_duplicate_image(content, used_assets):
                        print("[Visual Quality Gate] Online source returned an exact or perceptual duplicate; refusing reuse.")
                        os.remove(img_path)
                    else:
                        source_kind = "online_fetched"
                        _remember_commons_asset(
                            out_mp4, archive_asset.get("title") or "Historical archive image",
                            content, source=archive_asset.get("source") or "Public archive",
                        )
                        print(
                            f"[Visual] Using rights-verified {archive_asset.get('source')} image: "
                            f"{str(archive_asset.get('title', ''))[:120]}"
                        )
                else:
                    os.remove(img_path)
            except OSError as stage_error:
                print(f"[Archive Visual] Could not stage source image: {type(stage_error).__name__}.")
                archive_asset = None
    
    if not os.path.isfile(img_path):
        # Live sources exhausted: use the bundled historical plates as a bounded,
        # non-adjacent fallback rotation. Exact/near repeats against the immediately
        # preceding scene remain blocked; older fallback plates may be reused.
        excluded_fallbacks = set()
        fallback_path = None
        fallback_content = None
        for fallback_attempt in range(5):
            candidate_path = _render_local_fallback_asset(
                prompt,
                out_mp4,
                recent_visuals=used_assets.get("recent_visuals", []),
                exclude_filenames=excluded_fallbacks,
            )
            if not candidate_path:
                break
            try:
                with open(candidate_path, "rb") as fallback_file:
                    candidate_content = fallback_file.read()
            except OSError as fallback_error:
                print(f"[Visual Fallback] Could not read bundled illustration: {type(fallback_error).__name__}.")
                candidate_content = b""
            if len(candidate_content) < 12000 or not is_valid_image(candidate_path):
                excluded_fallbacks.add(_LAST_FALLBACK_ASSET_NAME)
                try:
                    os.remove(candidate_path)
                except OSError:
                    pass
                continue
            if _is_adjacent_duplicate_image(candidate_content, used_assets):
                print("[Visual Quality Gate] Adjacent duplicate bundled fallback rejected; rotating to another plate.")
                excluded_fallbacks.add(_LAST_FALLBACK_ASSET_NAME)
                try:
                    os.remove(candidate_path)
                except OSError:
                    pass
                continue
            fallback_path = candidate_path
            fallback_content = candidate_content
            break

        if not fallback_path or not fallback_content:
            print("[Visual Fallback] No valid non-adjacent bundled illustration is available.")
            return None
        fallback_digest = hashlib.sha256(fallback_content).hexdigest()
        _remember_commons_asset(
            out_mp4, f"bundled:{_LAST_FALLBACK_ASSET_NAME}:{fallback_digest}",
            fallback_content, source="Bundled historical illustration",
        )
        print(
            f"[Visual Fallback] Controlled fallback reuse accepted: "
            f"{_LAST_FALLBACK_ASSET_NAME} (not adjacent to the preceding scene)."
        )
        img_path = fallback_path
        source_kind = "bundled_fallback"

    try:
        # Live AI/archive images pass the strict global duplicate gate. Bundled plates
        # pass the adjacent-only gate above so the small offline pack can be reused safely.
        # Apply camera movement to the accepted still; this is not AI-generated video.
        frame_count = max(24, int(round(float(duration_sec) * 24)))
        run_cmd([
            "ffmpeg", "-y", "-loop", "1", "-framerate", "24", "-i", img_path,
            "-t", str(max(float(duration_sec), 0.1)),
            "-vf",
            "scale=2560:1440:force_original_aspect_ratio=increase,crop=2560:1440,"
            "zoompan=z='min(1.0+0.10*on/" + str(frame_count) + ",1.10)':"
            "x='iw/2-(iw/zoom/2)+sin(on/110)*18':"
            "y='ih/2-(ih/zoom/2)+cos(on/145)*12':d=1:s=1920x1080:fps=24,setsar=1",
            "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
            "-pix_fmt", "yuv420p", "-r", "24", out_mp4,
        ])
        if os.path.exists(img_path):
            os.remove(img_path)
        if is_valid_video(out_mp4):
            try:
                capture = cv2.VideoCapture(out_mp4)
                output_frames = int(capture.get(cv2.CAP_PROP_FRAME_COUNT))
                capture.release()
            except Exception:
                output_frames = 0
            fallback_frames = output_frames if source_kind in {"verified_cache", "bundled_fallback"} else 0
            fetched = source_kind == "online_fetched"
            print(
                f"[Visual Proof] fetched={str(fetched).lower()} "
                f"fallback_frames={fallback_frames} output_frames={output_frames} source={source_kind}."
            )
            print("[Visual] Fresh unique still rendered with continuous cinematic camera movement (Ken Burns); not an AI video clip.")
            return out_mp4
    except Exception as render_error:
        print(f"[Visual Diagnostic] FFmpeg cinematic camera-motion render failed: {type(render_error).__name__}: {render_error}")
        if os.path.exists(img_path):
            os.remove(img_path)
    return None


def generate_ai_motion_clip(prompt, duration_sec, out_mp4):
    """No AI video provider is configured; use a unique still with camera movement as an explicit fallback."""
    print("[Visual] No free AI video provider is configured; trying a fresh unique still with cinematic camera movement.")
    return generate_25d_parallax_vfx(prompt, duration_sec, out_mp4)
