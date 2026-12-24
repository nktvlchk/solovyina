"""📰 Читання B2: the texts, the way through a part, the check at the end."""

import re

import pytest

from bot.handlers import exam
from bot.handlers import reading as rh
from bot.services.exam_tasks import is_done
from bot.services.reading import (
    PARTS,
    TASKS,
    next_task,
    read_answers,
    tasks_of,
)
from bot.services.reading_texts import ARTICLES, CHOICES, HEADINGS
from tests.conftest import make_context, make_update


def buttons(markup):
    return [(button.text, button.callback_data) for row in markup.inline_keyboard for button in row]


def right_letters(task):
    return "".join("abcdefghij"[question.right] for question in task.questions)


# ------------------------------------------------------------------- the texts


def test_every_part_has_the_shape_of_the_test():
    assert {part: len(tasks_of(part)) for part in PARTS} == {"1": 3, "2": 3, "3": 3}
    for task in TASKS.values():
        assert len(task.questions) == 5
        size = 10 if task.part.id == "1" else 3
        for question in task.questions:
            assert len(question.options) == len(set(question.options)) == size
        assert bool(task.article) == (task.part.id == "3")


def test_every_heading_of_the_first_part_is_right_only_once():
    for task in tasks_of("1"):
        assert len({question.right for question in task.questions}) == 5


def test_the_right_answers_are_not_always_in_one_place():
    for task in [*tasks_of("2"), *tasks_of("3")]:
        assert {question.right for question in task.questions} == {0, 1, 2}


def test_the_texts_are_ukrainian_and_of_exam_length():
    for task in TASKS.values():
        words = [len(question.text.split()) for question in task.questions]
        if task.article:
            assert 280 <= len(" ".join(task.article).split()) <= 420
        else:
            assert all(75 <= count <= 120 for count in words)
        whole = " ".join([*task.article, *(q.text + q.reason + " ".join(q.options) for q in task.questions)])
        assert not set(whole.lower()) & set("ыэёъ")
        assert "+" not in whole and "  " not in whole


def _quotes(reason):
    return [quote.strip("… .?") for quote in re.findall("«(.+?)»", reason)]


def test_a_reason_quotes_the_text_word_for_word():
    checked = 0
    rows = [(reason, text) for passages, _ in HEADINGS.values() for _, reason, text in passages]
    rows += [(reason, text) for passages in CHOICES.values() for text, _, reason in passages]
    rows += [
        (reason, " ".join(article)) for _, article, questions in ARTICLES.values() for *_, reason in questions
    ]
    for reason, text in rows:
        for quote in _quotes(reason):
            assert quote in text, quote
            checked += 1
    assert checked > 20


def test_a_part_fits_into_telegram_messages():
    for task in TASKS.values():
        assert len(rh.format_article(task)) <= 4096
        for number in range(5):
            assert len(rh.format_question(task, "a" * number)) <= 4096
            for _, data in buttons(rh.question_keyboard(task, "a" * number, "67612345")):
                assert len(data.encode()) <= 64
        worst = [(question.right + 1) % 3 for question in task.questions]
        assert len(rh.format_result(task, worst, 12)) <= 4096


# ----------------------------------------------------------------- the choices


def test_answers_from_a_button_are_checked():
    task = TASKS["2-1"]
    assert read_answers(task, "") == [] and read_answers(task, "abc") == [0, 1, 2]
    for wrong in ("d", "abcabc", "az", "A"):
        assert read_answers(task, wrong) is None


def test_the_next_task_is_a_new_one_while_there_are_any():
    stats = {}
    first = next_task("2", stats)
    assert first.id == "2-1" and next_task("2", stats, "2-1").id == "2-2"
    for task_id in ("2-1", "2-2"):
        stats |= {TASKS[task_id].key(number): object() for number in range(5)}
    assert is_done(TASKS["2-1"], stats) and next_task("2", stats, "2-2").id == "2-3"
    stats |= {TASKS["2-3"].key(number): object() for number in range(5)}
    assert next_task("2", stats, "2-3").id == "2-1" and next_task("2", stats, "2-1").id == "2-2"


# -------------------------------------------------------------------- the flow


@pytest.fixture
def ctx(make_services):
    return make_context(make_services())


async def press(ctx, data):
    update = make_update(callback=data)
    await rh.on_reading_callback(update, ctx)
    return update


async def solve(ctx, part, letters):
    """Opens a part and answers it; returns the update with the result."""
    update = await press(ctx, f"rd:p:{part}")
    markup = update.effective_message.sent[-1]["reply_markup"]
    for number in range(1, 6):
        data = next(data for _, data in buttons(markup) if f":{letters[:number]}:" in data)
        update = await press(ctx, data)
        markup = update.callback_query.markup
    return update


async def test_a_part_from_the_menu_to_the_result(ctx):
    menu = make_update("/read")
    await rh.cmd_read(menu, ctx)
    assert buttons(menu.effective_message.sent[0]["reply_markup"])[0] == ("🏷 1. Заголовки · 0/3", "rd:p:1")
    task = TASKS["1-1"]
    letters = right_letters(task)
    wrong = letters[:-1] + next(letter for letter in "abcdefghij" if letter not in letters)
    result = await solve(ctx, "1", wrong)
    text = result.callback_query.edited_text[-1]
    assert text.startswith("📰 <b>Частина 1: 4 з 5</b>\nНа іспиті це 12 балів із 15.")
    assert text.count("✅") == 4 and "Ваша відповідь:" in text and "Ваш час: 1 хв" in text
    assert [name for name, _ in buttons(result.callback_query.markup)] == [
        "🔎 Текст 5",
        "🔁 Ще варіант",
        "▶️ Частина 2",
        "📰 Усі частини",
    ]
    passage = await press(ctx, "rd:v:1-1:5")
    assert task.questions[4].text[:40] in passage.effective_message.sent[0]["text"]
    menu = await press(ctx, "rd:n")
    assert buttons(menu.effective_message.sent[0]["reply_markup"])[0][0] == "🏷 1. Заголовки · 1/3"


async def test_nothing_is_said_before_the_last_question(ctx):
    update = await press(ctx, "rd:q:2-1:b:67612345")
    text = update.callback_query.edited_text[-1]
    assert "2 з 5" in text and "✅" not in text and "❌" not in text
    assert ("⬅️ Попереднє", "rd:q:2-1::67612345") in buttons(update.callback_query.markup)


async def test_used_headings_are_marked(ctx):
    update = await press(ctx, "rd:q:1-2:c:67612345")
    lines = update.callback_query.edited_text[-1].split("\n")
    assert next(line for line in lines if "вже обрано" in line).startswith("<b>c</b>")


async def test_the_article_stays_above_its_questions(ctx):
    update = await press(ctx, "rd:p:3")
    sent = [message["text"] for message in update.effective_message.sent]
    assert "Повільні подорожі" in sent[1] and "Люди, які подорожують повільно, …" in sent[2]
    result = await solve(ctx, "3", right_letters(TASKS["3-1"]))
    assert "5 з 5" in result.callback_query.edited_text[-1]
    assert [name for name, _ in buttons(result.callback_query.markup)] == ["🔁 Ще варіант", "📰 Усі частини"]


async def test_a_result_is_counted_once(ctx):
    svc = ctx.application.bot_data["services"]
    letters = right_letters(TASKS["2-1"])
    for _ in range(2):  # a double tap on the last answer
        await press(ctx, f"rd:q:2-1:{letters}:67612345")
    assert svc.practice.week(1) == (5, 5)
    await press(ctx, f"rd:q:2-1:{letters}:67612399")  # another attempt
    assert svc.practice.week(1) == (10, 10)


async def test_a_restart_in_the_middle_loses_nothing(ctx, make_services):
    fresh = make_context(make_services())  # nothing in memory
    update = await press(fresh, f"rd:q:2-1:{right_letters(TASKS['2-1'])}:zzz")
    text = update.callback_query.edited_text[-1]
    assert "5 з 5" in text and "Ваш час" not in text  # the time is unknown, the rest is there


@pytest.mark.parametrize("data", ["rd:q:9-9:a:1", "rd:q:2-1:z:1", "rd:v:2-1:9", "rd:p:7", "rd:x"])
async def test_a_broken_button_opens_the_menu(ctx, data):
    update = await press(ctx, data)
    assert update.callback_query.edited_text[-1] == rh.MENU


async def test_reading_comes_first_on_the_exam_page(ctx):
    update = make_update("/exam", user_id=9)
    await exam.cmd_exam(update, ctx)
    sent = update.effective_message.sent[-1]
    assert buttons(sent["reply_markup"])[0] == ("📰 Читання", "rd:m") and "Читання" in sent["text"]
