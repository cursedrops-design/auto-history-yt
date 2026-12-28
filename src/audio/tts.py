from pathlib import Path
import requests
from openai import OpenAI
from src.config import OPENAI_API_KEY, ELEVENLABS_API_KEY, ELEVENLABS_VOICE_ID
from src.utils.file_manager import ensure_parent

def synthesize_speech(text: str, out_path: Path, voice: str = "onyx") -> Path:
    ensure_parent(out_path)
    if ELEVENLABS_API_KEY and ELEVENLABS_VOICE_ID:
        url = f"https://api.elevenlabs.io/v1/text-to-speech/{ELEVENLABS_VOICE_ID}"
        headers = {"xi-api-key": ELEVENLABS_API_KEY, "Content-Type": "application/json"}
        payload = {
            "text": text,
            "model_id": "eleven_multilingual_v2",
            "voice_settings": {"stability": 0.45, "similarity_boost": 0.8},
        }
        r = requests.post(url, headers=headers, json=payload, timeout=120)
        r.raise_for_status()
        out_path.write_bytes(r.content)
        return out_path

    client = OpenAI(api_key=OPENAI_API_KEY)
    with client.audio.speech.with_streaming_response.create(
        model="tts-1-hd", voice=voice, input=text
    ) as resp:
        resp.stream_to_file(str(out_path))
    return out_path
