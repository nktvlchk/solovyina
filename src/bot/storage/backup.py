"""Daily copies of the database, on the same volume as the database itself.

They save the data from a broken file or a bad release; `offsite.py` sends them
to a bucket too, against the loss of the whole volume. A copy is written under
a temporary name, checked, and only then gets its place, so a broken copy never
pushes out a good one.

To restore one, copy it to `restore.sqlite3` next to the database and restart
the bot (see DEPLOY_GUIDE.md): `apply_pending_restore` puts it in place before
the database is opened and keeps the replaced one among the copies.
"""

from __future__ import annotations

import logging
import re
import sqlite3
from datetime import date, timedelta
from pathlib import Path

from bot.storage.database import Database

logger = logging.getLogger(__name__)

KEEP_DAYS = 7
RESTORE_NAME = "restore.sqlite3"
_NAME = re.compile(r"^(?:bot|before-restore)-(\d{4}-\d{2}-\d{2})\.sqlite3$")


class BadCopy(Exception):
    """The file is not a usable copy of the bot's database."""


def copy_name(day: date) -> str:
    return f"bot-{day.isoformat()}.sqlite3"


def is_copy(name: str) -> bool:
    return bool(_NAME.match(name))


def is_old(name: str, today: date) -> bool:
    """Whether a copy with this name has served its week."""
    match = _NAME.match(name)
    return bool(match) and match.group(1) <= (today - timedelta(days=KEEP_DAYS)).isoformat()


def _folder(db_path: str | Path) -> Path:
    return Path(db_path).parent / "backups"


def copies(db_path: str | Path) -> list[Path]:
    """The copies there are, oldest first."""
    folder = _folder(db_path)
    if str(db_path) == ":memory:" or not folder.is_dir():
        return []
    return sorted(
        (path for path in folder.iterdir() if _NAME.match(path.name)),
        key=lambda path: (_NAME.match(path.name).group(1), path.name),
    )


def check_copy(path: Path) -> None:
    """Raises BadCopy unless SQLite finds the file sound and it is the bot's database."""
    try:
        conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
        try:
            sound = conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        finally:
            conn.close()
    except sqlite3.Error as exc:
        raise BadCopy(type(exc).__name__) from None
    if not sound or not {"meta", "cards", "quiz_progress"} <= tables:
        raise BadCopy("integrity")


def make_copy(db: Database, today: date) -> Path | None:
    """Today's copy, if there is none yet; copies older than a week are deleted."""
    if db.path == ":memory:":
        return None
    folder = _folder(db.path)
    target = folder / copy_name(today)
    if target.exists():
        return None
    folder.mkdir(parents=True, exist_ok=True)
    draft = folder / "new.tmp"
    draft.unlink(missing_ok=True)
    try:
        db.copy_to(draft)
        check_copy(draft)
        draft.replace(target)
    finally:
        draft.unlink(missing_ok=True)
    for path in copies(db.path):
        if is_old(path.name, today):
            path.unlink()
    return target


def clean_copy(path: Path, delete) -> bool:
    """Delete one user's rows from a copy. `delete` gets an open Database.

    A copy that cannot be changed is removed: the user's request comes first."""
    copy = None
    try:
        copy = Database(path)
        delete(copy)
        copy.execute("VACUUM")  # a deleted row stays in the file until then
        copy.execute("PRAGMA journal_mode = DELETE")  # one file again
        return True
    except sqlite3.Error as exc:
        logger.warning("a database copy was removed: %s", type(exc).__name__)
        if copy is not None:
            copy.close()
            copy = None
        path.unlink(missing_ok=True)
        return False
    finally:
        if copy is not None:
            copy.close()


def forget_user(db_path: str | Path, delete) -> None:
    """Delete one user's rows from every copy on the volume."""
    for path in copies(db_path):
        clean_copy(path, delete)


def apply_pending_restore(db_path: str | Path, today: date) -> bool:
    """Swap in `restore.sqlite3` if somebody has put it next to the database."""
    if str(db_path) == ":memory:":
        return False
    current = Path(db_path)
    wanted = current.parent / RESTORE_NAME
    if not wanted.is_file():
        return False
    try:
        check_copy(wanted)
    except BadCopy as exc:
        logger.error("restore skipped, the file is not usable: %s", exc)
        wanted.replace(wanted.with_suffix(".broken"))
        return False
    if current.exists():
        folder = _folder(current)
        folder.mkdir(parents=True, exist_ok=True)
        try:
            # Closing the last connection moves the write-ahead log into the file.
            conn = sqlite3.connect(current)
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            conn.close()
        except sqlite3.Error:
            pass  # a damaged database is the usual reason to restore
        current.replace(folder / f"before-restore-{today.isoformat()}.sqlite3")
    for suffix in ("-wal", "-shm"):
        Path(f"{current}{suffix}").unlink(missing_ok=True)
    wanted.replace(current)
    logger.warning("the database was restored from %s", RESTORE_NAME)
    return True
