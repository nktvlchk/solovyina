"""Daily copies of the database and going back to one of them."""

import sqlite3
from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from bot.handlers import common
from bot.storage import backup
from bot.storage.database import Database
from tests.conftest import make_context, make_update

DAY = date(2026, 12, 23)


def _db(tmp_path) -> Database:
    db = Database(tmp_path / "bot.sqlite3")
    _add_user(db, 5)
    return db


def _add_user(db, user) -> None:
    db.execute("INSERT INTO user_settings(user_id, direction) VALUES (?, ?)", (user, "auto"))


def _users(path) -> set[int]:
    conn = sqlite3.connect(path)
    try:
        return {row[0] for row in conn.execute("SELECT user_id FROM user_settings")}
    finally:
        conn.close()


def test_one_checked_copy_a_day_and_a_week_of_them(tmp_path):
    db = _db(tmp_path)
    for n in range(10):
        assert backup.make_copy(db, DAY + timedelta(days=n)) is not None
        assert backup.make_copy(db, DAY + timedelta(days=n)) is None  # once a day
    names = [path.name for path in backup.copies(db.path)]
    assert names[0] == "bot-2026-12-26.sqlite3" and names[-1] == "bot-2027-01-01.sqlite3"
    assert len(names) == 7
    assert _users(backup.copies(db.path)[-1]) == {5}  # with what is still in the write-ahead log
    assert not list((tmp_path / "backups").glob("*.tmp"))


def test_a_broken_copy_never_takes_the_place_of_a_good_one(tmp_path, monkeypatch):
    db = _db(tmp_path)
    backup.make_copy(db, DAY)
    monkeypatch.setattr(db, "copy_to", lambda path: path.write_bytes(b"not a database" * 100))
    with pytest.raises(backup.BadCopy):
        backup.make_copy(db, DAY + timedelta(days=30))
    assert [path.name for path in backup.copies(db.path)] == ["bot-2026-12-23.sqlite3"]


def test_going_back_to_a_copy(tmp_path):
    db = _db(tmp_path)
    copy = backup.make_copy(db, DAY)
    _add_user(db, 6)
    db.close()
    (tmp_path / backup.RESTORE_NAME).write_bytes(copy.read_bytes())
    assert backup.apply_pending_restore(db.path, DAY)
    restored = Database(db.path)
    assert {row["user_id"] for row in restored.query("SELECT user_id FROM user_settings")} == {5}
    restored.close()
    assert _users(tmp_path / "backups" / "before-restore-2026-12-23.sqlite3") == {5, 6}
    assert not backup.apply_pending_restore(db.path, DAY)  # only once


def test_a_damaged_database_is_replaced_and_a_wrong_file_is_not_used(tmp_path):
    db = _db(tmp_path)
    copy = backup.make_copy(db, DAY).read_bytes()
    db.close()
    path = tmp_path / "bot.sqlite3"
    (tmp_path / backup.RESTORE_NAME).write_bytes(b"something else")
    assert not backup.apply_pending_restore(path, DAY)
    assert _users(path) == {5} and (tmp_path / "restore.broken").exists()
    path.write_bytes(b"damaged" * 1000)
    (tmp_path / backup.RESTORE_NAME).write_bytes(copy)
    assert backup.apply_pending_restore(path, DAY)
    assert _users(path) == {5}


async def test_delete_my_data_reaches_the_copies(make_services, tmp_path):
    svc = make_services(DATABASE_PATH=str(tmp_path / "bot.sqlite3"))
    for user in (5, 6):
        _add_user(svc.db, user)
        svc.analytics.track(user, "start")
    copy = backup.make_copy(svc.db, DAY)
    broken = copy.with_name("bot-2026-12-22.sqlite3")
    broken.write_bytes(b"damaged" * 1000)

    async def nothing(*_args, **_kwargs):
        return None

    update = make_update("", user_id=5)
    update.callback_query = SimpleNamespace(data="del:yes", answer=nothing, edit_message_text=nothing)
    await common.on_delete_callback(update, make_context(svc))
    assert _users(copy) == {6}
    assert not broken.exists()  # it cannot be cleaned, so it is not kept
    conn = sqlite3.connect(copy)
    assert conn.execute("SELECT COUNT(DISTINCT user_key) FROM events").fetchone()[0] == 1
    conn.close()
