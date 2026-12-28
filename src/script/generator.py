import json
from openai import OpenAI
from src.config import OPENAI_API_KEY
from src.analytics.feedback_loop import get_active_overrides

def generate_short_script(topic_title: str, era: str, angle_type: str) -> dict:
    client = OpenAI(api_key=OPENAI_API_KEY)
    overrides = get_active_overrides()
    prompt = f"""Write a punchy 35-50 second English YouTube Short script.
Topic: {topic_title}
Era: {era}
Angle: {angle_type}
Style: Witty, fast-paced comic folklore narration told by a sarcastic crow mascot.
Rules: NO on-screen caption instructions. NO mention of AI. Clean natural English.
Performance feedback to apply: {overrides}

Return strict JSON with keys:
- title (catchy, <=75 chars, no hashtags, no AI words)
- description (2 short engaging lines + #shorts)
- tags (list of 5-8 clean topic tags)
- beats (list of objects: {{"narration": str, "emotion": "happy|shocked|dizzy|pointing|smug", "duration_hint": float}})
"""
    resp = client.chat.completions.create(
        model="gpt-4o-mini",
        response_format={"type": "json_object"},
        messages=[{"role": "user", "content": prompt}],
    )
    return json.loads(resp.choices[0].message.content)

def generate_history_chapter(documentary_title: str, chapter_num: int, total_chapters: int, chapter_topic: str) -> dict:
    client = OpenAI(api_key=OPENAI_API_KEY)
    prompt = f"""Write Chapter {chapter_num} of {total_chapters} for a 2.5-hour gripping History documentary.
Documentary: {documentary_title}
Chapter Topic: {chapter_topic}
Rules:
- Length: ~1200-1400 spoken words (8-10 min narration).
- End with an open-loop cliffhanger transitioning into the next chapter so viewers never get bored.
- Vivid storytelling, human drama, zero textbook dryness, NO mention of AI.
Return strict JSON with keys: title, narration_text, visual_prompts (list of 6 scene descriptions), mood (epic|mystery|somber|intrigue).
"""
    resp = client.chat.completions.create(
        model="gpt-4o-mini",
        response_format={"type": "json_object"},
        messages=[{"role": "user", "content": prompt}],
    )
    return json.loads(resp.choices[0].message.content)
