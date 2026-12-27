import os
from cartoon_animator import CartoonAnimator
from youtube_helper import (
    load_used_topics, mark_topic_used, generate_expressive_voice,
    add_rhythmic_sub_bass_and_ducking, concat_videos,
    generate_high_ctr_thumbnail, upload_to_youtube
)

SHORTS_TOPICS = [
    {
        "id": "short_roanoke_1587",
        "title": "I Found The Truth Behind The 1587 Roanoke Disappearance #shorts",
        "scenes": [
            ("I stepped onto Roanoke Island and realized 115 people vanished without a single grave.", "shocked"),
            ("There were no signs of battle, no burned houses, just one word carved into a wooden post.", "secret"),
            ("Historians hid the real reason they left their colony behind in the dead of night.", "explain")
        ]
    },
    {
        "id": "short_dyatlov_1959",
        "title": "Why Did 9 Hikers Rip Open Their Tent From The Inside? #shorts",
        "scenes": [
            ("Imagine cutting your own tent open from the inside at minus thirty degrees.", "shocked"),
            ("In 1959, nine experienced hikers ran barefoot into the freezing Ural Mountains.", "secret"),
            ("Investigators found radiation on their clothes and classified the case for decades.", "explain")
        ]
    },
    {
        "id": "short_voynich_manuscript",
        "title": "Nobody On Earth Can Read This 600 Year Old Book #shorts",
        "scenes": [
            ("I tried decoding a 600-year-old book that broke every military cryptographer on Earth.", "shocked"),
            ("It is filled with plants that do not exist and star charts nobody recognizes.", "secret"),
            ("Either it is the greatest hoax in history or knowledge from a lost civilization.", "explain")
        ]
    },
    {
        "id": "short_taos_hum",
        "title": "Why Only 2 Percent Of People Hear This Low Frequency Sound #shorts",
        "scenes": [
            ("If you hear a low diesel engine humming at 3 AM when nothing is running, listen closely.", "secret"),
            ("For decades, residents in Taos reported a mysterious hum that microphones cannot record.", "shocked"),
            ("Scientists still cannot explain why only two percent of human brains pick it up.", "explain")
        ]
    },
    {
        "id": "short_mary_celeste",
        "title": "The Ghost Ship Found With Hot Food Still On The Table #shorts",
        "scenes": [
            ("Boarding a ship in the middle of the Atlantic with nobody steering is terrifying.", "shocked"),
            ("In 1872, the Mary Celeste was found with six months of food and intact cargo.", "secret"),
            ("Every crew member vanished into thin air, and the lifeboat was completely gone.", "explain")
        ]
    }
]

def run_shorts():
    used = load_used_topics()
    selected = next((t for t in SHORTS_TOPICS if t["id"] not in used), None)
    if not selected:
        print("All queued Shorts topics have been used! Add new topics to SHORTS_TOPICS.")
        return

    work_dir = os.path.join("build_short", selected["id"])
    deliverables_dir = "output_deliverables"
    os.makedirs(work_dir, exist_ok=True)
    os.makedirs(deliverables_dir, exist_ok=True)

    animator = CartoonAnimator(width=1080, height=1920, fps=24)
    scene_clips = []

    for idx, (text, emotion) in enumerate(selected["scenes"]):
        mp3_path = os.path.join(work_dir, f"scene_{idx}.mp3")
        mp4_path = os.path.join(work_dir, f"scene_{idx}.mp4")
        generate_expressive_voice(text, mp3_path, voice="en-US-BrianMultilingualNeural")
        animator.render_scene(mp3_path, text, mp4_path, os.path.join(work_dir, f"s_{idx}"), emotion=emotion)
        scene_clips.append(mp4_path)

    raw_short = os.path.join(work_dir, "raw_short.mp4")
    final_short = os.path.join(deliverables_dir, f"{selected['id']}.mp4")
    thumb_jpg = os.path.join(deliverables_dir, f"{selected['id']}_thumb.jpg")

    concat_videos(scene_clips, raw_short, work_dir)
    add_rhythmic_sub_bass_and_ducking(raw_short, final_short)
    generate_high_ctr_thumbnail(selected["title"], thumb_jpg, is_short=True)

    desc = f"{selected['title']}\n\nSubscribe for daily historical & unsolved mysteries!\n#history #mystery #shorts"
    upload_to_youtube(final_short, thumb_jpg, selected["title"], desc, ["history", "mystery", "shorts", "animation"])
    mark_topic_used(selected["id"])

if __name__ == "__main__":
    run_shorts()
