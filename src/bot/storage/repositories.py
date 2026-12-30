"""Data access. Every query is parameterized."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import secrets
import sqlite3
import time
from dataclasses import dataclass

from bot.language import Direction
from bot.models.correction import Correction, Verdict
from bot.services.dictionary import normalize
from bot.services.review import ASK_FIX, ASKS
from bot.storage.database import Database


def today() -> str:
    return dt.datetime.now(dt.UTC).date().isoformat()


def _as_utc(moment: dt.datetime | None) -> dt.datetime:
    if moment is None:
        moment = dt.datetime.now(dt.UTC)
    if moment.tzinfo is not None:
        moment = moment.astimezone(dt.UTC).replace(tzinfo=None)
    return moment.replace(microsecond=0)


def _stamp(moment: dt.datetime | None) -> str:
    """UTC timestamp in the same shape as SQLite datetime('now')."""
    return _as_utc(moment).strftime("%Y-%m-%d %H:%M:%S")


def _clean(text: str, limit: int) -> str:
    return " ".join(text.split())[:limit]


class SettingsRepository:
    def __init__(self, db: Database):
        self.db = db

    def get_direction(self, user_id: int) -> Direction:
        rows = self.db.query("SELECT direction FROM user_settings WHERE user_id = ?", (user_id,))
        if not rows:
            return Direction.AUTO
        try:
            return Direction(rows[0]["direction"])
        except ValueError:
            return Direction.AUTO

    def set_direction(self, user_id: int, direction: Direction) -> None:
        self.db.execute(
            "INSERT INTO user_settings(user_id, direction) VALUES (?, ?) "
            "ON CONFLICT(user_id) DO UPDATE SET direction = excluded.direction, "
            "updated_at = datetime('now')",
            (user_id, direction.value),
        )


class SavedWordsRepository:
    def __init__(self, db: Database):
        self.db = db

    def save(self, user_id: int, word: str, translation: str) -> None:
        self.db.execute(
            "INSERT OR IGNORE INTO saved_words(user_id, word, translation) VALUES (?, ?, ?)",
            (user_id, word[:100], translation[:300]),
        )

    def list(self, user_id: int, limit: int = 20) -> list[tuple[str, str]]:
        rows = self.db.query(
            "SELECT word, translation FROM saved_words WHERE user_id = ? "
            "ORDER BY created_at DESC, id DESC LIMIT ?",
            (user_id, limit),
        )
        return [(r["word"], r["translation"]) for r in rows]


@dataclass(frozen=True)
class Card:
    id: int
    kind: str
    ask: str
    front: str
    back: str
    note: str
    source_key: str = ""


_CARD_COLUMNS = "id, kind, ask, front, back, note, source_key"


class CardsRepository:
    """One deck per user, practised in the bot. Mistake cards mirror confirmed
    corrections; word cards are added only when the user asks to remember
    something. Progress lives in quiz_progress; the table's scheduling columns
    are left over from /review and no longer used."""

    def __init__(self, db: Database):
        self.db = db

    def _card(self, row: sqlite3.Row) -> Card:
        return Card(
            id=row["id"],
            kind=row["kind"],
            ask=row["ask"],
            front=row["front"],
            back=row["back"],
            note=row["note"],
            source_key=row["source_key"],
        )

    def get(self, user_id: int, card_id: int) -> Card | None:
        rows = self.db.query(
            f"SELECT {_CARD_COLUMNS} FROM cards WHERE id = ? AND user_id = ?",
            (card_id, user_id),
        )
        return self._card(rows[0]) if rows else None

    def deck(self, user_id: int, limit: int = 1000) -> list[Card]:
        """The whole deck, oldest card first."""
        rows = self.db.query(
            f"SELECT {_CARD_COLUMNS} FROM cards WHERE user_id = ? ORDER BY id DESC LIMIT ?",
            (user_id, limit),
        )
        return [self._card(row) for row in reversed(rows)]

    def with_wiki_leftovers(self) -> list[tuple[int, Card]]:
        """(user_id, card) for words that may have a stray "uk" or "}}" in the translation."""
        rows = self.db.query(
            f"SELECT user_id, {_CARD_COLUMNS} FROM cards WHERE kind = 'word' AND ask = 'mean' "
            "AND (' ' || replace(back, ';', ' ') || ' ' LIKE '% uk %' OR back LIKE '%}}%') ORDER BY id"
        )
        return [(row["user_id"], self._card(row)) for row in rows]

    def set_back(self, user_id: int, card_id: int, back: str) -> None:
        """Only the translation changes: progress and retention stay as they are."""
        self.db.execute(
            "UPDATE cards SET back = ? WHERE id = ? AND user_id = ?", (_clean(back, 500), card_id, user_id)
        )

    def touch(self, user_id: int, card_id: int, now: dt.datetime | None = None) -> None:
        """The card was practised: retention counts from this day."""
        self.db.execute(
            "UPDATE cards SET updated_at = ? WHERE id = ? AND user_id = ?", (_stamp(now), card_id, user_id)
        )

    def save_word(
        self,
        user_id: int,
        ask: str,
        front: str,
        back: str,
        note: str = "",
        now: dt.datetime | None = None,
    ) -> str:
        """Insert or refresh a word card. Returns saved, updated, exists, or rejected."""
        if ask not in ASKS or ask == ASK_FIX:
            return "rejected"
        front, back, note = _clean(front, 300), _clean(back, 500), _clean(note, 400)
        key = normalize(front)[:300]
        if not key or not back or key == normalize(back):
            return "rejected"
        moment = _stamp(now)
        rows = self.db.query(
            "SELECT id, ask, front, back, note FROM cards "
            "WHERE user_id = ? AND kind = 'word' AND source_key = ?",
            (user_id, key),
        )
        if not rows:
            self.db.execute(
                "INSERT INTO cards(user_id, kind, source_key, ask, front, back, note, updated_at) "
                "VALUES (?, 'word', ?, ?, ?, ?, ?, ?)",
                (user_id, key, ask, front, back, note, moment),
            )
            return "saved"
        row = rows[0]
        if row["ask"] == ask and row["front"] == front and row["back"] == back and row["note"] == note:
            return "exists"
        self.db.execute(
            "UPDATE cards SET ask = ?, front = ?, back = ?, note = ?, updated_at = ? "
            "WHERE id = ? AND user_id = ?",
            (ask, front, back, note, moment, row["id"], user_id),
        )
        return "updated"

    def sync_mistakes(self, user_id: int, now: dt.datetime | None = None) -> None:
        """Match mistake cards to corrections the user confirmed as real errors.

        A correction that is no longer "this is an error" loses its card.
        """
        moment = _stamp(now)
        self.db.transaction(
            [
                (
                    "DELETE FROM cards WHERE user_id = ? AND kind = 'mistake' AND source_key NOT IN ("
                    "SELECT c.id FROM corrections c "
                    "JOIN correction_feedback f ON f.correction_id = c.id "
                    "WHERE c.user_id = ? AND f.user_id = ? AND f.verdict = ?)",
                    (user_id, user_id, user_id, Verdict.ERROR.value),
                ),
                (
                    "INSERT INTO cards(user_id, kind, source_key, ask, front, back, note, updated_at) "
                    "SELECT c.user_id, 'mistake', c.id, ?, c.original, c.replacement, c.explanation, ? "
                    "FROM corrections c JOIN correction_feedback f ON f.correction_id = c.id "
                    "WHERE c.user_id = ? AND f.user_id = ? AND f.verdict = ? "
                    "ON CONFLICT(user_id, kind, source_key) DO NOTHING",
                    (ASK_FIX, moment, user_id, user_id, Verdict.ERROR.value),
                ),
            ]
        )


class PracticeLogRepository:
    """Right/wrong results of every quiz answer, for /progress. No text."""

    def __init__(self, db: Database):
        self.db = db

    def record(self, user_id: int, ok: bool, now: dt.datetime | None = None) -> None:
        self.db.execute(
            "INSERT INTO practice_log(user_id, ok, created_at) VALUES (?, ?, ?)",
            (user_id, int(ok), _stamp(now)),
        )

    def week(self, user_id: int, now: dt.datetime | None = None) -> tuple[int, int]:
        """(correct, total) since the moment seven days before `now`."""
        since = _stamp(_as_utc(now) - dt.timedelta(days=7))
        rows = self.db.query(
            "SELECT COUNT(*) AS n, COALESCE(SUM(ok), 0) AS good FROM practice_log "
            "WHERE user_id = ? AND created_at >= ?",
            (user_id, since),
        )
        return int(rows[0]["good"]), int(rows[0]["n"])


@dataclass(frozen=True)
class ItemStats:
    right: int
    wrong: int
    streak: int  # correct answers in a row; 0 after a mistake
    last_at: str


class QuizProgressRepository:
    """Topic quiz results. Keys are hashes of class-deck items, never their text."""

    def __init__(self, db: Database):
        self.db = db

    def record(self, user_id: int, item_key: str, ok: bool, now: dt.datetime | None = None) -> None:
        moment = _stamp(now)
        self.db.execute(
            "INSERT INTO quiz_progress(user_id, item_key, right_count, wrong_count, streak, last_at) "
            "VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(user_id, item_key) DO UPDATE SET "
            "right_count = right_count + excluded.right_count, "
            "wrong_count = wrong_count + excluded.wrong_count, "
            "streak = CASE WHEN excluded.right_count > 0 THEN streak + 1 ELSE 0 END, "
            "last_at = excluded.last_at",
            (user_id, item_key[:64], int(ok), int(not ok), int(ok), moment),
        )

    def stats(self, user_id: int) -> dict[str, ItemStats]:
        rows = self.db.query(
            "SELECT item_key, right_count, wrong_count, streak, last_at FROM quiz_progress WHERE user_id = ?",
            (user_id,),
        )
        return {
            row["item_key"]: ItemStats(
                int(row["right_count"]), int(row["wrong_count"]), int(row["streak"]), row["last_at"]
            )
            for row in rows
        }


class QuizRoundsRepository:
    """Which items were asked in the current round through a topic. Hashes only."""

    def __init__(self, db: Database):
        self.db = db

    def asked(self, user_id: int, topic_key: str) -> set[str]:
        rows = self.db.query(
            "SELECT item_key FROM quiz_rounds WHERE user_id = ? AND topic_key = ?", (user_id, topic_key)
        )
        return {row["item_key"] for row in rows}

    def add(self, user_id: int, topic_key: str, item_key: str) -> None:
        self.db.execute(
            "INSERT OR IGNORE INTO quiz_rounds(user_id, topic_key, item_key) VALUES (?, ?, ?)",
            (user_id, topic_key[:64], item_key[:64]),
        )

    def reset(self, user_id: int, topic_key: str) -> None:
        self.db.execute("DELETE FROM quiz_rounds WHERE user_id = ? AND topic_key = ?", (user_id, topic_key))


class ActivityRepository:
    """Practice days for the weekly goal: a local date per row, nothing else."""

    def __init__(self, db: Database):
        self.db = db

    def mark(self, user_id: int, day: dt.date) -> bool:
        """True when this is the first practice of that day."""
        cursor = self.db.execute(
            "INSERT OR IGNORE INTO activity_days(user_id, day) VALUES (?, ?)", (user_id, day.isoformat())
        )
        return cursor.rowcount > 0

    def days(self, user_id: int, since: dt.date) -> set[dt.date]:
        rows = self.db.query(
            "SELECT day FROM activity_days WHERE user_id = ? AND day >= ?", (user_id, since.isoformat())
        )
        return {dt.date.fromisoformat(row["day"]) for row in rows}

    def last_day(self, user_id: int) -> dt.date | None:
        rows = self.db.query("SELECT MAX(day) AS day FROM activity_days WHERE user_id = ?", (user_id,))
        return dt.date.fromisoformat(rows[0]["day"]) if rows and rows[0]["day"] else None

    def has(self, user_id: int, day: dt.date) -> bool:
        rows = self.db.query(
            "SELECT 1 FROM activity_days WHERE user_id = ? AND day = ?", (user_id, day.isoformat())
        )
        return bool(rows)


@dataclass(frozen=True)
class Reminder:
    user_id: int
    hour: int
    enabled: bool
    ignored: int
    last_sent_day: str | None


class RemindersRepository:
    """Opt-in reminders: the hour, on/off, and how many were ignored in a row."""

    def __init__(self, db: Database):
        self.db = db

    def _row(self, row: sqlite3.Row) -> Reminder:
        return Reminder(
            user_id=int(row["user_id"]),
            hour=int(row["hour"]),
            enabled=bool(row["enabled"]),
            ignored=int(row["ignored"]),
            last_sent_day=row["last_sent_day"],
        )

    def get(self, user_id: int) -> Reminder | None:
        rows = self.db.query("SELECT * FROM reminders WHERE user_id = ?", (user_id,))
        return self._row(rows[0]) if rows else None

    def set_hour(self, user_id: int, hour: int) -> None:
        """Turn reminders on at this hour. Starts a fresh ignored count."""
        if not 0 <= hour <= 23:
            raise ValueError("hour must be 0-23")
        self.db.execute(
            "INSERT INTO reminders(user_id, hour, enabled, ignored) VALUES (?, ?, 1, 0) "
            "ON CONFLICT(user_id) DO UPDATE SET hour = excluded.hour, enabled = 1, ignored = 0, "
            "updated_at = datetime('now')",
            (user_id, hour),
        )

    def disable(self, user_id: int) -> None:
        self.db.execute(
            "UPDATE reminders SET enabled = 0, updated_at = datetime('now') WHERE user_id = ?", (user_id,)
        )

    def enabled(self) -> list[Reminder]:
        return [self._row(row) for row in self.db.query("SELECT * FROM reminders WHERE enabled = 1")]

    def mark_sent(self, user_id: int, day: dt.date, ignored: int) -> None:
        self.db.execute(
            "UPDATE reminders SET last_sent_day = ?, ignored = ?, updated_at = datetime('now') "
            "WHERE user_id = ?",
            (day.isoformat(), ignored, user_id),
        )

    def pause(self, user_id: int, day: dt.date) -> None:
        self.db.execute(
            "UPDATE reminders SET enabled = 0, ignored = 0, last_sent_day = ?, updated_at = datetime('now') "
            "WHERE user_id = ?",
            (day.isoformat(), user_id),
        )


class DeckBatchRepository:
    """Ids of the last cards added to the class deck. No lesson text."""

    KEY = "deck_last_batch"

    def __init__(self, db: Database):
        self.db = db

    def get(self) -> list[str]:
        rows = self.db.query("SELECT value FROM meta WHERE key = ?", (self.KEY,))
        if not rows:
            return []
        try:
            data = json.loads(rows[0]["value"])
        except json.JSONDecodeError:
            return []
        if not isinstance(data, list) or not all(isinstance(item, str) for item in data):
            return []
        return data

    def set(self, ids: list[str]) -> None:
        self.db.execute(
            "INSERT INTO meta(key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (self.KEY, json.dumps(ids)),
        )

    def clear(self) -> None:
        self.db.execute("DELETE FROM meta WHERE key = ?", (self.KEY,))


class WaitingTasksRepository:
    """The task whose text or voice message the bot is waiting for."""

    TTL_SECONDS = 6 * 3600

    def __init__(self, db: Database):
        self.db = db

    def put(self, user_id: int, kind: str, task_id: str, bell_at: int | None = None) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO waiting_tasks(user_id, kind, task_id, since, bell_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (user_id, kind, task_id, int(time.time()), bell_at),
        )

    def get(self, user_id: int, kind: str) -> str | None:
        rows = self.db.query(
            "SELECT task_id FROM waiting_tasks WHERE user_id = ? AND kind = ? AND since > ?",
            (user_id, kind, int(time.time()) - self.TTL_SECONDS),
        )
        return rows[0]["task_id"] if rows else None

    def clear(self, user_id: int, kind: str) -> None:
        self.db.execute("DELETE FROM waiting_tasks WHERE user_id = ? AND kind = ?", (user_id, kind))

    def drop_bell(self, user_id: int) -> None:
        self.db.execute("UPDATE waiting_tasks SET bell_at = NULL WHERE user_id = ?", (user_id,))

    def bells(self) -> list[tuple[int, str, int]]:
        """User, task and time of every preparation timer that has not rung."""
        rows = self.db.query("SELECT user_id, task_id, bell_at FROM waiting_tasks WHERE bell_at IS NOT NULL")
        return [(row["user_id"], row["task_id"], row["bell_at"]) for row in rows]

    def purge(self) -> None:
        self.db.execute("DELETE FROM waiting_tasks WHERE since <= ?", (int(time.time()) - self.TTL_SECONDS,))


class RecordingsRepository:
    """Telegram file ids of the recordings of «Аудіювання»: each is made once.
    They are the bot's own files, nothing about the people who listen."""

    def __init__(self, db: Database):
        self.db = db

    def _key(self, task_id: str) -> str:
        return f"hearing_file:{task_id}"

    def get(self, task_id: str, version: str) -> str | None:
        """None if there is none, or if it is a recording of another text."""
        rows = self.db.query("SELECT value FROM meta WHERE key = ?", (self._key(task_id),))
        kept, _, file_id = rows[0]["value"].partition(":") if rows else ("", "", "")
        return file_id if file_id and kept == version else None

    def save(self, task_id: str, version: str, file_id: str) -> None:
        self.db.execute(
            "INSERT INTO meta(key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (self._key(task_id), f"{version}:{file_id}"),
        )

    def forget(self, task_id: str) -> None:
        self.db.execute("DELETE FROM meta WHERE key = ?", (self._key(task_id),))


@dataclass(frozen=True)
class StoredCorrection:
    id: str
    original: str
    replacement: str
    type: str
    explanation: str
    verdict: str | None


class CorrectionsRepository:
    def __init__(self, db: Database):
        self.db = db

    def add(
        self,
        user_id: int,
        correction: Correction,
        model: str,
        prompt_version: str,
        raw_text: str | None = None,
    ) -> None:
        self.db.execute(
            "INSERT INTO corrections(id, user_id, original, replacement, type, severity, "
            "explanation, model, prompt_version, raw_text) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                correction.id,
                user_id,
                correction.original,
                correction.replacement,
                correction.type.value,
                correction.severity.value,
                correction.explanation,
                model,
                prompt_version,
                raw_text,
            ),
        )

    def owner(self, correction_id: str) -> int | None:
        rows = self.db.query("SELECT user_id FROM corrections WHERE id = ?", (correction_id,))
        return rows[0]["user_id"] if rows else None

    def set_verdict(self, correction_id: str, user_id: int, verdict: Verdict) -> bool:
        """Upsert: re-voting changes the verdict, never duplicates it.
        Returns True if the stored verdict changed."""
        rows = self.db.query(
            "SELECT verdict FROM correction_feedback WHERE correction_id = ? AND user_id = ?",
            (correction_id, user_id),
        )
        if rows and rows[0]["verdict"] == verdict.value:
            return False
        self.db.execute(
            "INSERT INTO correction_feedback(correction_id, user_id, verdict) VALUES (?, ?, ?) "
            "ON CONFLICT(correction_id, user_id) DO UPDATE SET verdict = excluded.verdict, "
            "updated_at = datetime('now')",
            (correction_id, user_id, verdict.value),
        )
        return True

    def get_verdict(self, correction_id: str, user_id: int) -> Verdict | None:
        rows = self.db.query(
            "SELECT verdict FROM correction_feedback WHERE correction_id = ? AND user_id = ?",
            (correction_id, user_id),
        )
        return Verdict(rows[0]["verdict"]) if rows else None

    def confirmed_for_user(self, user_id: int, limit: int = 10) -> list[StoredCorrection]:
        rows = self.db.query(
            "SELECT c.id, c.original, c.replacement, c.type, c.explanation, f.verdict "
            "FROM corrections c JOIN correction_feedback f ON f.correction_id = c.id "
            "WHERE c.user_id = ? AND f.user_id = ? AND f.verdict = ? "
            "ORDER BY f.updated_at DESC LIMIT ?",
            (user_id, user_id, Verdict.ERROR.value, limit),
        )
        return [StoredCorrection(**dict(r)) for r in rows]

    def error_profile(self, user_id: int) -> list[tuple[str, int]]:
        """Confirmed error types, most frequent first."""
        rows = self.db.query(
            "SELECT c.type, COUNT(*) AS n FROM corrections c "
            "JOIN correction_feedback f ON f.correction_id = c.id "
            "WHERE c.user_id = ? AND f.user_id = ? AND f.verdict = ? "
            "GROUP BY c.type ORDER BY n DESC, c.type",
            (user_id, user_id, Verdict.ERROR.value),
        )
        return [(row["type"], row["n"]) for row in rows]

    def types_by_card(self, user_id: int, cards: list[Card]) -> dict[int, str]:
        keys = [card.source_key for card in cards if card.kind == "mistake"]
        if not keys:
            return {}
        marks = ", ".join("?" for _ in keys)
        rows = self.db.query(
            f"SELECT id, type FROM corrections WHERE user_id = ? AND id IN ({marks})",
            (user_id, *keys),
        )
        by_key = {row["id"]: row["type"] for row in rows}
        return {card.id: by_key[card.source_key] for card in cards if card.source_key in by_key}

    def quality_summary(self) -> list[dict]:
        """Aggregate quality by model / prompt version / type (admin only)."""
        rows = self.db.query(
            "SELECT c.model, c.prompt_version, c.type, f.verdict, COUNT(*) AS n "
            "FROM corrections c JOIN correction_feedback f ON f.correction_id = c.id "
            "GROUP BY c.model, c.prompt_version, c.type, f.verdict "
            "ORDER BY c.model, c.prompt_version, c.type, f.verdict"
        )
        return [dict(r) for r in rows]


@dataclass(frozen=True)
class BugReport:
    id: int
    user_id: int
    feature: str
    source: str
    user_text: str
    bot_text: str
    comment: str
    status: str
    bot_version: str
    created_at: str


class BugReportsRepository:
    """Reports from the "🐞 Помилка" button: a wrong bot answer flagged by the user.

    A report is written as soon as the button is pressed, so nothing is lost
    if the user never writes a comment. The comment is optional; "Скасувати"
    deletes the report.
    """

    FEATURES = frozenset({"translate", "say", "explain", "photo", "check", "letter", "speaking"})
    STATUSES = frozenset({"open", "done"})
    TEXT_LIMIT = 4000
    COMMENT_LIMIT = 1000

    def __init__(self, db: Database):
        self.db = db

    def create(
        self,
        user_id: int,
        feature: str,
        bot_text: str,
        *,
        user_text: str = "",
        source: str = "",
        message_id: int | None = None,
        bot_version: str = "",
    ) -> int:
        """Returns the report id. Pressing the button twice under the same
        answer reuses the open report instead of creating a duplicate."""
        if feature not in self.FEATURES:
            feature = "translate"
        if message_id is not None:
            rows = self.db.query(
                "SELECT id FROM bug_reports WHERE user_id = ? AND message_id = ? AND status = 'open'",
                (user_id, message_id),
            )
            if rows:
                return rows[0]["id"]
        cursor = self.db.execute(
            "INSERT INTO bug_reports(user_id, feature, source, user_text, bot_text, message_id, bot_version) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                user_id,
                feature,
                source[:40],
                user_text.strip()[: self.TEXT_LIMIT],
                bot_text.strip()[: self.TEXT_LIMIT],
                message_id,
                bot_version[:20],
            ),
        )
        return int(cursor.lastrowid)

    def _row(self, row: sqlite3.Row) -> BugReport:
        return BugReport(**{name: row[name] for name in BugReport.__dataclass_fields__})

    def get(self, report_id: int) -> BugReport | None:
        rows = self.db.query("SELECT * FROM bug_reports WHERE id = ?", (report_id,))
        return self._row(rows[0]) if rows else None

    def owner(self, report_id: int) -> int | None:
        rows = self.db.query("SELECT user_id FROM bug_reports WHERE id = ?", (report_id,))
        return rows[0]["user_id"] if rows else None

    def set_comment(self, report_id: int, user_id: int, comment: str) -> bool:
        cursor = self.db.execute(
            "UPDATE bug_reports SET comment = ?, updated_at = datetime('now') WHERE id = ? AND user_id = ?",
            (comment.strip()[: self.COMMENT_LIMIT], report_id, user_id),
        )
        return cursor.rowcount > 0

    def delete(self, report_id: int, user_id: int) -> bool:
        cursor = self.db.execute("DELETE FROM bug_reports WHERE id = ? AND user_id = ?", (report_id, user_id))
        return cursor.rowcount > 0

    def set_status(self, report_id: int, status: str) -> bool:
        """Admin action: mark a report reviewed ('done') or reopen it."""
        if status not in self.STATUSES:
            raise ValueError(f"status not allowed: {status}")
        cursor = self.db.execute(
            "UPDATE bug_reports SET status = ?, updated_at = datetime('now') WHERE id = ?",
            (status, report_id),
        )
        return cursor.rowcount > 0

    def list(self, status: str = "open", limit: int = 10) -> list[BugReport]:
        rows = self.db.query(
            "SELECT * FROM bug_reports WHERE status = ? ORDER BY created_at DESC, id DESC LIMIT ?",
            (status, limit),
        )
        return [self._row(r) for r in rows]

    def counts(self) -> dict[str, int]:
        rows = self.db.query("SELECT status, COUNT(*) AS n FROM bug_reports GROUP BY status")
        counts = {"open": 0, "done": 0}
        counts.update({r["status"]: r["n"] for r in rows})
        return counts

    def export_rows(self) -> list[dict]:
        """Everything for offline review. No Telegram IDs: they are not needed
        to understand what went wrong."""
        rows = self.db.query(
            "SELECT id, created_at, status, feature, source, bot_version, user_text, bot_text, comment "
            "FROM bug_reports ORDER BY id"
        )
        return [dict(r) for r in rows]


@dataclass(frozen=True)
class JournalEntry:
    id: int
    created_at: str
    direction: str
    source: str  # empty: nothing could translate it
    user_text: str
    bot_text: str


class TranslationJournalRepository:
    """Own translations of an admin who switched the journal on, for a weekly look at
    what the bot gets wrong. Everything here is per person: nobody reads the rows of another."""

    KEEP_DAYS = 30
    TEXT_LIMIT = 4000

    def __init__(self, db: Database):
        self.db = db

    def is_on(self, user_id: int) -> bool:
        return bool(self.db.query("SELECT 1 FROM translation_journals WHERE user_id = ?", (user_id,)))

    def turn_on(self, user_id: int) -> None:
        self.db.execute("INSERT OR IGNORE INTO translation_journals(user_id) VALUES (?)", (user_id,))

    def turn_off(self, user_id: int) -> None:
        self.db.execute("DELETE FROM translation_journals WHERE user_id = ?", (user_id,))

    def add(self, user_id: int, direction: str, source: str, user_text: str, bot_text: str) -> None:
        """Written only if this person's journal is on."""
        self.db.execute(
            "INSERT INTO translation_log(user_id, direction, source, user_text, bot_text) "
            "SELECT ?, ?, ?, ?, ? WHERE EXISTS (SELECT 1 FROM translation_journals WHERE user_id = ?)",
            (
                user_id,
                direction,
                source,
                user_text.strip()[: self.TEXT_LIMIT],
                bot_text.strip()[: self.TEXT_LIMIT],
                user_id,
            ),
        )

    def recent(self, user_id: int, days: int = 7) -> list[JournalEntry]:
        """The last days, oldest first."""
        rows = self.db.query(
            "SELECT id, created_at, direction, source, user_text, bot_text FROM translation_log "
            "WHERE user_id = ? AND created_at >= datetime('now', ?) ORDER BY id",
            (user_id, f"-{int(days)} days"),
        )
        return [JournalEntry(**dict(row)) for row in rows]

    def clear(self, user_id: int) -> int:
        return self.db.execute("DELETE FROM translation_log WHERE user_id = ?", (user_id,)).rowcount


class MetricsRepository:
    """Aggregated daily counters. Allowed metric names are an allow-list so
    nothing user-derived can ever become a metric key."""

    ALLOWED_PREFIXES = (
        "requests.",
        "source.",
        "provider_error.",
        "feedback.",
        "llm.calls",
        "speech.",
        "tts.",
        "tokens.",
        "rate_limited",
    )

    def __init__(self, db: Database):
        self.db = db

    def incr(self, name: str, elapsed_ms: int = 0, day: str | None = None) -> None:
        if not name.startswith(self.ALLOWED_PREFIXES):
            raise ValueError(f"metric name not allowed: {name}")
        self.db.execute(
            "INSERT INTO metrics_daily(day, name, count, total_ms) VALUES (?, ?, 1, ?) "
            "ON CONFLICT(day, name) DO UPDATE SET count = count + 1, total_ms = total_ms + ?",
            (day or today(), name, elapsed_ms, elapsed_ms),
        )

    def count(self, name: str, day: str | None = None) -> int:
        rows = self.db.query(
            "SELECT count FROM metrics_daily WHERE day = ? AND name = ?", (day or today(), name)
        )
        return rows[0]["count"] if rows else 0

    def total(self, name: str, day: str | None = None) -> int:
        """The sum of a counter that adds up amounts (milliseconds, seconds of speech)."""
        rows = self.db.query(
            "SELECT total_ms FROM metrics_daily WHERE day = ? AND name = ?", (day or today(), name)
        )
        return rows[0]["total_ms"] if rows else 0

    def summary(self, days: int = 7) -> list[dict]:
        since = (dt.datetime.now(dt.UTC).date() - dt.timedelta(days=days - 1)).isoformat()
        rows = self.db.query(
            "SELECT name, SUM(count) AS count, SUM(total_ms) AS total_ms FROM metrics_daily "
            "WHERE day >= ? GROUP BY name ORDER BY name",
            (since,),
        )
        return [dict(r) for r in rows]


class PrivacyRepository:
    def __init__(self, db: Database):
        self.db = db

    def delete_user(self, user_id: int) -> dict[str, int]:
        counts = {}
        for table, column in (
            ("correction_feedback", "user_id"),
            ("corrections", "user_id"),
            ("saved_words", "user_id"),
            ("cards", "user_id"),
            ("practice_log", "user_id"),
            ("bug_reports", "user_id"),
            ("translation_log", "user_id"),
            ("translation_journals", "user_id"),
            ("quiz_progress", "user_id"),
            ("quiz_rounds", "user_id"),
            ("activity_days", "user_id"),
            ("reminders", "user_id"),
            ("waiting_tasks", "user_id"),
            ("user_settings", "user_id"),
        ):
            rows = self.db.query(f"SELECT COUNT(*) AS n FROM {table} WHERE {column} = ?", (user_id,))
            counts[table] = rows[0]["n"]
        self.db.transaction(
            [
                ("DELETE FROM correction_feedback WHERE user_id = ?", (user_id,)),
                (
                    "DELETE FROM correction_feedback WHERE correction_id IN "
                    "(SELECT id FROM corrections WHERE user_id = ?)",
                    (user_id,),
                ),
                ("DELETE FROM corrections WHERE user_id = ?", (user_id,)),
                ("DELETE FROM saved_words WHERE user_id = ?", (user_id,)),
                ("DELETE FROM cards WHERE user_id = ?", (user_id,)),
                ("DELETE FROM practice_log WHERE user_id = ?", (user_id,)),
                ("DELETE FROM bug_reports WHERE user_id = ?", (user_id,)),
                ("DELETE FROM translation_log WHERE user_id = ?", (user_id,)),
                ("DELETE FROM translation_journals WHERE user_id = ?", (user_id,)),
                ("DELETE FROM quiz_progress WHERE user_id = ?", (user_id,)),
                ("DELETE FROM quiz_rounds WHERE user_id = ?", (user_id,)),
                ("DELETE FROM activity_days WHERE user_id = ?", (user_id,)),
                ("DELETE FROM reminders WHERE user_id = ?", (user_id,)),
                ("DELETE FROM waiting_tasks WHERE user_id = ?", (user_id,)),
                ("DELETE FROM user_settings WHERE user_id = ?", (user_id,)),
            ]
        )
        return counts

    def purge_older_than(self, days: int) -> int:
        cutoff = f"-{int(days)} days"
        journal_cutoff = f"-{min(int(days), TranslationJournalRepository.KEEP_DAYS)} days"
        before = self.db.query("SELECT COUNT(*) AS n FROM corrections")[0]["n"]
        self.db.transaction(
            [
                (
                    "DELETE FROM correction_feedback WHERE correction_id IN "
                    "(SELECT id FROM corrections WHERE created_at < datetime('now', ?))",
                    (cutoff,),
                ),
                ("DELETE FROM corrections WHERE created_at < datetime('now', ?)", (cutoff,)),
                ("DELETE FROM saved_words WHERE created_at < datetime('now', ?)", (cutoff,)),
                ("DELETE FROM metrics_daily WHERE day < date('now', ?)", (cutoff,)),
                ("DELETE FROM practice_log WHERE created_at < datetime('now', ?)", (cutoff,)),
                ("DELETE FROM bug_reports WHERE created_at < datetime('now', ?)", (cutoff,)),
                ("DELETE FROM translation_log WHERE created_at < datetime('now', ?)", (journal_cutoff,)),
                ("DELETE FROM cards WHERE updated_at < datetime('now', ?)", (cutoff,)),
                ("DELETE FROM quiz_progress WHERE last_at < datetime('now', ?)", (cutoff,)),
                ("DELETE FROM quiz_rounds WHERE created_at < datetime('now', ?)", (cutoff,)),
                ("DELETE FROM activity_days WHERE day < date('now', ?)", (cutoff,)),
                (
                    "DELETE FROM cards WHERE kind = 'mistake' "
                    "AND source_key NOT IN (SELECT id FROM corrections)",
                    (),
                ),
            ]
        )
        after = self.db.query("SELECT COUNT(*) AS n FROM corrections")[0]["n"]
        return before - after


class AnalyticsRepository:
    """Per-action product analytics without personal data.

    * user_key: salted SHA-256 of the Telegram ID (the salt lives only in this
      database), so behaviour can be followed over time (retention, funnels)
      without storing who the user is;
    * events and their fields are allow-listed; message text is never stored.
    """

    EVENTS = frozenset(
        {
            "start",
            "help",
            "translate",
            "say",
            "explain",
            "photo",
            "check",
            "letter",
            "speaking",
            "reading",
            "hearing",
            "listen",
            "exam",
            "feedback",
            "tts",
            "mistakes",
            "direction",
            "delete_data",
            "rate_limited",
            "review",
            "remember",
            "practice",
            "progress",
            "bug_report",
            "deck",
            "topics",
            "quiz",
            "remind",
        }
    )
    DETAILS = frozenset(
        {
            "auto",
            "word",
            "phrase",
            "dictionary",
            "error",
            "not_error",
            "style",
            "changed",
            "no_errors",
            "has_errors",
            "unavailable",
            "budget",
            "button",
            "command",
            "again",
            "hard",
            "good",
            "easy",
            "saved",
            "updated",
            "exists",
            "empty",
            "done",
            "reported",
            "commented",
            "skipped",
            "cancelled",
            "undo",
            "denied",
            "rules",
            "group",
            "start",
            "returning",
            "on",
            "off",
            "sent",
            "paused",
        }
    )

    def __init__(self, db: Database):
        self.db = db
        rows = db.query("SELECT value FROM meta WHERE key = 'analytics_salt'")
        if rows:
            self._salt = rows[0]["value"]
        else:
            self._salt = secrets.token_hex(16)
            db.execute("INSERT INTO meta(key, value) VALUES ('analytics_salt', ?)", (self._salt,))

    def user_key(self, user_id: int) -> str:
        return hashlib.sha256(f"{self._salt}:{user_id}".encode()).hexdigest()[:16]

    def track(
        self,
        user_id: int,
        event: str,
        *,
        source: str | None = None,
        direction: str | None = None,
        ok: bool | None = None,
        latency_ms: int | None = None,
        chars: int | None = None,
        detail: str | None = None,
    ) -> None:
        if event not in self.EVENTS:
            raise ValueError(f"event not allowed: {event}")
        if detail is not None and detail not in self.DETAILS:
            raise ValueError(f"detail not allowed: {detail}")
        self.db.execute(
            "INSERT INTO events(user_key, event, source, direction, ok, latency_ms, chars, detail) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                self.user_key(user_id),
                event,
                source,
                direction,
                None if ok is None else int(ok),
                latency_ms,
                chars,
                detail,
            ),
        )

    def delete_user(self, user_id: int) -> int:
        key = self.user_key(user_id)
        n = self.db.query("SELECT COUNT(*) AS n FROM events WHERE user_key = ?", (key,))[0]["n"]
        self.db.execute("DELETE FROM events WHERE user_key = ?", (key,))
        return n

    def purge_older_than(self, days: int) -> None:
        self.db.execute("DELETE FROM events WHERE ts < datetime('now', ?)", (f"-{int(days)} days",))

    # ------------------------------------------------------------- reports
    def report(self, days: int = 7) -> dict:
        since = f"-{int(days)} days"
        q = self.db.query
        users = q("SELECT COUNT(DISTINCT user_key) AS n FROM events WHERE ts >= datetime('now', ?)", (since,))
        new_users = q(
            "SELECT COUNT(*) AS n FROM (SELECT user_key, MIN(ts) AS first FROM events GROUP BY user_key) "
            "WHERE first >= datetime('now', ?)",
            (since,),
        )
        returning = q(
            "SELECT COUNT(*) AS n FROM (SELECT user_key FROM events WHERE ts >= datetime('now', ?) "
            "GROUP BY user_key HAVING COUNT(DISTINCT date(ts)) >= 2)",
            (since,),
        )
        daily = q(
            "SELECT date(ts) AS day, COUNT(DISTINCT user_key) AS users, COUNT(*) AS events FROM events "
            "WHERE ts >= datetime('now', ?) GROUP BY day ORDER BY day",
            (since,),
        )
        by_event = q(
            "SELECT event, COALESCE(detail, '') AS detail, COUNT(*) AS n, "
            "SUM(CASE WHEN ok = 0 THEN 1 ELSE 0 END) AS failed, CAST(AVG(latency_ms) AS INTEGER) AS avg_ms "
            "FROM events WHERE ts >= datetime('now', ?) GROUP BY event, detail ORDER BY n DESC",
            (since,),
        )
        sources = q(
            "SELECT source, COUNT(*) AS n FROM events WHERE event = 'translate' AND source IS NOT NULL "
            "AND ts >= datetime('now', ?) GROUP BY source ORDER BY n DESC",
            (since,),
        )
        feedback = q(
            "SELECT detail, COUNT(*) AS n FROM events WHERE event = 'feedback' "
            "AND ts >= datetime('now', ?) GROUP BY detail",
            (since,),
        )
        return {
            "days": days,
            "users": users[0]["n"],
            "new_users": new_users[0]["n"],
            "returning_users": returning[0]["n"],
            "daily": [dict(r) for r in daily],
            "by_event": [dict(r) for r in by_event],
            "sources": [dict(r) for r in sources],
            "feedback": {r["detail"]: r["n"] for r in feedback},
        }

    def export_rows(self, days: int = 30) -> list[dict]:
        rows = self.db.query(
            "SELECT ts, user_key, event, detail, source, direction, ok, latency_ms, chars FROM events "
            "WHERE ts >= datetime('now', ?) ORDER BY ts",
            (f"-{int(days)} days",),
        )
        return [dict(r) for r in rows]
