import os
import json
import math
import wave
import shutil
import random
import subprocess
import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFont


CHARACTER_PRESETS = {
    "narrator": {
        "name": "Storyteller",
        "body_color": (32, 24, 62, 255),
        "trim_color": (255, 215, 0, 255),
        "skin_color": (245, 198, 158, 255),
        "hair_color": (25, 20, 40, 255),
        "head_shape": "round",
        "accessory": "turban_gold",
        "prop": "scroll",
        "voice_scale": 1.0,
    },
    "crow": {
        "name": "Mystic Crow",
        "body_color": (56, 28, 112, 255),
        "trim_color": (255, 205, 40, 255),
        "skin_color": (82, 42, 148, 255),
        "hair_color": (38, 16, 82, 255),
        "head_shape": "bird",
        "accessory": "crest",
        "prop": "amulet",
        "voice_scale": 1.05,
    },
    "ruler": {
        "name": "Ancient Ruler",
        "body_color": (128, 22, 44, 255),
        "trim_color": (255, 215, 80, 255),
        "skin_color": (235, 182, 138, 255),
        "hair_color": (30, 22, 28, 255),
        "head_shape": "royal",
        "accessory": "crown",
        "prop": "scepter",
        "voice_scale": 0.95,
    },
    "sage": {
        "name": "Elder Sage",
        "body_color": (22, 104, 96, 255),
        "trim_color": (255, 224, 130, 255),
        "skin_color": (226, 178, 140, 255),
        "hair_color": (230, 232, 240, 255),
        "head_shape": "round",
        "accessory": "halo",
        "prop": "lantern",
        "voice_scale": 0.98,
    },
    "guard": {
        "name": "Sentinel",
        "body_color": (44, 62, 96, 255),
        "trim_color": (240, 120, 55, 255),
        "skin_color": (214, 165, 128, 255),
        "hair_color": (22, 24, 32, 255),
        "head_shape": "square",
        "accessory": "helmet",
        "prop": "spear",
        "voice_scale": 0.96,
    },
}


class CartoonAnimator:
    """
    Upgraded multi-character 2D layer animator with:
    - Auto-generated character manifests & layered sprites (supports custom PNG overrides in assets_dir)
    - Acting poses, squash-and-stretch anticipation, arm/prop motion & secondary cameo character
    - Rhubarb phonetic lip-sync + syllable-smoothed amplitude fallback with bilabial (B/M/P) closure
    - English-only burned-in captions with optional yellow highlight word
    """

    def __init__(self, width=1080, height=1920, fps=24, assets_dir="cartoon_assets"):
        self.width = width
        self.height = height
        self.fps = fps
        self.assets_dir = assets_dir
        os.makedirs(self.assets_dir, exist_ok=True)
        self.manifest_path = os.path.join(self.assets_dir, "characters.json")
        self._ensure_default_sprites()
        self.characters = self._load_or_create_manifest()

    def _ensure_default_sprites(self):
        mouth_shapes = ["A", "B", "C", "D", "E", "F", "G", "H", "X"]
        for shape in mouth_shapes:
            path = os.path.join(self.assets_dir, f"mouth_{shape}.png")
            if os.path.exists(path) and os.path.getsize(path) > 500:
                continue
            img = Image.new("RGBA", (300, 180), (0, 0, 0, 0))
            draw = ImageDraw.Draw(img)
            if shape == "X":
                draw.rounded_rectangle([88, 82, 212, 98], radius=8, fill=(35, 10, 10, 255))
            elif shape == "A":
                draw.arc([85, 70, 215, 115], 10, 170, fill=(35, 10, 10, 255), width=12)
            elif shape in ["B", "G"]:
                draw.rounded_rectangle(
                    [75, 68, 225, 112], radius=18,
                    fill=(255, 255, 255, 255), outline=(35, 10, 10, 255), width=8
                )
            elif shape in ["C", "E"]:
                draw.ellipse([82, 52, 218, 132], fill=(155, 20, 35, 255), outline=(35, 10, 10, 255), width=8)
                draw.chord([98, 92, 202, 134], 0, 180, fill=(240, 95, 110, 255))
            elif shape == "D":
                draw.ellipse([72, 30, 228, 158], fill=(130, 15, 28, 255), outline=(35, 10, 10, 255), width=8)
                draw.chord([92, 102, 208, 158], 0, 180, fill=(245, 110, 120, 255))
            elif shape in ["F", "H"]:
                draw.ellipse([108, 50, 192, 130], fill=(145, 20, 35, 255), outline=(35, 10, 10, 255), width=8)
            img.save(path)

    def _load_or_create_manifest(self):
        if os.path.exists(self.manifest_path):
            try:
                with open(self.manifest_path, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                merged = dict(CHARACTER_PRESETS)
                for k, v in loaded.items():
                    base = dict(CHARACTER_PRESETS.get(k, CHARACTER_PRESETS["narrator"]))
                    base.update(v)
                    merged[k] = base
                return merged
            except Exception as e:
                print(f"[Animator] Failed reading characters.json, using presets: {e}")

        try:
            with open(self.manifest_path, "w", encoding="utf-8") as f:
                json.dump(CHARACTER_PRESETS, f, indent=2)
        except Exception:
            pass
        return dict(CHARACTER_PRESETS)

    def resolve_character_id(self, character_id=None, script_text="", emotion="explain"):
        if character_id and character_id in self.characters:
            return character_id
        txt = (script_text or "").lower()
        if any(w in txt for w in ["crow", "raven", "bird", "wing", "beak"]):
            return "crow"
        if any(w in txt for w in ["king", "emperor", "ruler", "throne", "crown", "royal"]):
            return "ruler"
        if any(w in txt for w in ["sage", "monk", "oracle", "prophet", "elder", "temple"]):
            return "sage"
        if any(w in txt for w in ["guard", "soldier", "army", "legion", "sentinel", "shield"]):
            return "guard"
        return "narrator"

    def _find_rhubarb(self):
        candidates = [
            shutil.which("rhubarb"),
            "./rhubarb/rhubarb",
            "/usr/local/bin/rhubarb",
            os.path.expanduser("~/rhubarb/rhubarb"),
        ]
        for c in candidates:
            if c and os.path.exists(c):
                return c
        return None

    def _smooth_mouth_cues(self, raw_cues):
        """Prevent frame-to-frame mouth chatter and add crisp consonant closures."""
        if not raw_cues:
            return [{"start": 0.0, "value": "X"}]
        smoothed = []
        last_val = None
        last_change_t = -1.0
        min_hold = 0.075  # ~1.8 frames at 24fps

        for cue in raw_cues:
            t = float(cue.get("start", 0.0))
            val = cue.get("value", "X")
            if last_val is None:
                smoothed.append({"start": t, "value": val})
                last_val = val
                last_change_t = t
                continue

            # Always allow immediate silence/closure
            if val == "X" and last_val != "X":
                smoothed.append({"start": t, "value": "X"})
                last_val = "X"
                last_change_t = t
            elif (t - last_change_t) >= min_hold and val != last_val:
                smoothed.append({"start": t, "value": val})
                last_val = val
                last_change_t = t
        return smoothed or [{"start": 0.0, "value": "X"}]

    def _audio_amplitude_fallback(self, wav_path):
        """Syllable-envelope lip-sync fallback with bilabial closure detection."""
        with wave.open(wav_path, "rb") as wf:
            sr = wf.getframerate()
            n_frames = wf.getnframes()
            raw = wf.readframes(n_frames)
            samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0

        duration = max(0.5, len(samples) / max(1, sr))
        win = max(1, int(sr / 18))  # ~55ms syllable window
        step = max(1, int(sr / self.fps))

        energies = []
        zcr_vals = []
        for i in range(0, len(samples), step):
            chunk = samples[i:i + win]
            if len(chunk) == 0:
                energies.append(0.0)
                zcr_vals.append(0.0)
                continue
            rms = float(np.sqrt(np.mean(chunk ** 2)))
            zcr = float(np.mean(np.abs(np.diff(np.signbit(chunk).astype(np.float32)))))
            energies.append(rms)
            zcr_vals.append(zcr)

        arr = np.array(energies, dtype=np.float32)
        if len(arr) >= 3:
            kernel = np.array([0.25, 0.5, 0.25], dtype=np.float32)
            arr = np.convolve(arr, kernel, mode="same")

        peak = float(np.percentile(arr, 95)) if len(arr) else 0.0
        scale = max(peak, 0.04)

        cues = []
        for idx, (e, z) in enumerate(zip(arr, zcr_vals)):
            t = (idx * step) / sr
            norm = float(e / scale)
            if norm < 0.14:
                val = "X"
            elif z > 0.34 and norm < 0.45:
                val = "F"  # fricatives (f, v, s, th)
            elif norm < 0.32:
                val = "B"  # closed/bilabial/soft consonant
            elif norm < 0.55:
                val = "C"
            elif norm < 0.78:
                val = "E"
            else:
                val = "D"
            cues.append({"start": t, "value": val})

        return self._smooth_mouth_cues(cues), duration

    def get_lip_sync_data(self, audio_path, work_dir):
        wav_path = os.path.join(work_dir, "rhubarb_input.wav")
        json_path = os.path.join(work_dir, "lipsync.json")

        res = subprocess.run([
            "ffmpeg", "-y", "-i", audio_path,
            "-ar", "16000", "-ac", "1", wav_path
        ], capture_output=True, text=True)
        if res.returncode != 0:
            raise RuntimeError(f"FFmpeg WAV conversion failed for {audio_path}:\n{res.stderr}")

        rhubarb_bin = self._find_rhubarb()
        if rhubarb_bin:
            try:
                r_res = subprocess.run([
                    rhubarb_bin, "-r", "phonetic", "-f", "json", "-o", json_path, wav_path
                ], capture_output=True, text=True, timeout=60)
                if r_res.returncode == 0 and os.path.exists(json_path):
                    with open(json_path, "r", encoding="utf-8") as f:
                        data = json.load(f)
                    cues = data.get("mouthCues", [])
                    dur = data.get("metadata", {}).get("duration", 4.0)
                    if cues:
                        return self._smooth_mouth_cues(cues), dur
                else:
                    print(f"[LipSync] Rhubarb exited {r_res.returncode}, falling back to syllable sync.")
            except Exception as e:
                print(f"[LipSync] Rhubarb fallback to syllable sync: {e}")

        return self._audio_amplitude_fallback(wav_path)

    def _prepare_bg_layer(self, bg_image_path, accent_color):
        ow, oh = int(self.width * 1.18), int(self.height * 1.18)
        if bg_image_path and os.path.exists(bg_image_path):
            bg = Image.open(bg_image_path).convert("RGBA")
            bg = bg.resize((ow, oh), Image.Resampling.LANCZOS)
            bg = ImageEnhance.Color(bg).enhance(1.25)
            bg = ImageEnhance.Contrast(bg).enhance(1.15)
            return bg

        bg = Image.new("RGBA", (ow, oh), (18, 12, 34, 255))
        draw = ImageDraw.Draw(bg)
        cx, cy = ow // 2, oh // 2
        for r in range(850, 80, -80):
            alpha = max(12, int(55 - r / 18))
            draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(*accent_color, alpha))
        return bg

    def _apply_vfx_background(self, base_bg, frame_idx, total_frames, emotion, particles):
        progress = frame_idx / max(1, total_frames)
        zoom = 1.0 + (0.12 * progress) if emotion != "shocked" else 1.12 - (0.08 * progress)
        zw, zh = int(self.width * zoom), int(self.height * zoom)

        shake_x, shake_y = 0, 0
        if frame_idx < 10 and emotion == "shocked":
            decay = (10 - frame_idx) * 2.8
            shake_x = int(math.sin(frame_idx * 2.5) * decay)
            shake_y = int(math.cos(frame_idx * 3.3) * decay)

        resized = base_bg.resize((zw, zh), Image.Resampling.BILINEAR)
        left = max(0, min(zw - self.width, (zw - self.width) // 2 + shake_x))
        top = max(0, min(zh - self.height, (zh - self.height) // 2 + shake_y))
        frame = resized.crop((left, top, left + self.width, top + self.height))

        overlay = Image.new("RGBA", (self.width, self.height), (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)
        cx, cy = self.width // 2, int(self.height * 0.45)
        num_rays = 16
        rot_angle = frame_idx * 0.025
        ray_len = max(self.width, self.height)
        for i in range(num_rays):
            a1 = rot_angle + (2 * math.pi * i / num_rays)
            a2 = a1 + (math.pi / (num_rays * 1.8))
            p1 = (cx, cy)
            p2 = (cx + math.cos(a1) * ray_len, cy + math.sin(a1) * ray_len)
            p3 = (cx + math.cos(a2) * ray_len, cy + math.sin(a2) * ray_len)
            draw.polygon([p1, p2, p3], fill=(255, 225, 110, 22))

        for px, py, speed, radius in particles:
            cur_y = (py - frame_idx * speed) % self.height
            cur_x = (px + math.sin(frame_idx * 0.08 + py) * 18) % self.width
            glow = int(140 + 100 * math.sin(frame_idx * 0.2 + px))
            draw.ellipse(
                [cur_x - radius, cur_y - radius, cur_x + radius, cur_y + radius],
                fill=(255, 235, 130, max(40, min(255, glow)))
            )

        if frame_idx < 3:
            flash_alpha = int(130 * (3 - frame_idx) / 3)
            draw.rectangle([0, 0, self.width, self.height], fill=(255, 255, 255, flash_alpha))

        return Image.alpha_composite(frame, overlay)

    def _draw_prop(self, draw, prop_name, x, y, scale=1.0, angle_deg=0.0):
        s = scale
        if prop_name == "scroll":
            draw.rounded_rectangle([x - 42 * s, y - 16 * s, x + 42 * s, y + 16 * s], radius=8, fill=(235, 205, 145, 255), outline=(45, 25, 10, 255), width=4)
        elif prop_name == "amulet":
            pts = [(x, y - 34 * s), (x + 28 * s, y), (x, y + 34 * s), (x - 28 * s, y)]
            draw.polygon(pts, fill=(255, 210, 40, 255), outline=(40, 15, 50, 255))
        elif prop_name == "scepter":
            draw.line([(x, y + 90 * s), (x, y - 60 * s)], fill=(255, 215, 60, 255), width=max(4, int(10 * s)))
            draw.ellipse([x - 26 * s, y - 92 * s, x + 26 * s, y - 40 * s], fill=(220, 40, 70, 255), outline=(255, 225, 90, 255), width=5)
        elif prop_name == "lantern":
            draw.rounded_rectangle([x - 24 * s, y - 32 * s, x + 24 * s, y + 38 * s], radius=12, fill=(255, 195, 75, 255), outline=(45, 25, 15, 255), width=4)
        elif prop_name == "spear":
            draw.line([(x, y + 110 * s), (x, y - 120 * s)], fill=(195, 205, 220, 255), width=max(4, int(9 * s)))
            draw.polygon([(x, y - 155 * s), (x + 22 * s, y - 105 * s), (x - 22 * s, y - 105 * s)], fill=(240, 245, 255, 255))

    def _draw_character_unit(self, base_img, character_id, mouth_shape, frame_idx,
                             emotion="explain", pose="talk", cx=None, cy=None, scale=1.0, is_speaking=True):
        cfg = self.characters.get(character_id, CHARACTER_PRESETS["narrator"])
        is_vertical = self.height > self.width
        if cx is None:
            cx = self.width // 2
        if cy is None:
            cy = int(self.height * 0.64) if is_vertical else int(self.height * 0.62)

        # Anticipation squash-and-stretch on entry + acting motion
        entry_t = min(1.0, frame_idx / 8.0)
        ease_out = 1.0 - ((1.0 - entry_t) ** 3)
        pop_offset = int((1.0 - ease_out) * 180)
        squash = 1.0 + (0.08 * math.sin(entry_t * math.pi) if frame_idx < 10 else 0.0)

        acting_freq = 0.34 if is_speaking else 0.14
        bob_y = int(math.sin(frame_idx * acting_freq) * (14 * scale)) + pop_offset
        if pose == "point" and is_speaking:
            head_tilt = int(math.sin(frame_idx * 0.22) * 10 - 5)
        elif pose == "react" or emotion == "shocked":
            head_tilt = int(math.sin(frame_idx * 0.55) * 9)
        else:
            head_tilt = int(math.cos(frame_idx * 0.18) * 6)

        body_col = tuple(cfg["body_color"])
        trim_col = (255, 75, 75, 255) if emotion == "shocked" else tuple(cfg["trim_color"])
        skin_col = tuple(cfg["skin_color"])
        hair_col = tuple(cfg["hair_color"])
        head_shape = cfg.get("head_shape", "round")
        accessory = cfg.get("accessory", "none")
        prop = cfg.get("prop", "none")

        # Optional custom full-character PNG override
        custom_sprite = os.path.join(self.assets_dir, f"char_{character_id}.png")
        draw = ImageDraw.Draw(base_img)

        if os.path.exists(custom_sprite):
            sprite = Image.open(custom_sprite).convert("RGBA")
            sw = int(520 * scale)
            sh = int(sprite.height * (sw / max(1, sprite.width)) * squash)
            sprite = sprite.resize((sw, max(1, sh)), Image.Resampling.LANCZOS)
            sprite = sprite.rotate(head_tilt * 0.6, resample=Image.Resampling.BICUBIC, expand=True)
            base_img.paste(sprite, (int(cx - sprite.width // 2), int(cy - sprite.height // 2 + bob_y)), sprite)
        else:
            # Torso / shoulders
            rx_body = 310 * scale
            ry_body = 290 * scale * squash
            draw.pieslice(
                [cx - rx_body, cy + 145 * scale + bob_y, cx + rx_body, cy + 145 * scale + ry_body * 2 + bob_y],
                180, 360, fill=body_col, outline=trim_col, width=max(3, int(7 * scale))
            )

            # Arms & acting gestures
            arm_swing = math.sin(frame_idx * (0.45 if is_speaking else 0.16)) * 38 * scale
            left_hand_x = cx - 210 * scale
            left_hand_y = cy + 235 * scale - arm_swing + bob_y
            right_hand_x = cx + 195 * scale
            right_hand_y = cy + 225 * scale + arm_swing + bob_y

            draw.line([(cx - 140 * scale, cy + 210 * scale + bob_y), (left_hand_x, left_hand_y)], fill=body_col, width=max(8, int(46 * scale)))
            draw.ellipse([left_hand_x - 36 * scale, left_hand_y - 36 * scale, left_hand_x + 36 * scale, left_hand_y + 36 * scale], fill=skin_col, outline=(25, 15, 30, 255), width=max(2, int(5 * scale)))

            if is_speaking or emotion in ["explain", "shocked"]:
                draw.line([(cx + 140 * scale, cy + 210 * scale + bob_y), (right_hand_x, right_hand_y)], fill=body_col, width=max(8, int(46 * scale)))
                draw.ellipse([right_hand_x - 42 * scale, right_hand_y - 42 * scale, right_hand_x + 42 * scale, right_hand_y + 42 * scale], fill=skin_col, outline=(25, 15, 30, 255), width=max(2, int(5 * scale)))
                self._draw_prop(draw, prop, right_hand_x + 25 * scale, right_hand_y - 20 * scale, scale=scale * 0.85)

            # Head
            hx = cx + head_tilt
            hy = cy + bob_y
            rx_h, ry_h = 175 * scale, 195 * scale * squash
            if head_shape == "bird":
                draw.ellipse([hx - rx_h, hy - ry_h, hx + rx_h, hy + ry_h], fill=skin_col, outline=(22, 12, 30, 255), width=max(3, int(8 * scale)))
                # Beak
                draw.polygon([(hx + rx_h * 0.65, hy - 15 * scale), (hx + rx_h * 1.55, hy + 25 * scale), (hx + rx_h * 0.55, hy + 68 * scale)], fill=(255, 195, 35, 255), outline=(25, 15, 30, 255))
            elif head_shape == "square":
                draw.rounded_rectangle([hx - rx_h, hy - ry_h, hx + rx_h, hy + ry_h], radius=int(55 * scale), fill=skin_col, outline=(25, 15, 30, 255), width=max(3, int(8 * scale)))
            else:
                draw.rounded_rectangle([hx - rx_h, hy - ry_h, hx + rx_h, hy + ry_h], radius=int(130 * scale), fill=skin_col, outline=(25, 15, 30, 255), width=max(3, int(8 * scale)))

            # Hair / Headgear
            if accessory == "crown":
                draw.polygon([
                    (hx - 140 * scale, hy - 150 * scale),
                    (hx - 150 * scale, hy - 270 * scale),
                    (hx - 65 * scale, hy - 210 * scale),
                    (hx, hy - 295 * scale),
                    (hx + 65 * scale, hy - 210 * scale),
                    (hx + 150 * scale, hy - 270 * scale),
                    (hx + 140 * scale, hy - 150 * scale),
                ], fill=(255, 215, 45, 255), outline=(35, 20, 10, 255))
            elif accessory == "crest":
                draw.polygon([(hx - 30 * scale, hy - 175 * scale), (hx - 140 * scale, hy - 285 * scale), (hx + 45 * scale, hy - 205 * scale)], fill=trim_col, outline=(25, 15, 30, 255))
            elif accessory == "helmet":
                draw.chord([hx - 195 * scale, hy - 255 * scale, hx + 195 * scale, hy - 10 * scale], 180, 360, fill=(130, 145, 175, 255), outline=(25, 30, 40, 255), width=6)
            elif accessory == "halo":
                draw.ellipse([hx - 210 * scale, hy - 310 * scale, hx + 210 * scale, hy - 175 * scale], outline=(255, 220, 90, 255), width=max(4, int(12 * scale)))
                draw.chord([hx - 185 * scale, hy - 220 * scale, hx + 185 * scale, hy + 20 * scale], 180, 360, fill=hair_col)
            else:
                draw.chord([hx - 190 * scale, hy - 235 * scale, hx + 190 * scale, hy + 35 * scale], 180, 360, fill=hair_col)

            # Eyes + Brows
            is_blinking = (frame_idx % (self.fps * 3)) in [0, 1]
            eye_y = hy - 42 * scale
            for offset_x in [-70 * scale, 70 * scale]:
                ex = hx + offset_x
                if is_blinking:
                    draw.arc([ex - 34 * scale, eye_y - 12 * scale, ex + 34 * scale, eye_y + 18 * scale], 0, 180, fill=(25, 15, 30, 255), width=max(3, int(8 * scale)))
                else:
                    eye_r = (34 if emotion == "shocked" else 28) * scale
                    draw.ellipse([ex - 36 * scale, eye_y - eye_r, ex + 36 * scale, eye_y + eye_r], fill=(255, 255, 255, 255), outline=(25, 15, 30, 255), width=max(2, int(6 * scale)))
                    pupil_shift = (8 if emotion == "secret" else 0) * scale
                    draw.ellipse([ex - 16 * scale + pupil_shift, eye_y - 16 * scale, ex + 16 * scale + pupil_shift, eye_y + 16 * scale], fill=(20, 15, 35, 255))
                    draw.ellipse([ex - 8 * scale + pupil_shift, eye_y - 11 * scale, ex - 1 * scale + pupil_shift, eye_y - 4 * scale], fill=(255, 255, 255, 255))

                brow_angle = -16 if emotion == "shocked" else (12 if emotion == "secret" else -4)
                draw.line([(ex - 40 * scale, eye_y - 46 * scale + brow_angle), (ex + 40 * scale, eye_y - 46 * scale - brow_angle)], fill=(25, 15, 30, 255), width=max(3, int(11 * scale)))

        # Lip-sync mouth overlay
        active_shape = mouth_shape if is_speaking else "X"
        jaw_drop = 6 if active_shape in ["D", "C", "E"] else 0
        mouth_path = os.path.join(self.assets_dir, f"mouth_{active_shape}.png")
        mouth_img = Image.open(mouth_path).convert("RGBA").resize(
            (max(1, int(195 * scale)), max(1, int((118 + jaw_drop) * scale)))
        )
        mx = int(cx + head_tilt - mouth_img.width // 2 + (24 * scale if head_shape == "bird" else 0))
        my = int(cy + bob_y + 42 * scale)
        base_img.paste(mouth_img, (mx, my), mouth_img)

    def _draw_english_captions(self, base_img, caption_text, highlight_word=None):
        """Draw crisp English-only bold captions with optional yellow highlight word."""
        if not caption_text:
            return
        draw = ImageDraw.Draw(base_img)
        font_size = 64 if self.height > self.width else 48
        try:
            font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", font_size)
        except Exception:
            font = ImageFont.load_default()

        words = caption_text.upper().split()
        max_chars = 18 if self.height > self.width else 38
        lines, cur = [], []
        for w in words:
            cur.append(w)
            if len(" ".join(cur)) > max_chars:
                lines.append(" ".join(cur))
                cur = []
        if cur:
            lines.append(" ".join(cur))

        y_start = int(self.height * 0.14) if self.height > self.width else int(self.height * 0.80)
        hl = highlight_word.upper() if highlight_word else ""

        for line in lines[:3]:
            bbox = draw.textbbox((0, 0), line, font=font)
            tw = bbox[2] - bbox[0]
            x = (self.width - tw) // 2
            for w in line.split():
                w_disp = w + " "
                fill_color = (255, 225, 0, 255) if (hl and hl in w) else (255, 255, 255, 255)
                for dx in (-4, 0, 4):
                    for dy in (-4, 0, 4):
                        if dx != 0 or dy != 0:
                            draw.text((x + dx, y_start + dy), w_disp, font=font, fill=(10, 5, 20, 255))
                draw.text((x, y_start), w_disp, font=font, fill=fill_color)
                wb = draw.textbbox((0, 0), w_disp, font=font)
                x += (wb[2] - wb[0])
            y_start += int(font_size * 1.25)

    def render_scene(self, audio_path, script_text, output_mp4, work_dir,
                     emotion="explain", bg_image_path=None, caption_text=None,
                     highlight_word=None, character_id=None, secondary_character_id=None, pose="talk", show_captions=False):
        if os.path.exists(output_mp4) and os.path.getsize(output_mp4) > 10000:
            return output_mp4

        os.makedirs(work_dir, exist_ok=True)
        frames_dir = os.path.join(work_dir, "frames")
        os.makedirs(frames_dir, exist_ok=True)

        cues, duration = self.get_lip_sync_data(audio_path, work_dir)
        total_frames = max(1, int(math.ceil(duration * self.fps)))

        char_id = self.resolve_character_id(character_id, script_text=script_text, emotion=emotion)
        accent = (255, 65, 65) if emotion == "shocked" else ((180, 70, 255) if emotion == "secret" else (0, 210, 255))
        base_bg = self._prepare_bg_layer(bg_image_path, accent)

        rng = random.Random(42)
        particles = [
            (rng.randint(0, self.width), rng.randint(0, self.height), rng.uniform(2.5, 6.5), rng.randint(4, 10))
            for _ in range(28)
        ]

        display_caption = (caption_text or "") if show_captions else ""
        is_vertical = self.height > self.width
        cue_idx = 0

        for f in range(total_frames):
            t = f / self.fps
            while cue_idx + 1 < len(cues) and cues[cue_idx + 1]["start"] <= t:
                cue_idx += 1
            mouth_shape = cues[cue_idx]["value"] if cues else "X"

            frame = self._apply_vfx_background(base_bg, f, total_frames, emotion, particles)

            if secondary_character_id and secondary_character_id in self.characters:
                # Two-character acting layout
                main_cx = int(self.width * 0.36)
                sec_cx = int(self.width * 0.74)
                base_cy = int(self.height * 0.66) if is_vertical else int(self.height * 0.64)
                self._draw_character_unit(
                    frame, secondary_character_id, "X", f,
                    emotion="explain", pose="idle", cx=sec_cx, cy=base_cy + 25, scale=0.72, is_speaking=False
                )
                self._draw_character_unit(
                    frame, char_id, mouth_shape, f,
                    emotion=emotion, pose=pose, cx=main_cx, cy=base_cy, scale=0.92, is_speaking=True
                )
            else:
                self._draw_character_unit(
                    frame, char_id, mouth_shape, f,
                    emotion=emotion, pose=pose, scale=1.0, is_speaking=True
                )

            if display_caption:
                self._draw_english_captions(frame, display_caption, highlight_word=highlight_word)

            frame_path = os.path.join(frames_dir, f"frame_{f:05d}.jpg")
            frame.convert("RGB").save(frame_path, "JPEG", quality=90)

        res = subprocess.run([
            "ffmpeg", "-y",
            "-framerate", str(self.fps),
            "-i", os.path.join(frames_dir, "frame_%05d.jpg"),
            "-i", audio_path,
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "fast",
            "-c:a", "aac", "-b:a", "192k", "-shortest",
            output_mp4
        ], capture_output=True, text=True)
        if res.returncode != 0:
            raise RuntimeError(f"FFmpeg scene render failed for {output_mp4}:\n{res.stderr}")

        return output_mp4
