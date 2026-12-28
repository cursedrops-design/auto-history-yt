import json
import re
import numpy as np
from openai import OpenAI
from src.config import OPENAI_API_KEY, SIMILARITY_THRESHOLD
from src.utils.db import get_conn

def normalize_key(era: str, subject: str, angle: str) -> str:
    raw = f"{era}_{subject}_{angle}".lower().strip()
    return re.sub(r"[^a-z0-9]+", "_", raw).strip("_")

def cosine_similarity(a: list[float], b: list[float]) -> float:
    va, vb = np.array(a, dtype=np.float32), np.array(b, dtype=np.float32)
    denom = (np.linalg.norm(va) * np.linalg.norm(vb))
    return float(np.dot(va, vb) / denom) if denom > 0 else 0.0

def get_embedding(text: str) -> list[float]:
    if not OPENAI_API_KEY:
        return []
    client = OpenAI(api_key=OPENAI_API_KEY)
    resp = client.embeddings.create(model="text-embedding-3-small", input=text)
    return resp.data[0].embedding

def is_duplicate(canonical_key: str, title: str, embedding: list[float]) -> bool:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT id FROM topics WHERE canonical_key = ?", (canonical_key,)
        ).fetchone()
        if row:
            return True

        if embedding:
            rows = conn.execute(
                "SELECT embedding_json FROM topics WHERE embedding_json IS NOT NULL"
            ).fetchall()
            for r in rows:
                try:
                    existing = json.loads(r["embedding_json"])
                    if cosine_similarity(embedding, existing) >= SIMILARITY_THRESHOLD:
                        return True
                except Exception:
                    continue
    return False

def add_topic_if_unique(era: str, subject: str, angle_type: str, title: str, content_type: str = "short", priority: float = 1.0) -> bool:
    key = normalize_key(era, subject, angle_type)
    emb = get_embedding(f"{era} {title} {angle_type}")
    if is_duplicate(key, title, emb):
        return False
    with get_conn() as conn:
        conn.execute(
            """INSERT OR IGNORE INTO topics
               (canonical_key, title, era, angle_type, content_type, embedding_json, priority_score)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (key, title, era, angle_type, content_type, json.dumps(emb) if emb else None, priority),
        )
    return True

def pop_next_topic(content_type: str = "short") -> dict | None:
    with get_conn() as conn:
        row = conn.execute(
            """SELECT * FROM topics
               WHERE status = 'unused' AND content_type = ?
               ORDER BY priority_score DESC, id ASC
               LIMIT 1""",
            (content_type,),
        ).fetchone()
        return dict(row) if row else None

def mark_topic_used(topic_id: int, video_id: str) -> None:
    with get_conn() as conn:
        conn.execute(
            """UPDATE topics
               SET status = 'used', published_video_id = ?, used_at = CURRENT_TIMESTAMP
               WHERE id = ?""",
            (video_id, topic_id),
        )
