from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from .config import DB_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS reels(
  id INTEGER PRIMARY KEY,
  shortcode TEXT UNIQUE NOT NULL,
  url TEXT NOT NULL,
  author_username TEXT,
  caption TEXT,
  audio_title TEXT,
  like_count INTEGER,
  save_date TEXT,
  collection_name TEXT,
  status TEXT NOT NULL DEFAULT 'pending'
    CHECK(status IN ('pending','fetched','enriched','signaled','classified','final','needs_review','unavailable')),
  thumb_path TEXT,
  n_keyframes INTEGER NOT NULL DEFAULT 0,
  final_category_id INTEGER REFERENCES categories(id),
  has_video_pass INTEGER NOT NULL DEFAULT 0,
  fetch_tier_used INTEGER,
  error_note TEXT,
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_reels_status ON reels(status);

CREATE TABLE IF NOT EXISTS categories(
  id INTEGER PRIMARY KEY,
  parent_id INTEGER REFERENCES categories(id),
  name TEXT NOT NULL,
  path TEXT UNIQUE NOT NULL,
  description TEXT DEFAULT '',
  source TEXT NOT NULL DEFAULT 'auto' CHECK(source IN ('auto','user')),
  active INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS classifications(
  id INTEGER PRIMARY KEY,
  reel_id INTEGER NOT NULL REFERENCES reels(id),
  run_id INTEGER,
  category_path TEXT,
  tags_json TEXT DEFAULT '[]',
  confidence REAL,
  rationale TEXT,
  votes_json TEXT,
  model TEXT,
  prompt_version TEXT,
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_class_reel ON classifications(reel_id);

CREATE TABLE IF NOT EXISTS review_queue(
  id INTEGER PRIMARY KEY,
  reel_id INTEGER NOT NULL UNIQUE REFERENCES reels(id),
  reason TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open','resolved','dismissed')),
  opened_at TEXT NOT NULL DEFAULT (datetime('now')),
  resolved_at TEXT
);

CREATE TABLE IF NOT EXISTS signals(
  reel_id INTEGER NOT NULL REFERENCES reels(id),
  kind TEXT NOT NULL CHECK(kind IN ('ocr','transcript','av_meta')),
  payload_path TEXT,
  text_content TEXT,
  model_ver TEXT,
  PRIMARY KEY(reel_id, kind)
);

CREATE TABLE IF NOT EXISTS corrections(
  id INTEGER PRIMARY KEY,
  reel_id INTEGER NOT NULL REFERENCES reels(id),
  wrong_path TEXT,
  right_path TEXT NOT NULL,
  note TEXT,
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS runs(
  id INTEGER PRIMARY KEY,
  kind TEXT NOT NULL,
  started_at TEXT NOT NULL DEFAULT (datetime('now')),
  finished_at TEXT,
  stats_json TEXT
);

CREATE TABLE IF NOT EXISTS quota_log(
  day TEXT PRIMARY KEY,
  gemini_calls INTEGER NOT NULL DEFAULT 0,
  tier1_calls INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS key_usage(
  day TEXT NOT NULL,
  key_idx INTEGER NOT NULL,
  calls INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY(day, key_idx)
);

CREATE TABLE IF NOT EXISTS eval_labels(
  reel_id INTEGER PRIMARY KEY REFERENCES reels(id),
  true_category_path TEXT NOT NULL,
  labeled_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS reel_categories(
  reel_id INTEGER NOT NULL REFERENCES reels(id),
  category_id INTEGER NOT NULL REFERENCES categories(id),
  is_primary INTEGER NOT NULL DEFAULT 0,
  assigned_by TEXT NOT NULL DEFAULT 'model' CHECK(assigned_by IN ('model','user','merge')),
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  PRIMARY KEY(reel_id, category_id)
);
CREATE INDEX IF NOT EXISTS idx_rc_cat ON reel_categories(category_id);

CREATE TABLE IF NOT EXISTS merge_suggestions(
  id INTEGER PRIMARY KEY,
  keep_id INTEGER NOT NULL REFERENCES categories(id),
  merge_id INTEGER NOT NULL REFERENCES categories(id),
  score REAL NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','applied','dismissed')),
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE VIRTUAL TABLE IF NOT EXISTS fts_reels USING fts5(
  shortcode UNINDEXED, caption, author_username, audio_title, ocr_text, transcript_text
);
"""


def migrate_v2(conn: sqlite3.Connection) -> None:
    """Idempotent v2 migration: multi-category junction + category lifecycle."""
    cols = [r[1] for r in conn.execute("PRAGMA table_info(categories)").fetchall()]
    if "status" not in cols:
        conn.execute("ALTER TABLE categories ADD COLUMN status TEXT NOT NULL DEFAULT 'active'")
    conn.execute("UPDATE categories SET status='retired' WHERE active=0")
    conn.execute("""
        INSERT OR IGNORE INTO reel_categories(reel_id, category_id, is_primary, assigned_by)
        SELECT id, final_category_id, 1, 'model' FROM reels
        WHERE final_category_id IS NOT NULL
    """)
    # v5: deep-stage daily ledger
    qcols = [r[1] for r in conn.execute("PRAGMA table_info(quota_log)").fetchall()]
    if "deep_calls" not in qcols:
        conn.execute("ALTER TABLE quota_log ADD COLUMN deep_calls INTEGER NOT NULL DEFAULT 0")
    # v5: signals.kind gains 'av_meta' -> rebuild table (SQLite can't alter CHECK)
    sql_row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='signals'").fetchone()
    if sql_row and "av_meta" not in (sql_row["sql"] or ""):
        conn.executescript("""
            CREATE TABLE signals_new(
              reel_id INTEGER NOT NULL REFERENCES reels(id),
              kind TEXT NOT NULL CHECK(kind IN ('ocr','transcript','av_meta')),
              payload_path TEXT,
              text_content TEXT,
              model_ver TEXT,
              PRIMARY KEY(reel_id, kind)
            );
            INSERT OR IGNORE INTO signals_new SELECT * FROM signals;
            DROP TABLE signals;
            ALTER TABLE signals_new RENAME TO signals;
        """)


def connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_schema() -> None:
    with closing_conn() as conn:
        conn.executescript(SCHEMA)
        migrate_v2(conn)


@contextmanager
def closing_conn():
    conn = connect()
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def all(sql: str, args: tuple = ()) -> list[dict]:
    with closing_conn() as conn:
        return [dict(r) for r in conn.execute(sql, args).fetchall()]


def one_shot(sql: str, args: tuple = ()) -> dict | None:
    rows = all(sql, args)
    return rows[0] if rows else None


def bump_quota(conn: sqlite3.Connection, column: str, amount: int = 1) -> int:
    """Increment today's usage counter; return the new total."""
    import datetime as _dt
    day = _dt.date.today().isoformat()
    conn.execute(
        f"INSERT INTO quota_log(day, {column}) VALUES(?, ?) "
        f"ON CONFLICT(day) DO UPDATE SET {column} = {column} + ?",
        (day, amount, amount),
    )
    row = conn.execute(f"SELECT {column} FROM quota_log WHERE day=?", (day,)).fetchone()
    return int(row[0])
