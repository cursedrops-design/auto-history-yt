import sqlite3
from src.config import DB_PATH

def get_conn() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db() -> None:
    with get_conn() as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS topics (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            canonical_key TEXT UNIQUE NOT NULL,
            title TEXT NOT NULL,
            era TEXT NOT NULL,
            angle_type TEXT NOT NULL,
            content_type TEXT NOT NULL CHECK(content_type IN ('short', 'history')),
            embedding_json TEXT,
            priority_score REAL DEFAULT 1.0,
            status TEXT DEFAULT 'unused' CHECK(status IN ('unused', 'used', 'blocked')),
            published_video_id TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            used_at TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS uploads (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            video_id TEXT UNIQUE NOT NULL,
            topic_id INTEGER,
            content_type TEXT NOT NULL,
            title TEXT NOT NULL,
            scheduled_utc TEXT,
            status TEXT DEFAULT 'uploaded',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(topic_id) REFERENCES topics(id)
        );

        CREATE TABLE IF NOT EXISTS performance_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            video_id TEXT NOT NULL,
            views INTEGER DEFAULT 0,
            avg_percentage_viewed REAL DEFAULT 0.0,
            ctr REAL DEFAULT 0.0,
            swipe_away_rate REAL DEFAULT 0.0,
            notes TEXT,
            recorded_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS prompt_overrides (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            rule_key TEXT UNIQUE NOT NULL,
            rule_text TEXT NOT NULL,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        """)
