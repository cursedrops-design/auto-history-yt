import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
OUTPUT_DIR = BASE_DIR / "output"
SHORTS_OUT_DIR = OUTPUT_DIR / "shorts"
HISTORY_OUT_DIR = OUTPUT_DIR / "history"
ASSETS_DIR = BASE_DIR / "assets"

DB_PATH = DATA_DIR / "automation.db"

OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
ELEVENLABS_API_KEY = os.getenv("ELEVENLABS_API_KEY", "")
ELEVENLABS_VOICE_ID = os.getenv("ELEVENLABS_VOICE_ID", "")

YOUTUBE_CLIENT_SECRETS = BASE_DIR / os.getenv("YOUTUBE_CLIENT_SECRETS", "client_secrets.json")
YOUTUBE_TOKEN_FILE = BASE_DIR / os.getenv("YOUTUBE_TOKEN_FILE", "token.json")

DAILY_SHORTS_COUNT = int(os.getenv("DAILY_SHORTS_COUNT", "5"))
MIN_UNUSED_TOPICS_THRESHOLD = int(os.getenv("MIN_UNUSED_TOPICS_THRESHOLD", "50"))
SIMILARITY_THRESHOLD = float(os.getenv("SIMILARITY_THRESHOLD", "0.82"))

# Fallback global English peak hours (UTC) when analytics data is still warming up
DEFAULT_PEAK_UTC_HOURS = [1, 11, 15, 19, 22]

# Ensure directories exist
for d in [DATA_DIR, SHORTS_OUT_DIR, HISTORY_OUT_DIR, ASSETS_DIR]:
    d.mkdir(parents=True, exist_ok=True)
