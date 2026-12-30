"""SQLite storage. The database file lives outside git (data/runtime/)."""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path

SCHEMA_VERSION = 8

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- Only what the bot needs: no names, usernames or message history.
CREATE TABLE IF NOT EXISTS user_settings (
    user_id INTEGER PRIMARY KEY,
    direction TEXT NOT NULL DEFAULT 'auto',
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS saved_words (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    word TEXT NOT NULL,
    translation TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (user_id, word)
);

-- One row per suggested fix. Stores the fragment, not the full text,
-- unless STORE_RAW_TEXT=true (off by default).
CREATE TABLE IF NOT EXISTS corrections (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    original TEXT NOT NULL,
    replacement TEXT NOT NULL,
    type TEXT NOT NULL,
    severity TEXT NOT NULL,
    explanation TEXT NOT NULL,
    model TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    raw_text TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_corrections_user ON corrections(user_id);

-- Personal deck, practised in the bot. `kind` is mistake (a confirmed
-- correction) or word (something the user asked to remember). ease,
-- interval_days, reps, lapses and due_at belonged to /review: unused now,
-- kept so that the change needs no migration and can be rolled back.
CREATE TABLE IF NOT EXISTS cards (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('mistake', 'word')),
    source_key TEXT NOT NULL,
    ask TEXT NOT NULL CHECK (ask IN ('fix', 'say', 'mean')),
    front TEXT NOT NULL,
    back TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    ease REAL NOT NULL DEFAULT 2.5,
    interval_days INTEGER NOT NULL DEFAULT 0,
    reps INTEGER NOT NULL DEFAULT 0,
    lapses INTEGER NOT NULL DEFAULT 0,
    due_at TEXT NOT NULL DEFAULT (datetime('now')),
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (user_id, kind, source_key)
);
CREATE INDEX IF NOT EXISTS idx_cards_due ON cards(user_id, due_at);

-- One row per quiz answer. Stores only whether it was right, never the
-- question or the answer itself.
CREATE TABLE IF NOT EXISTS practice_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    ok INTEGER NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_practice_user ON practice_log(user_id, created_at);

CREATE TABLE IF NOT EXISTS correction_feedback (
    correction_id TEXT NOT NULL REFERENCES corrections(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL,
    verdict TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (correction_id, user_id)
);

-- Product analytics: one row per user action. Pseudonymous user key
-- (salted hash, not the Telegram ID), no message text, allow-listed fields.
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL DEFAULT (datetime('now')),
    user_key TEXT NOT NULL,
    event TEXT NOT NULL,
    source TEXT,
    direction TEXT,
    ok INTEGER,
    latency_ms INTEGER,
    chars INTEGER,
    detail TEXT
);
CREATE INDEX IF NOT EXISTS idx_events_ts ON events(ts);
CREATE INDEX IF NOT EXISTS idx_events_user ON events(user_key);

-- "🐞 Помилка": the user flagged a wrong bot answer. Stored only on that
-- explicit press: the request, the answer as shown and an optional comment,
-- so the error can be reviewed later (/bugs). Removed by /delete_my_data
-- and by retention like everything else.
CREATE TABLE IF NOT EXISTS bug_reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    feature TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT '',
    user_text TEXT NOT NULL DEFAULT '',
    bot_text TEXT NOT NULL,
    comment TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'done')),
    message_id INTEGER,
    bot_version TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_bug_reports_status ON bug_reports(status, created_at);
CREATE INDEX IF NOT EXISTS idx_bug_reports_user ON bug_reports(user_id);

-- /journal: an admin's own translations, only while that admin has it switched on
-- (a row in translation_journals). Kept for 30 days, read only by the same person.
CREATE TABLE IF NOT EXISTS translation_journals (
    user_id INTEGER PRIMARY KEY,
    since TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS translation_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    direction TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT '',
    user_text TEXT NOT NULL,
    bot_text TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_translation_log_user ON translation_log(user_id, created_at);

-- Topic quiz results per item of the class deck. item_key is a hash of the
-- word or rule title: lesson text never reaches this database.
CREATE TABLE IF NOT EXISTS quiz_progress (
    user_id INTEGER NOT NULL,
    item_key TEXT NOT NULL,
    right_count INTEGER NOT NULL DEFAULT 0,
    wrong_count INTEGER NOT NULL DEFAULT 0,
    streak INTEGER NOT NULL DEFAULT 0,
    last_at TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (user_id, item_key)
);

-- Items already asked in the current round through a topic (topic_key and
-- item_key are hashes). A round ends when every item of the topic was asked.
CREATE TABLE IF NOT EXISTS quiz_rounds (
    user_id INTEGER NOT NULL,
    topic_key TEXT NOT NULL,
    item_key TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (user_id, topic_key, item_key)
);

-- Days (bot's local date) with at least one practice answer, for the weekly goal.
CREATE TABLE IF NOT EXISTS activity_days (
    user_id INTEGER NOT NULL,
    day TEXT NOT NULL,
    PRIMARY KEY (user_id, day)
);

-- Opt-in practice reminders. ignored counts reminders in a row that were not
-- followed by practice that day; enough of them pause the reminders.
CREATE TABLE IF NOT EXISTS reminders (
    user_id INTEGER PRIMARY KEY,
    hour INTEGER NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    ignored INTEGER NOT NULL DEFAULT 0,
    last_sent_day TEXT,
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- The exam task a user is working on («Письмо», «Говоріння»), so that an update
-- of the bot does not lose it. Only its id, for a few hours. Times are Unix seconds;
-- bell_at is the end of the preparation, if its timer is running.
CREATE TABLE IF NOT EXISTS waiting_tasks (
    user_id INTEGER NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('letter', 'speaking')),
    task_id TEXT NOT NULL,
    since INTEGER NOT NULL,
    bell_at INTEGER,
    PRIMARY KEY (user_id, kind)
);

-- Aggregated counters only. Never per-user, never message text.
CREATE TABLE IF NOT EXISTS metrics_daily (
    day TEXT NOT NULL,
    name TEXT NOT NULL,
    count INTEGER NOT NULL DEFAULT 0,
    total_ms INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (day, name)
);
"""


class Database:
    def __init__(self, path: Path | str):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._conn.execute("PRAGMA foreign_keys = ON")
            if self.path != ":memory:":
                self._conn.execute("PRAGMA journal_mode = WAL")
            self._conn.executescript(SCHEMA)
            self._conn.execute(
                "INSERT OR REPLACE INTO meta(key, value) VALUES ('schema_version', ?)",
                (str(SCHEMA_VERSION),),
            )

    def execute(self, sql: str, params: tuple = ()) -> sqlite3.Cursor:
        with self._lock:
            return self._conn.execute(sql, params)

    def query(self, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(sql, params).fetchall()

    def transaction(self, statements: list[tuple[str, tuple]]) -> None:
        with self._lock:
            self._conn.execute("BEGIN")
            try:
                for sql, params in statements:
                    self._conn.execute(sql, params)
            except Exception:
                self._conn.execute("ROLLBACK")
                raise
            self._conn.execute("COMMIT")

    def copy_to(self, path: Path | str) -> None:
        """A consistent copy while the bot is running (SQLite's own backup)."""
        target = sqlite3.connect(str(path))
        try:
            with self._lock:
                self._conn.backup(target)
            target.execute("VACUUM")  # rows deleted long ago do not travel into the copy
            target.execute("PRAGMA journal_mode = DELETE")  # one file, no -wal next to it
        finally:
            target.close()

    def close(self) -> None:
        with self._lock:
            self._conn.close()
