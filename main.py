import os
import subprocess
from cartoon_animator import CartoonAnimator
from youtube_helper import (
    load_used_topics, mark_topic_used, generate_expressive_voice,
    add_rhythmic_sub_bass_and_ducking, concat_videos,
    generate_high_ctr_thumbnail, upload_to_youtube
)

LONG_DOCUMENTARIES = [
    {
        "id": "doc_bronze_age_collapse",
        "title": "The Night Civilization Vanished: Inside The 1177 BC Collapse",
        "acts": [
            {
                "chapter": "Cold Open: The Burning Coastlines",
                "voice": "en-US-AndrewMultilingualNeural",
                "emotion": "shocked",
                "text": "Imagine a world connected by global trade, grand palaces, and advanced writing suddenly collapsing in a single generation. In 1177 BC, thriving empires across the Mediterranean burned to ash, leaving behind desperate clay tablets begging for help that never arrived."
            },
            {
                "chapter": "Act 1: The Golden Age Before The Storm",
                "voice": "en-US-BrianMultilingualNeural",
                "emotion": "explain",
                "text": "For centuries, Egypt, the Hittites, and the Mycenaeans ruled a golden age of diplomacy and wealth. Ships carried tin, copper, and luxury goods across open waters. Nobody believed this interconnected world could ever fall—until the sea raiders appeared on the horizon."
            },
            {
                "chapter": "Act 2: The Mystery of The Sea Peoples",
                "voice": "en-US-AndrewMultilingualNeural",
                "emotion": "secret",
                "text": "Egyptian temple walls depict fierce warriors arriving by ship, destroying coastal cities one by one. Where did they come from, and why were entire armies unable to stop them? The truth was far more terrifying than a single invasion."
            },
            {
                "chapter": "Act 3: Mega-Drought & The Domino Effect",
                "voice": "en-US-BrianMultilingualNeural",
                "emotion": "shocked",
                "text": "Pollen samples from ancient lake beds reveal a 300-year mega-drought that starved millions. Earthquakes shattered palace walls, trade routes snapped, and rebellions erupted from within. When one empire fell, the entire system collapsed like dominoes."
            },
            {
                "chapter": "Act 4: The Dark Age & Legacy",
                "voice": "en-US-AndrewMultilingualNeural",
                "emotion": "explain",
                "text": "Writing vanished in Greece for four hundred years. Cities were abandoned to the wind. Yet from those ashes, new alphabets and modern civilizations eventually rose—carrying a warning for our own interconnected world today."
            }
        ]
    },
    {
        "id": "doc_library_of_alexandria",
        "title": "What Was Really Lost Inside The Library of Alexandria?",
        "acts": [
            {
                "chapter": "Cold Open: Half a Million Scrolls",
                "voice": "en-US-AndrewMultilingualNeural",
                "emotion": "shocked",
                "text": "Every ship that docked in Alexandria had its books seized and copied by royal scribes. Over half a million scrolls of ancient science, astronomy, and lost histories stood inside one building—until fire and neglect erased centuries of human genius."
            },
            {
                "chapter": "Act 1: Building The Brain of The Ancient World",
                "voice": "en-US-BrianMultilingualNeural",
                "emotion": "explain",
                "text": "Founded under the Ptolemaic dynasty, the Great Library was not just a storage room—it was an ancient research institute where scholars calculated the circumference of the Earth using shadows and geometry."
            },
            {
                "chapter": "Act 2: The Forbidden & Lost Manuscripts",
                "voice": "en-US-AndrewMultilingualNeural",
                "emotion": "secret",
                "text": "Catalogs mention hundreds of plays by Sophocles, early heliocentric theories claiming the Earth orbited the Sun, and mechanical steam blueprints that vanished before the modern era could rediscover them."
            },
            {
                "chapter": "Act 3: The Slow Death of Knowledge",
                "voice": "en-US-BrianMultilingualNeural",
                "emotion": "shocked",
                "text": "Contrary to popular myth, the library did not burn in a single night. Budget cuts, civil wars, Caesar's siege, and centuries of political purges slowly drained its shelves until nothing remained."
            },
            {
                "chapter": "Act 4: Echoes in Modern Science",
                "voice": "en-US-AndrewMultilingualNeural",
                "emotion": "explain",
                "text": "A handful of scrolls survived in distant monasteries and desert sands, reminding us how fragile human knowledge truly is when empires stop protecting truth."
            }
        ]
    }
]

def get_duration(mp4_path):
    res = subprocess.run([
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", mp4_path
    ], capture_output=True, text=True)
    return float(res.stdout.strip() or 0.0)

def format_timestamp(seconds):
    mins = int(seconds // 60)
    secs = int(seconds % 60)
    return f"{mins:02d}:{secs:02d}"

def run_long_documentary():
    used = load_used_topics()
    selected = next((d for d in LONG_DOCUMENTARIES if d["id"] not in used), None)
    if not selected:
        print("All queued Documentary topics have been used! Add new documentaries to LONG_DOCUMENTARIES.")
        return

    work_dir = os.path.join("build_long", selected["id"])
    deliverables_dir = "output_deliverables"
    os.makedirs(work_dir, exist_ok=True)
    os.makedirs(deliverables_dir, exist_ok=True)

    animator = CartoonAnimator(width=1920, height=1080, fps=24)
    chapter_clips = []
    timestamps_lines = ["Chapters:"]
    current_time = 0.0

    for idx, act in enumerate(selected["acts"]):
        mp3_path = os.path.join(work_dir, f"act_{idx}.mp3")
        mp4_path = os.path.join(work_dir, f"act_{idx}.mp4")

        generate_expressive_voice(act["text"], mp3_path, voice=act["voice"])
        animator.render_scene(mp3_path, act["text"], mp4_path, os.path.join(work_dir, f"a_{idx}"), emotion=act["emotion"])

        timestamps_lines.append(f"{format_timestamp(current_time)} - {act['chapter']}")
        current_time += get_duration(mp4_path)
        chapter_clips.append(mp4_path)

    raw_doc = os.path.join(work_dir, "raw_doc.mp4")
    final_doc = os.path.join(deliverables_dir, f"{selected['id']}_FULL.mp4")
    trailer_short = os.path.join(deliverables_dir, f"{selected['id']}_TRAILER_SHORT.mp4")
    poster_jpg = os.path.join(deliverables_dir, f"{selected['id']}_POSTER.jpg")

    concat_videos(chapter_clips, raw_doc, work_dir)
    add_rhythmic_sub_bass_and_ducking(raw_doc, final_doc)
    generate_high_ctr_thumbnail(selected["title"], poster_jpg, is_short=False)

    subprocess.run([
        "ffmpeg", "-y", "-i", chapter_clips[0],
        "-vf", "crop=ih*9/16:ih,scale=1080:1920",
        "-c:a", "copy", trailer_short
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)

    description = (
        f"{selected['title']}\n\n"
        + "\n".join(timestamps_lines)
        + "\n\n#documentary #history #animation #unsolvedmysteries"
    )

    upload_to_youtube(final_doc, poster_jpg, selected["title"], description, ["documentary", "history", "animation", "mystery"])
    mark_topic_used(selected["id"])

if __name__ == "__main__":
    run_long_documentary()
