# Auto History YT (Ready to Upload)

1. Extract this zip and push all files (including `.github/workflows/`) to your GitHub repo.
2. Go to **Repo Settings -> Secrets and variables -> Actions** and add:
   - `HF_TOKEN` (optional — Hugging Face free API token; falls back to cinematic procedural frames if missing).
3. Run workflows manually from the **Actions** tab (`workflow_dispatch`) or let the schedules run:
   - `shorts.yml`: 5 times daily (`out_short.mp4`).
   - `long.yml`: every 3 days (`out_documentary.mp4`, `out_thumbnail.jpg`, `out_trailer_short.mp4`, `chapters.txt`).
