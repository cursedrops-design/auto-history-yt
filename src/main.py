import argparse
from pathlib import Path
from src.config import DAILY_SHORTS_COUNT, SHORTS_OUT_DIR, ASSETS_DIR
from src.utils.db import init_db
from src.topics.dedup_engine import pop_next_topic, mark_topic_used, add_topic_if_unique
from src.analytics.scheduler import get_global_peak_utc_slots
from src.analytics.feedback_loop import run_performance_review
from src.script.generator import generate_short_script
from src.audio.tts import synthesize_speech
from src.video.creator import render_clean_short
from src.youtube.uploader import upload_video

def seed_sample_topics() -> None:
    samples = [
        ("Ancient India", "Crows in Pind Daan", "myth_vs_reality", "Why Crows Eat Your Ancestors' Food"),
        ("Ancient Rome", "Concrete Seawalls", "engineering_twist", "Why Roman Concrete Lasts 2,000 Years"),
        ("Ancient Egypt", "Worker Strikes", "forgotten_law", "History's First Labor Strike Was Over Beer and Onion"),
        ("Medieval Europe", "Animal Trials", "weird_custom", "When Towns Actually Put Pigs on Trial in Court"),
        ("Ancient Greece", "Spartan Dinner", "ironic_twist", "The Disgusting Soup Spartans Ate Every Single Day"),
    ]
    for era, subj, angle, title in samples:
        add_topic_if_unique(era, subj, angle, title, content_type="short")

def run_daily_shorts(dry_run: bool = False) -> None:
    init_db()
    slots = get_global_peak_utc_slots(DAILY_SHORTS_COUNT)
    bg_path = ASSETS_DIR / "backgrounds" / "default_bg.jpg"

    for i, publish_at in enumerate(slots, start=1):
        topic = pop_next_topic("short")
        if not topic:
            print("No unused unique topics left in DB. Seed or backfill first.")
            break

        script = generate_short_script(topic["title"], topic["era"], topic["angle_type"])
        narration = " ".join(b["narration"] for b in script.get("beats", []))
        audio_out = SHORTS_OUT_DIR / f"short_{topic['id']}.mp3"
        video_out = SHORTS_OUT_DIR / f"short_{topic['id']}.mp4"

        if dry_run:
            print(f"[DRY RUN] Slot {i} ({publish_at}) -> {script.get('title')}")
            continue

        synthesize_speech(narration, audio_out)
        render_clean_short(bg_path, audio_out, video_out)
        video_id = upload_video(
            video_path=video_out,
            title=script["title"],
            description=script["description"],
            tags=script.get("tags", []),
            publish_at_iso=publish_at,
        )
        mark_topic_used(topic["id"], video_id)
        print(f"Uploaded Short {i}: https://youtube.com/shorts/{video_id} (Scheduled: {publish_at})")

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="YouTube Automation Pipeline")
    parser.add_argument("command", choices=["init", "seed", "shorts", "review"])
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    if args.command == "init":
        init_db()
        print("Database initialized.")
    elif args.command == "seed":
        init_db()
        seed_sample_topics()
        print("Sample unique topics seeded.")
    elif args.command == "shorts":
        run_daily_shorts(dry_run=args.dry_run)
    elif args.command == "review":
        init_db()
        print(run_performance_review())
