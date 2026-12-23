"""«Мої слова» and «Мої помилки»: the personal deck, practised in 📚 Слова and 🧠 Граматика."""

import random

import pytest

from bot.handlers import common, remember, topics
from bot.handlers import translation as th
from bot.models.correction import Verdict
from bot.services.review import ASK_MEAN, ASK_SAY
from bot.services.topics import (
    BUTTON_LIMIT,
    OWN_MISTAKES,
    OWN_WORDS,
    RuleItem,
    Scope,
    VocabItem,
    make_question,
    personal_items,
)
from tests.conftest import make_context, make_update
from tests.test_progress import confirm


@pytest.fixture(autouse=True)
def _fixed_rng(monkeypatch):
    monkeypatch.setattr(topics, "make_rng", lambda: random.Random(7))


def _labels(sent):
    return [button.text for row in sent["reply_markup"].inline_keyboard for button in row]


async def _tap(ctx, data, user_id=1):
    update = make_update(callback=data, user_id=user_id)
    await topics.on_topics_callback(update, ctx)
    return update


def test_save_word_dedupes(make_services):
    svc = make_services()
    assert svc.cards.save_word(1, ASK_MEAN, "кіт", "кот") == "saved"
    assert svc.cards.save_word(1, ASK_MEAN, "кіт", "кот") == "exists"
    assert svc.cards.save_word(1, ASK_MEAN, "Кіт", "котик") == "updated"
    assert svc.cards.save_word(1, ASK_SAY, "кіт", "кіт") == "rejected"
    assert [card.back for card in svc.cards.deck(1)] == ["котик"]
    assert svc.cards.deck(2) == []


def test_cards_become_items_whichever_side_is_ukrainian(make_services):
    svc = make_services()
    svc.cards.save_word(1, ASK_SAY, "отпроситься с работы", "відпроситися з роботи")
    svc.cards.save_word(1, ASK_MEAN, "кіт", "кот")
    svc.cards.save_word(1, ASK_MEAN, "шия", "частина тіла між головою та тулубом", "Болить шия.")
    confirm(svc, "в магазин", "у магазин", "grammar")
    svc.cards.sync_mistakes(1)
    say, mean, definition, mistake = personal_items(svc.cards.deck(1), {4: "граматика"})
    assert (say.word, say.note, say.translated) == ("відпроситися з роботи", "отпроситься с работы", True)
    assert (mean.word, mean.note, mean.translated) == ("кіт", "кот", True)
    assert definition.translated is False and definition.example == "Болить шия."
    assert isinstance(mistake, RuleItem) and mistake.title == "Граматика"
    assert (mistake.wrong, mistake.right) == ("в магазин", "у магазин")
    assert mistake.section == OWN_MISTAKES and say.section == OWN_WORDS


def test_one_saved_word_is_enough_for_a_question():
    item = VocabItem("k", "Мої слова", "кіт", "кот", own=True, translated=True)
    for seed in range(20):
        question = make_question(item, [item], random.Random(seed))
        assert len(question.options) == 4 and len(set(question.options)) == 4
        assert question.options[question.correct] in ("кіт", "кот")


def test_wrong_options_look_like_the_right_one():
    phrase = VocabItem("p", "Мої слова", "мені треба йти", "мне нужно идти", own=True, translated=True)
    classmate = VocabItem("c", "медицина", "шия", "частина тіла")
    marked = VocabItem("m", "медицина", "лі́кар", "людина, яка лікує")
    for seed in range(30):
        question = make_question(phrase, [phrase, classmate, marked], random.Random(seed))
        assert all(len(option.split()) >= 2 for option in question.options)
        # Ukrainian definitions never mix with Russian translations, and the
        # stress mark of the class deck gives nothing away.
        assert not {"частина тіла", "людина, яка лікує"} & set(question.options)
        assert not any("\u0301" in option for option in question.options)
    word = VocabItem("w", "Мої слова", "кіт", "кот", own=True, translated=True)
    for seed in range(30):
        question = make_question(word, [word, phrase, classmate, marked], random.Random(seed))
        assert all(len(option.split()) == 1 for option in question.options)


def test_the_class_quiz_never_shows_someones_own_words():
    own = VocabItem("o", "Мої слова", "таємниця", "секрет", own=True, translated=True)
    pool = [VocabItem(str(n), "тіло", f"слово{n}", f"значення {n}") for n in range(3)]
    for seed in range(20):
        question = make_question(pool[0], [own, *pool], random.Random(seed))
        assert "таємниця" not in question.options and "секрет" not in question.options


def test_long_options_are_listed_in_the_text():
    long = "перепрошую, я сьогодні трохи запізнюся на роботу"
    item = VocabItem("k", "Мої слова", long, "извините, я опоздаю", own=True, translated=True)
    questions = [make_question(item, [item], random.Random(seed)) for seed in range(10)]
    by_word = [question for question in questions if long in question.options]
    assert by_word and len(long) > BUTTON_LIMIT
    assert all(question.buttons == ("А", "Б", "В", "Г") and long in question.prompt for question in by_word)


async def test_new_user_sees_how_topics_fill_up(make_services):
    said = {}
    for text in ("/topics", "📚 Слова", "🧠 Граматика"):
        update = make_update(text, user_id=5)
        ctx = make_context(make_services())
        await (topics.cmd_topics if text == "/topics" else th.on_text)(update, ctx)
        said[text] = update.effective_message.sent[-1]["text"]
    assert "Запам'ятати" in said["/topics"] and "Це помилка" in said["/topics"]
    assert "Запам'ятати" in said["📚 Слова"] and "Це помилка" not in said["📚 Слова"]
    assert "Це помилка" in said["🧠 Граматика"] and "Запам'ятати" not in said["🧠 Граматика"]


async def test_saved_word_is_practised_by_anyone(make_services):
    svc = make_services()
    ctx = make_context(svc)
    saved = make_update("/remember кіт", user_id=5)
    await remember.cmd_remember(saved, ctx)
    assert "Мої слова" in saved.effective_message.sent[-1]["text"]
    menu = make_update("/topics", user_id=5)
    await topics.cmd_topics(menu, ctx)
    assert _labels(menu.effective_message.sent[-1]) == ["📚 Слова · 0/1"]
    page = make_update("/words", user_id=5)
    await topics.cmd_words(page, ctx)
    assert _labels(page.effective_message.sent[-1]) == ["📌 Мої слова · 0/1"]
    svc.db.execute("UPDATE cards SET updated_at = datetime('now', '-170 days')")
    await _tap(ctx, f"tq:o:{Scope(OWN_WORDS).id}", user_id=5)
    session = ctx.user_data[topics.SESSION]
    question = session["questions"][0]
    done = await _tap(ctx, f"tq:a:{session['id']}:0:{question.correct}", user_id=5)
    assert "Тему пройдено" in done.effective_message.sent[-1]["text"]
    assert svc.practice.week(5) == (1, 1)
    # Practising a word keeps it: retention counts from the last answer.
    svc.privacy.purge_older_than(160)
    assert len(svc.cards.deck(5)) == 1


async def test_confirmed_mistake_can_be_read_and_practised(make_services):
    svc = make_services()
    confirm(svc, "в магазин", "у магазин", "grammar")
    ctx = make_context(svc)
    page = await _tap(ctx, f"tq:o:{Scope(OWN_MISTAKES).id}")
    assert "Мої помилки" in page.callback_query.edited_text[-1]
    read = await _tap(ctx, f"tq:k:{Scope(OWN_MISTAKES).id}:0")
    text = read.callback_query.edited_text[-1]
    assert "❌ в магазин" in text and "✅ у магазин" in text and "пояснення" in text
    await _tap(ctx, f"tq:p:{Scope(OWN_MISTAKES).id}")
    question = ctx.user_data[topics.SESSION]["questions"][0]
    assert question.options[question.correct] == "у магазин"


async def test_a_mistake_taken_back_leaves_the_topic(make_services):
    svc = make_services()
    confirm(svc, "в магазин", "у магазин", "grammar")
    assert len(topics.own_items(svc, 1)) == 1
    correction = svc.corrections.confirmed_for_user(1)[0]
    svc.corrections.set_verdict(correction.id, 1, Verdict.NOT_ERROR)
    assert topics.own_items(svc, 1) == []


async def test_nobody_sees_another_users_words(make_services):
    svc = make_services()
    svc.cards.save_word(1, ASK_MEAN, "кіт", "кот")
    ctx = make_context(svc)
    stranger = await _tap(ctx, f"tq:o:{Scope(OWN_WORDS).id}", user_id=2)
    assert topics.SESSION not in ctx.user_data
    assert "кіт" not in str(stranger.callback_query.edited_text)


async def test_cards_saved_for_review_are_still_there(make_services):
    """A row written by the version with /review: schedule columns filled in."""
    svc = make_services()
    svc.db.execute(
        "INSERT INTO cards(user_id, kind, source_key, ask, front, back, ease, interval_days, reps, due_at) "
        "VALUES (1, 'word', 'кіт', 'mean', 'кіт', 'кот', 2.65, 15, 3, '2027-01-04 10:00:00')"
    )
    assert [item.word for item in topics.own_items(svc, 1)] == ["кіт"]


async def test_remember_button_saves_once_and_keeps_text_out_of_analytics(make_services):
    svc = make_services()
    update = make_update("кіт")
    await th.on_text(update, make_context(svc))
    buttons = update.effective_message.sent[-1]["reply_markup"].inline_keyboard[0]
    assert buttons[0].callback_data.startswith("tts:")
    button = next(button for button in buttons if button.callback_data.startswith("mem:"))
    press = make_update(callback=button.callback_data)
    await remember.on_remember_callback(press, make_context(svc))
    assert "Додано" in press.callback_query.answers[-1]
    again = make_update(callback=button.callback_data)
    await remember.on_remember_callback(again, make_context(svc))
    assert "Вже є" in again.callback_query.answers[-1]
    card = svc.cards.deck(1)[0]
    assert card.front == "кіт" and card.back == "кот" and card.ask == ASK_MEAN
    assert len(svc.cards.deck(1)) == 1
    assert "кіт" not in str(svc.analytics.export_rows())


async def test_remember_button_of_the_keyboard(make_services):
    svc = make_services()
    ctx = make_context(svc)
    await th.on_text(make_update("📌 Запам'ятати"), ctx)
    await th.on_text(make_update("мрія"), ctx)
    assert [card.front for card in svc.cards.deck(1)] == ["мрія"]


async def test_own_text_is_escaped(make_services):
    svc = make_services()
    svc.cards.save_word(1, ASK_SAY, "<b>", "кіт")
    confirm(svc, "<i>", "<u>", "grammar")
    ctx = make_context(svc)
    read = await _tap(ctx, f"tq:k:{Scope(OWN_MISTAKES).id}:0")
    assert "&lt;i&gt;" in read.callback_query.edited_text[-1]
    await _tap(ctx, f"tq:p:{Scope().id}")
    for question in ctx.user_data[topics.SESSION]["questions"]:
        html = question.prompt + question.answer + question.explanation
        assert "<u>" not in html and "<b><b>" not in html and "<i><b>" not in html


async def test_delete_and_retention_cover_cards(make_services):
    svc = make_services()
    svc.cards.save_word(1, ASK_MEAN, "кіт", "кот")
    svc.cards.save_word(2, ASK_MEAN, "пес", "собака")
    await common.on_delete_callback(make_update(callback="del:yes", user_id=1), make_context(svc))
    assert svc.cards.deck(1) == [] and len(svc.cards.deck(2)) == 1

    svc.cards.save_word(1, ASK_MEAN, "кіт", "кот")
    svc.db.execute("UPDATE cards SET updated_at = datetime('now', '-400 days') WHERE front = 'кіт'")
    svc.cards.save_word(1, ASK_SAY, "дом", "дім")
    svc.db.execute(
        "INSERT INTO cards(user_id, kind, source_key, ask, front, back) "
        "VALUES (1, 'mistake', 'gone', 'fix', 'старий фрагмент', 'новий')"
    )
    svc.privacy.purge_older_than(180)
    fronts = {row["front"] for row in svc.db.query("SELECT front FROM cards")}
    assert fronts == {"дом", "пес"}
