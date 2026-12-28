import os
import json
import math
import wave
import shutil
import random
import subprocess
import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFont

class CartoonAnimator:
    """
    Clean Zero-AI layered 2D documentary & vector animator.
    - Supports optional custom sprite overlays via `show_character=True`
    - Default for long/series/movie is `show_character=False` (full-frame cinematic vector scenes)
    - Smooth ease-in/out Ken Burns zoom & drift + floating atmospheric embers + subtle fade-in/out
    """

    def __init__(self, width=1920, height=1080, fps=24, assets_dir="cartoon_assets"):
        self.width = width
        self.height = height
        self.fps = fps
        self.assets_dir = assets_dir
        os.makedirs(self.assets_dir, exist_ok=True)

    def resolve_character_id(self, character_id=None, script_text="", emotion="explain"):
        return character_id or "narrator"

    def _get_audio_duration(self, audio_path):
        res = subprocess.run([
            "ffprobe", "-v", "error", "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1", audio_path
        ], capture_output=True, text=True)
        if res.returncode != 0:
            return 4.0
        try:
            return max(0.5, float(res.stdout.strip()))
        except Exception:
            return 4.0

    def _prepare_bg(self, bg_image_path):
        ow, oh = int(self.width * 1.14), int(self.height * 1.14)
        if bg_image_path and os.path.exists(bg_image_path):
            bg = Image.open(bg_image_path).convert("RGBA").resize((ow, oh), Image.Resampling.LANCZOS)
            bg = ImageEnhance.Color(bg).enhance(1.12)
            bg = ImageEnhance.Contrast(bg).enhance(1.08)
            return bg
        return Image.new("RGBA", (ow, oh), (14, 16, 30, 255))

    def _draw_english_captions(self, base_img, caption_text, highlight_word=None):
        if not caption_text:
            return
        draw = ImageDraw.Draw(base_img)
        font_size = 62 if self.height > self.width else 46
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
        hl = (highlight_word or "").upper()
        for line in lines[:3]:
            bbox = draw.textbbox((0, 0), line, font=font)
            x = (self.width - (bbox[2] - bbox[0])) // 2
            for w in line.split():
                wd = w + " "
                fill = (255, 225, 0, 255) if (hl and hl in w) else (255, 255, 255, 255)
                for dx in (-3, 0, 3):
                    for dy in (-3, 0, 3):
                        if dx or dy:
                            draw.text((x + dx, y_start + dy), wd, font=font, fill=(10, 8, 18, 255))
                draw.text((x, y_start), wd, font=font, fill=fill)
                x += draw.textbbox((0, 0), wd, font=font)[2]
            y_start += int(font_size * 1.25)

    def render_scene(self, audio_path, script_text, output_mp4, work_dir,
                     emotion="explain", bg_image_path=None, caption_text=None,
                     highlight_word=None, character_id=None, secondary_character_id=None,
                     pose="talk", show_captions=False, show_character=False):
        if os.path.exists(output_mp4) and os.path.getsize(output_mp4) > 10000:
            return output_mp4

        os.makedirs(work_dir, exist_ok=True)
        frames_dir = os.path.join(work_dir, "frames")
        os.makedirs(frames_dir, exist_ok=True)

        duration = self._get_audio_duration(audio_path)
        total_frames = max(1, int(math.ceil(duration * self.fps)))
        base_bg = self._prepare_bg(bg_image_path)

        rng = random.Random(hash(script_text) % 100000)
        particles = [
            (rng.randint(0, self.width), rng.randint(0, self.height), rng.uniform(0.8, 2.6), rng.randint(2, 5))
            for _ in range(24)
        ]

        custom_sprite_path = os.path.join(self.assets_dir, f"char_{character_id}.png") if character_id else None
        has_custom_sprite = bool(show_character and custom_sprite_path and os.path.exists(custom_sprite_path))
        sprite_img = Image.open(custom_sprite_path).convert("RGBA") if has_custom_sprite else None

        pan_dir = 1 if (hash(script_text) % 2 == 0) else -1
        for f in range(total_frames):
            prog = f / max(1, total_frames - 1)
            # Smooth ease-in/out Ken Burns zoom
            ease = 0.5 - 0.5 * math.cos(math.pi * prog)
            zoom = 1.0 + 0.08 * ease
            zw, zh = int(self.width * zoom), int(self.height * zoom)
            resized = base_bg.resize((zw, zh), Image.Resampling.BILINEAR)
            drift_x = int((ease - 0.5) * 40 * pan_dir)
            left = max(0, min(zw - self.width, (zw - self.width) // 2 + drift_x))
            top = max(0, min(zh - self.height, (zh - self.height) // 2))
            frame = resized.crop((left, top, left + self.width, top + self.height))

            # Subtle ambient floating particles
            overlay = Image.new("RGBA", (self.width, self.height), (0, 0, 0, 0))
            draw = ImageDraw.Draw(overlay)
            for px, py, spd, rad in particles:
                cy = (py - f * spd) % self.height
                cx = (px + math.sin(f * 0.04 + py) * 14) % self.width
                a = int(85 + 65 * math.sin(f * 0.09 + px))
                draw.ellipse([cx - rad, cy - rad, cx + rad, cy + rad], fill=(255, 228, 150, max(20, min(200, a))))
            frame = Image.alpha_composite(frame, overlay)

            # Optional custom PNG sprite only when show_character=True AND file exists
            if has_custom_sprite and sprite_img is not None:
                sw = int(self.width * 0.24)
                sh = int(sprite_img.height * (sw / max(1, sprite_img.width)))
                sp = sprite_img.resize((sw, max(1, sh)), Image.Resampling.LANCZOS)
                bob = int(math.sin(f * 0.16) * 8)
                frame.paste(sp, (int(self.width * 0.06), int(self.height - sh + bob)), sp)

            if show_captions and caption_text:
                self._draw_english_captions(frame, caption_text, highlight_word=highlight_word)

            # Gentle crossfade from/to black at scene edges (first/last 6 frames)
            if f < 6:
                factor = f / 6.0
                frame = ImageEnhance.Brightness(frame).enhance(factor)
            elif f > total_frames - 7:
                factor = max(0.0, (total_frames - 1 - f) / 6.0)
                frame = ImageEnhance.Brightness(frame).enhance(factor)

            frame.convert("RGB").save(os.path.join(frames_dir, f"frame_{f:05d}.jpg"), "JPEG", quality=90)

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
