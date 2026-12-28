import os
import subprocess
import numpy as np
from scipy.io import wavfile

os.makedirs("assets", exist_ok=True)
sr = 44100


def save_as_mp3(samples, wav_name, mp3_name):
    max_val = np.max(np.abs(samples))
    if max_val > 0:
        samples = samples / max_val * 0.85
    pcm = (samples * 32767).astype(np.int16)
    wav_path = os.path.join("assets", wav_name)
    mp3_path = os.path.join("assets", mp3_name)
    wavfile.write(wav_path, sr, pcm)
    subprocess.run(
        ["ffmpeg", "-y", "-i", wav_path, "-codec:a", "libmp3lame", "-b:a", "192k", mp3_path],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    os.remove(wav_path)


def build_all_assets():
    dur_bgm = 60.0
    t = np.linspace(0, dur_bgm, int(sr * dur_bgm), endpoint=False)
    drone1 = 0.45 * np.sin(2 * np.pi * 55.0 * t)
    drone2 = 0.30 * np.sin(2 * np.pi * 82.41 * t + 0.5 * np.sin(2 * np.pi * 0.1 * t))
    drone3 = 0.20 * np.sin(2 * np.pi * 110.0 * t)
    sub_bass = 0.35 * np.sin(2 * np.pi * 36.71 * t)
    pulse_env = 0.65 + 0.35 * np.sin(2 * np.pi * (1.0 / 3.0) * t)
    bgm_dark = (drone1 + drone2 + drone3 + sub_bass) * pulse_env

    fade_len = int(sr * 2.0)
    fade_in = np.linspace(0, 1, fade_len)
    fade_out = np.linspace(1, 0, fade_len)
    bgm_dark[:fade_len] *= fade_in
    bgm_dark[-fade_len:] *= fade_out
    save_as_mp3(bgm_dark, "bgm_dark.wav", "bgm_dark.mp3")

    pad1 = 0.40 * np.sin(2 * np.pi * 65.41 * t)
    pad2 = 0.30 * np.sin(2 * np.pi * 98.00 * t + 0.3 * np.sin(2 * np.pi * 0.15 * t))
    pad3 = 0.22 * np.sin(2 * np.pi * 130.81 * t)
    eerie_high = 0.12 * np.sin(2 * np.pi * 261.63 * t) * (0.5 + 0.5 * np.sin(2 * np.pi * (1.0 / 6.0) * t))
    bgm_mystery = (pad1 + pad2 + pad3 + eerie_high) * (0.75 + 0.25 * np.sin(2 * np.pi * (1.0 / 5.0) * t))
    bgm_mystery[:fade_len] *= fade_in
    bgm_mystery[-fade_len:] *= fade_out
    save_as_mp3(bgm_mystery, "bgm_mystery.wav", "bgm_mystery.mp3")

    dur_w = 1.4
    tw = np.linspace(0, dur_w, int(sr * dur_w), endpoint=False)
    rng = np.random.default_rng(42)
    noise = rng.normal(0, 1, len(tw))
    filtered_noise = np.convolve(noise, np.ones(45) / 45.0, mode="same")
    env_w = np.sin(np.pi * (tw / dur_w)) ** 2
    sub_sweep = 0.6 * np.sin(2 * np.pi * (95.0 - 55.0 * (tw / dur_w)) * tw) * env_w
    sfx_whoosh = (filtered_noise * 0.8 + sub_sweep) * env_w
    save_as_mp3(sfx_whoosh, "sfx_whoosh.wav", "sfx_whoosh.mp3")

    dur_m = 1.8
    tm = np.linspace(0, dur_m, int(sr * dur_m), endpoint=False)
    rustle = np.convolve(rng.normal(0, 0.3, len(tm)), np.ones(25) / 25.0, mode="same") * np.exp(-3.5 * tm)
    ping1 = 0.65 * np.sin(2 * np.pi * 523.25 * tm) * np.exp(-4.0 * tm)
    ping2_mask = np.where(tm >= 0.35, np.exp(-3.2 * (tm - 0.35)), 0.0)
    ping2 = 0.50 * np.sin(2 * np.pi * 659.25 * tm) * ping2_mask
    sfx_map = rustle + ping1 + ping2
    save_as_mp3(sfx_map, "sfx_map.wav", "sfx_map.mp3")

    print("All BGM & SFX assets generated successfully!")


if __name__ == "__main__":
    build_all_assets()
