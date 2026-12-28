# English YouTube Automation Pipeline (Zero Captions, No AI Tags)

## Features
- **5 Unique Shorts/Day** scheduled dynamically to global English viewer peak UTC windows.
- **Zero On-Screen Captions** (clean visuals only).
- **No AI Tags/Branding** (auto-sanitized before upload).
- **Anti-Repeat Topic Engine** (SQLite ledger + semantic cosine similarity check).
- **Self-Improving Feedback Loop** (YouTube Analytics API -> hook/pacing overrides).
- **2-3 Hour History Documentary Support** (lossless chapter concatenation via FFmpeg).

## Quick Setup
1. Install Python 3.10+ and **FFmpeg** (must be available in PATH).
2. `pip install -r requirements.txt`
3. Copy `.env.example` to `.env` and add your API keys (`OPENAI_API_KEY`, optional `ELEVENLABS_API_KEY`).
4. Download OAuth `client_secrets.json` from Google Cloud Console (enable **YouTube Data API v3** and **YouTube Analytics API**) and place it in the project root.
5. Add a default background image at `assets/backgrounds/default_bg.jpg` (and your crow sprites/backgrounds).
6. Run:
   ```bash
   python -m src.main init
   python -m src.main seed
   python -m src.main shorts --dry-run
   python -m src.main shorts
   ```
7. For daily automation, schedule `python -m src.main review` (1x/day) and `python -m src.main shorts` (1x/day) via cron / Windows Task Scheduler / n8n.
