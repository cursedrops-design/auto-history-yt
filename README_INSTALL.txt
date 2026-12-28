TS - Hourglass Complete Bundle (All-in-One)
============================================
1. Replace ALL files inside your repo's `auto-history-yt-main/` folder (and `auto-history-yt/` if your workflow points there) with the files in `auto-history-yt-main/`.
2. Copy `.github/workflows/*.yml` into your repo's `.github/workflows/`.
3. No burned-in captions on ANY video (`show_captions=False`).
4. Separate pipelines:
   - Shorts: `python shorts.py`
   - Fixed Long Doc: `python main.py`
   - Series (45-60 min / episode): `python series.py` (workflow: `series_episode.yml`)
   - Full Movie (2.5-3h standalone): `python movie.py` (workflow: `full_movie.yml`) -> then `python stitch_movie.py`
