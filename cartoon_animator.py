import os
import json
import math
import wave
import shutil
import random
import subprocess
import numpy as np
from PIL import Image, ImageDraw, ImageEnhance


class CartoonAnimator:
    def __init__(self, width=1080, height=1920, fps=24, assets_dir="cartoon_assets"):
        self.width = width
        self.height = height
        self.fps = fps
        self.assets_dir = assets_dir
        os.makedirs(self.assets_dir, exist_ok=True)
        self._ensure_default_sprites()

    def _ensure_default_sprites(self):
        mouth_shapes = ["A", "B", "C", "D", "E", "F", "G", "H", "X"]
        for shape in mouth_shapes:
            path = os.path.join(self.assets_dir, f"mouth_{shape}.png")
            img = Image.new("RGBA", (300, 180), (0, 0, 0, 0))
            draw = ImageDraw.Draw(img)
            if shape in ["X", "A"]:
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

    def _audio_amplitude_fallback(self, wav_path):
        """Frame-accurate lip-sync fallback using real WAV loudness if Rhubarb binary is absent."""
        with wave.open(wav_path, "rb") as wf:
            sr = wf.getframerate()
            n_frames = wf.getnframes()
            raw = wf.readframes(n_frames)
            samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0

        duration = max(1.0, len(samples) / sr)
        step = max(1, int(sr / self.fps))
        cues = []
        for i in range(0, len(samples), step):
            chunk = samples[i:i + step]
            rms = float(np.sqrt(np.mean(chunk ** 2))) if len(chunk) else 0.0
            t = i / sr
            if rms < 0.02:
                val = "X"
            elif rms < 0.06:
                val = "B"
            elif rms < 0.12:
                val = "C"
            elif rms < 0.20:
                val = "E"
            else:
                val = "D"
            cues.append({"start": t, "value": val})
        return cues, duration

    def get_lip_sync_data(self, audio_path, work_dir):
        wav_path = os.path.join(work_dir, "rhubarb_input.wav")
        json_path = os.path.join(work_dir, "lipsync.json")

        subprocess.run([
            "ffmpeg", "-y", "-i", audio_path,
            "-ar", "16000", "-ac", "1", wav_path
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)

        rhubarb_bin = self._find_rhubarb()
        if rhubarb_bin:
            try:
                subprocess.run([
                    rhubarb_bin, "-r", "phonetic", "-f", "json", "-o", json_path, wav_path
                ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=60)
                with open(json_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                cues = data.get("mouthCues", [])
                dur = data.get("metadata", {}).get("duration", 4.0)
                if cues:
                    return cues, dur
            except Exception as e:
                print(f"Rhubarb fallback to amplitude sync: {e}")

        return self._audio_amplitude_fallback(wav_path)

    def _prepare_bg_layer(self, bg_image_path, accent_color):
        if bg_image_path and os.path.exists(bg_image_path):
            bg = Image.open(bg_image_path).convert("RGBA")
            ow, oh = int(self.width * 1.18), int(self.height * 1.18)
            bg = bg.resize((ow, oh), Image.Resampling.LANCZOS)
            bg = ImageEnhance.Color(bg).enhance(1.25)
            bg = ImageEnhance.Contrast(bg).enhance(1.15)
            return bg

        ow, oh = int(self.width * 1.18), int(self.height * 1.18)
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
        if frame_idx < 8 and emotion == "shocked":
            decay = (8 - frame_idx) * 2.5
            shake_x = int(math.sin(frame_idx * 2.3) * decay)
            shake_y = int(math.cos(frame_idx * 3.1) * decay)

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

    def _draw_character(self, base_img, mouth_shape, frame_idx, emotion="explain"):
        draw = ImageDraw.Draw(base_img)
        is_vertical = self.height > self.width
        cx = self.width // 2
        cy = int(self.height * 0.64) if is_vertical else int(self.height * 0.62)

        pop_offset = int((6 - frame_idx) * 28) if frame_idx < 6 else 0
        bob_y = int(math.sin(frame_idx * 0.28) * 12) + pop_offset
        head_tilt = int(math.cos(frame_idx * 0.16) * 7)

        trim = (255, 215, 0, 255) if emotion != "shocked" else (255, 75, 75, 255)
        draw.pieslice(
            [cx - 310, cy + 145 + bob_y, cx + 310, cy + 720],
            180, 360, fill=(24, 18, 44, 255), outline=trim, width=7
        )
        draw.polygon([(cx - 85, cy + 155 + bob_y), (cx, cy + 295 + bob_y), (cx - 130, cy + 270 + bob_y)], fill=(52, 38, 88, 255))
        draw.polygon([(cx + 85, cy + 155 + bob_y), (cx, cy + 295 + bob_y), (cx + 130, cy + 270 + bob_y)], fill=(52, 38, 88, 255))

        head_box = [cx - 175 + head_tilt, cy - 205 + bob_y, cx + 175 + head_tilt, cy + 185 + bob_y]
        draw.rounded_rectangle(head_box, radius=130, fill=(245, 198, 158, 255), outline=(25, 15, 30, 255), width=8)
        draw.chord([cx - 190 + head_tilt, cy - 235 + bob_y, cx + 190 + head_tilt, cy + 35 + bob_y], 180, 360, fill=(25, 20, 40, 255))

        is_blinking = (frame_idx % (self.fps * 3)) in [0, 1]
        eye_y = cy - 42 + bob_y
        for offset_x in [-70, 70]:
            ex = cx + offset_x + head_tilt
            if is_blinking:
                draw.arc([ex - 34, eye_y - 12, ex + 34, eye_y + 18], 0, 180, fill=(25, 15, 30, 255), width=8)
            else:
                eye_r = 34 if emotion == "shocked" else 28
                draw.ellipse([ex - 36, eye_y - eye_r, ex + 36, eye_y + eye_r], fill=(255, 255, 255, 255), outline=(25, 15, 30, 255), width=6)
                pupil_shift = 8 if emotion == "secret" else 0
                draw.ellipse([ex - 16 + pupil_shift, eye_y - 16, ex + 16 + pupil_shift, eye_y + 16], fill=(20, 15, 35, 255))
                draw.ellipse([ex - 8 + pupil_shift, eye_y - 11, ex - 1 + pupil_shift, eye_y - 4], fill=(255, 255, 255, 255))

            brow_angle = -16 if emotion == "shocked" else (12 if emotion == "secret" else -4)
            draw.line([(ex - 40, eye_y - 46 + brow_angle), (ex + 40, eye_y - 46 - brow_angle)], fill=(25, 15, 30, 255), width=11)

        hand_y = cy + 235 + int(math.sin(frame_idx * 0.42) * 35) + pop_offset
        if emotion in ["explain", "shocked"]:
            draw.ellipse([cx + 150, hand_y, cx + 250, hand_y + 100], fill=(245, 198, 158, 255), outline=(25, 15, 30, 255), width=6)

        jaw_drop = 6 if mouth_shape in ["D", "C", "E"] else 0
        mouth_path = os.path.join(self.assets_dir, f"mouth_{mouth_shape}.png")
        mouth_img = Image.open(mouth_path).convert("RGBA").resize((195, 118 + jaw_drop))
        base_img.paste(mouth_img, (cx - 97 + head_tilt, cy + 42 + bob_y), mouth_img)

    def render_scene(self, audio_path, script_text, output_mp4, work_dir, emotion="explain", bg_image_path=None):
        if os.path.exists(output_mp4) and os.path.getsize(output_mp4) > 10000:
            return output_mp4

        os.makedirs(work_dir, exist_ok=True)
        frames_dir = os.path.join(work_dir, "frames")
        os.makedirs(frames_dir, exist_ok=True)

        cues, duration = self.get_lip_sync_data(audio_path, work_dir)
        total_frames = max(1, int(math.ceil(duration * self.fps)))

        accent = (255, 65, 65) if emotion == "shocked" else ((180, 70, 255) if emotion == "secret" else (0, 210, 255))
        base_bg = self._prepare_bg_layer(bg_image_path, accent)

        rng = random.Random(42)
        particles = [
            (rng.randint(0, self.width), rng.randint(0, self.height), rng.uniform(2.5, 6.5), rng.randint(4, 10))
            for _ in range(28)
        ]

        cue_idx = 0
        for f in range(total_frames):
            t = f / self.fps
            while cue_idx + 1 < len(cues) and cues[cue_idx + 1]["start"] <= t:
                cue_idx += 1
            mouth_shape = cues[cue_idx]["value"] if cues else "X"

            frame = self._apply_vfx_background(base_bg, f, total_frames, emotion, particles)
            self._draw_character(frame, mouth_shape, f, emotion=emotion)

            frame_path = os.path.join(frames_dir, f"frame_{f:05d}.jpg")
            frame.convert("RGB").save(frame_path, "JPEG", quality=90)

        subprocess.run([
            "ffmpeg", "-y",
            "-framerate", str(self.fps),
            "-i", os.path.join(frames_dir, "frame_%05d.jpg"),
            "-i", audio_path,
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "fast",
            "-c:a", "aac", "-b:a", "192k", "-shortest",
            output_mp4
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)

        return output_mp4
