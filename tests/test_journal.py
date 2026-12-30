"""/journal: an admin's own translations, opt-in. Nobody else's text may get there."""

import sqlite3
from types import SimpleNamespace

import pytest

from bot.handlers import common, ingest, journal, translation
from bot.storage.database import Database
from bot.storage.repositories import PrivacyRepository, TranslationJournalRepository
from tests.conftest import FakeLLM, FakeMyMemory, make_context, make_update

ADMIN, SECOND, STRANGER = 999, 998, 5
PHRASE = "Мы долго гуляли в парке вчера."
ANSWER = "Ми довго гуляли в парку вчора."


@pytest.fixture
def svc(make_services):
    llm = FakeLLM(auto=f'{{"source": "ru", "translation": "{ANSWER}"}}', translate=ANSWER)
    return make_services(llm=llm, ANTHROPIC_API_KEY="k", ADMIN_IDS=f"{ADMIN},{SECOND}")


async def journal_command(svc, *args, user_id=ADMIN):
    update = make_update("/journal", user_id=user_id)
    await journal.cmd_journal(update, make_context(svc, args=list(args)))
    return "\n".join(message["text"] for message in update.effective_message.sent)


async def say(svc, text=PHRASE, user_id=ADMIN, change=None):
    update = make_update(text, user_id=user_id)
    if change:
        change(update)
    await translation.on_text(update, make_context(svc))
    return update


def rows(svc):
    return svc.db.query("SELECT * FROM translation_log ORDER BY id")


async def test_nothing_is_kept_until_it_is_switched_on(svc):
    await say(svc)
    assert rows(svc) == []
    assert "Увімкнути: /journal on" in await journal_command(svc)


async def test_a_translation_is_written_down_and_shown(svc):
    assert "30 днів" in await journal_command(svc, "on")
    await say(svc)
    (row,) = rows(svc)
    assert (row["user_text"], row["bot_text"], row["direction"], row["source"]) == (
        PHRASE, ANSWER, "ru-uk", "llm",
    )  # fmt: skip
    text = await journal_command(svc)
    assert f"<i>{PHRASE}</i>\n→ {ANSWER}" in text and "ru-uk · мовна модель" in text


async def test_a_word_from_the_dictionary_is_written_down_too(svc):
    await journal_command(svc, "on")
    await say(svc, "кіт")
    assert [(row["source"], row["bot_text"]) for row in rows(svc)] == [("dictionary", "кот")]


async def test_what_nothing_could_translate_is_written_down_without_an_answer(make_services):
    svc = make_services(ADMIN_IDS=ADMIN, mymemory=FakeMyMemory(fail=True))
    await journal_command(svc, "on")
    await say(svc, "зюзюкало <b>&")
    assert [(row["source"], row["bot_text"]) for row in rows(svc)] == [("", "")]
    text = await journal_command(svc)
    assert "не перекладено\n<i>зюзюкало &lt;b&gt;&amp;</i>" in text


@pytest.mark.parametrize("user_id", [STRANGER, SECOND])
async def test_only_the_person_who_switched_it_on(svc, user_id):
    await journal_command(svc, "on")
    await say(svc, user_id=user_id)
    assert rows(svc) == []


async def test_a_stranger_cannot_switch_it_on_or_read_it(svc):
    assert await journal_command(svc, "on", user_id=STRANGER) == journal.DENIED
    svc.journal.turn_on(STRANGER)  # even with a row left from the time as an admin
    await say(svc, user_id=STRANGER)
    assert rows(svc) == []
    assert await journal_command(svc, user_id=STRANGER) == journal.DENIED


async def test_another_admin_sees_only_the_own_journal(svc):
    await journal_command(svc, "on")
    await say(svc)
    assert PHRASE not in await journal_command(svc, user_id=SECOND)
    await journal_command(svc, "clear", user_id=SECOND)
    assert len(rows(svc)) == 1


def _in_a_group(update):
    update.effective_chat = SimpleNamespace(id=-100, type="supergroup")


def _forwarded(update):
    update.effective_message.forward_origin = SimpleNamespace(sender_user=None)


async def test_a_forwarded_message_is_not_written_down(svc):
    await journal_command(svc, "on")
    update = await say(svc, change=_forwarded)
    assert ANSWER in update.effective_message.sent[-1]["text"] and rows(svc) == []


async def test_a_group_is_not_written_down(svc):
    await journal_command(svc, "on")
    update = make_update(f"/tr {PHRASE}", user_id=ADMIN)
    _in_a_group(update)
    await translation.cmd_translate(update, make_context(svc))
    assert ANSWER in update.effective_message.sent[-1]["text"] and rows(svc) == []


async def test_a_reply_to_a_forwarded_message_is_not_written_down(svc):
    await journal_command(svc, "on")
    update = make_update("/tr", user_id=ADMIN)
    theirs = make_update(PHRASE).effective_message
    theirs.forward_origin = SimpleNamespace(sender_user=None)
    update.effective_message.reply_to_message = theirs
    await translation.cmd_translate(update, make_context(svc))
    assert ANSWER in update.effective_message.sent[-1]["text"] and rows(svc) == []


async def test_a_forward_translated_with_the_button_is_not_written_down(svc):
    await journal_command(svc, "on")
    update = make_update(callback="lsn:no", user_id=ADMIN)
    item = SimpleNamespace(text=PHRASE, photo=None, document=None)
    waiting = {ingest.FORWARD_KEY: {"at": float("inf"), "items": [item], "group": None}}
    await ingest.on_forward_callback(update, make_context(svc, user_data=waiting))
    assert ANSWER in update.effective_message.sent[-1]["text"] and rows(svc) == []


async def test_off_stops_and_clear_erases(svc):
    await journal_command(svc, "on")
    await say(svc)
    await journal_command(svc, "off")
    await say(svc)
    assert len(rows(svc)) == 1
    assert "Стерто записів: 1" in await journal_command(svc, "clear") and rows(svc) == []


async def test_a_broken_journal_does_not_break_the_translation(svc, monkeypatch):
    def fail(*_):
        raise sqlite3.OperationalError("disk I/O error")

    await journal_command(svc, "on")
    monkeypatch.setattr(svc.journal, "add", fail)
    update = await say(svc)
    assert ANSWER in update.effective_message.sent[-1]["text"]


async def test_the_long_journal_shows_the_newest(svc, monkeypatch):
    monkeypatch.setattr(journal, "SHOWN", 2)
    svc.journal.turn_on(ADMIN)
    for word in ("перше", "друге", "третє"):
        svc.journal.add(ADMIN, "uk-ru", "llm", word, "x")
    text = await journal_command(svc)
    assert "</b>: 3\nПоказую останні 2." in text and "перше" not in text and "третє" in text


@pytest.mark.parametrize(("days", "left"), [(180, ["new"]), (10, [])])
def test_entries_live_for_30_days_or_less(svc, days, left):
    for text, age in (("old", 31), ("new", 29)):
        svc.db.execute(
            "INSERT INTO translation_log(user_id, direction, user_text, created_at) "
            "VALUES (?, 'ru-uk', ?, datetime('now', ?))",
            (ADMIN, text, f"-{age} days"),
        )
    svc.privacy.purge_older_than(days)
    assert [row["user_text"] for row in rows(svc)] == left


async def test_delete_my_data_erases_the_journal_and_switches_it_off(svc):
    await journal_command(svc, "on")
    await say(svc)
    await common.on_delete_callback(make_update(callback="del:yes", user_id=ADMIN), make_context(svc))
    assert rows(svc) == [] and not svc.journal.is_on(ADMIN)


async def test_privacy_tells_about_it(svc):
    update = make_update("/privacy")
    await common.cmd_privacy(update, make_context(svc))
    assert "журнал перекладів" in update.effective_message.sent[-1]["text"]


def test_an_old_database_and_an_old_copy_get_the_tables(tmp_path):
    path = tmp_path / "bot.sqlite3"
    db = Database(path)
    db.execute("DROP TABLE translation_log")
    db.execute("DROP TABLE translation_journals")
    db.close()
    db = Database(path)
    journal_of = TranslationJournalRepository(db)
    journal_of.turn_on(1)
    journal_of.add(1, "ru-uk", "llm", "а", "б")
    assert len(journal_of.recent(1)) == 1
    assert PrivacyRepository(db).delete_user(1)["translation_log"] == 1
    db.close()
