import os
import json
import math
import subprocess
from PIL import Image, ImageDraw, ImageFont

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
            if not os.path.exists(path):
                img = Image.new("RGBA", (300, 180), (0, 0, 0, 0))
                draw = ImageDraw.Draw(img)
                if shape in ["X", "A"]:
                    draw.line([(70, 90), (230, 90)], fill=(35, 10, 10, 255), width=14)
                elif shape in ["B", "G"]:
                    draw.rounded_rectangle([75, 68, 225, 112], radius=16, fill=(255, 255, 255, 255), outline=(35, 10, 10, 255), width=8)
                elif shape in ["C", "E"]:
                    draw.ellipse([80, 52, 220, 132], fill=(145, 20, 30, 255), outline=(35, 10, 10, 255), width=8)
                    draw.chord([95, 95, 205, 135], 0, 180, fill=(235, 90, 100, 255))
                elif shape == "D":
                    draw.ellipse([70, 32, 230, 158], fill=(120, 15, 25, 255), outline=(35, 10, 10, 255), width=8)
                    draw.chord([90, 105, 210, 158], 0, 180, fill=(240, 105, 115, 255))
                elif shape in ["F", "H"]:
                    draw.ellipse([108, 48, 192, 132], fill=(135, 20, 30, 255), outline=(35, 10, 10, 255), width=8)
                img.save(path)

    def get_lip_sync_data(self, audio_path, work_dir):
        wav_path = os.path.join(work_dir, "rhubarb_input.wav")
        json_path = os.path.join(work_dir, "lipsync.json")

        subprocess.run([
            "ffmpeg", "-y", "-i", audio_path,
            "-ar", "16000", "-ac", "1", wav_path
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)

        subprocess.run([
            "rhubarb", "-f", "json", "-o", json_path, wav_path
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)

        with open(json_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data.get("mouthCues", []), data.get("metadata", {}).get("duration", 4.0)

    def _draw_background(self, frame_idx, accent_color=(0, 210, 255)):
        img = Image.new("RGBA", (self.width, self.height), (10, 13, 22, 255))
        draw = ImageDraw.Draw(img)
        cx, cy = self.width // 2, int(self.height * 0.48)
        pulse = int(math.sin(frame_idx * 0.08) * 35)
        for r in range(520 + pulse, 100, -70):
            alpha = max(8, int(45 - (r / 15)))
            draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(accent_color[0], accent_color[1], accent_color[2], alpha))
        return img

    def _draw_character(self, base_img, mouth_shape, frame_idx, emotion="explain"):
        draw = ImageDraw.Draw(base_img)
        cx = self.width // 2
        cy = int(self.height * 0.55) if self.height > self.width else int(self.height * 0.58)

        bob_y = int(math.sin(frame_idx * 0.25) * 10)
        head_tilt = int(math.cos(frame_idx * 0.14) * 6)

        draw.pieslice([cx - 340, cy + 160 + bob_y, cx + 340, cy + 760], 180, 360, fill=(20, 24, 34, 255), outline=(0, 220, 255, 255), width=6)
        draw.polygon([(cx - 90, cy + 170 + bob_y), (cx, cy + 315 + bob_y), (cx - 140, cy + 290 + bob_y)], fill=(38, 44, 60, 255))
        draw.polygon([(cx + 90, cy + 170 + bob_y), (cx, cy + 315 + bob_y), (cx + 140, cy + 290 + bob_y)], fill=(38, 44, 60, 255))

        head_box = [cx - 190 + head_tilt, cy - 220 + bob_y, cx + 190 + head_tilt, cy + 200 + bob_y]
        draw.rounded_rectangle(head_box, radius=140, fill=(242, 194, 155, 255), outline=(28, 22, 22, 255), width=8)
        draw.chord([cx - 205 + head_tilt, cy - 250 + bob_y, cx + 205 + head_tilt, cy + 40 + bob_y], 180, 360, fill=(22, 24, 32, 255))

        is_blinking = (frame_idx % (self.fps * 3)) in [0, 1, 2]
        eye_y = cy - 45 + bob_y
        for offset_x in [-75, 75]:
            ex = cx + offset_x + head_tilt
            if is_blinking:
                draw.line([(ex - 35, eye_y), (ex + 35, eye_y)], fill=(25, 25, 25, 255), width=8)
            else:
                draw.ellipse([ex - 36, eye_y - 26, ex + 36, eye_y + 26], fill=(255, 255, 255, 255), outline=(25, 25, 25, 255), width=5)
                pupil_shift = 7 if emotion == "secret" else 0
                draw.ellipse([ex - 14 + pupil_shift, eye_y - 14, ex + 14 + pupil_shift, eye_y + 14], fill=(15, 20, 30, 255))

            brow_angle = -15 if emotion == "shocked" else (12 if emotion == "secret" else 0)
            draw.line([(ex - 42, eye_y - 45 + brow_angle), (ex + 42, eye_y - 45 - brow_angle)], fill=(22, 24, 32, 255), width=11)

        hand_y = cy + 265 + int(math.sin(frame_idx * 0.38) * 38)
        if emotion in ["explain", "shocked"]:
            draw.ellipse([cx + 155, hand_y, cx + 265, hand_y + 110], fill=(242, 194, 155, 255), outline=(28, 22, 22, 255), width=6)

        mouth_path = os.path.join(self.assets_dir, f"mouth_{mouth_shape}.png")
        mouth_img = Image.open(mouth_path).convert("RGBA").resize((210, 125))
        base_img.paste(mouth_img, (cx - 105 + head_tilt, cy + 45 + bob_y), mouth_img)

    def _draw_caption(self, img, text_words, progress):
        if not text_words:
            return
        draw = ImageDraw.Draw(img)
        idx = min(int(progress * len(text_words)), len(text_words) - 1)
        chunk = " ".join(text_words[max(0, idx - 1): idx + 2]).upper()

        font_size = 72 if self.height > self.width else 56
        try:
            font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", font_size)
        except Exception:
            font = ImageFont.load_default()

        bbox = draw.textbbox((0, 0), chunk, font=font)
        tw = bbox[2] - bbox[0]
        tx = (self.width - tw) // 2
        ty = int(self.height * 0.80) if self.height > self.width else int(self.height * 0.84)

        for dx in [-5, 0, 5]:
            for dy in [-5, 0, 5]:
                draw.text((tx + dx, ty + dy), chunk, font=font, fill=(0, 0, 0, 255))
        draw.text((tx, ty), chunk, font=font, fill=(255, 225, 35, 255))

    def render_scene(self, audio_path, script_text, output_mp4, work_dir, emotion="explain"):
        if os.path.exists(output_mp4) and os.path.getsize(output_mp4) > 10000:
            return output_mp4

        os.makedirs(work_dir, exist_ok=True)
        frames_dir = os.path.join(work_dir, "frames")
        os.makedirs(frames_dir, exist_ok=True)

        cues, duration = self.get_lip_sync_data(audio_path, work_dir)
        total_frames = max(1, int(math.ceil(duration * self.fps)))
        words = script_text.split()

        accent = (255, 60, 60) if emotion == "shocked" else (0, 210, 255)
        cue_idx = 0

        for f in range(total_frames):
            t = f / self.fps
            while cue_idx + 1 < len(cues) and cues[cue_idx + 1]["start"] <= t:
                cue_idx += 1
            mouth_shape = cues[cue_idx]["value"] if cues else "X"

            frame = self._draw_background(f, accent_color=accent)
            self._draw_character(frame, mouth_shape, f, emotion=emotion)
            self._draw_caption(frame, words, f / total_frames)

            frame_path = os.path.join(frames_dir, f"frame_{f:05d}.jpg")
            frame.convert("RGB").save(frame_path, "JPEG", quality=88)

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
