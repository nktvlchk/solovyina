"""🎓 Письмо B2: tasks, grading rules that do not depend on the model, and the flow."""

import json
import random
import time

import pytest

from bot.handlers import letters as lh
from bot.handlers import modes
from bot.handlers import translation as th
from bot.models.correction import ParseError
from bot.services.letters import (
    FORM,
    PARTS,
    TASKS,
    count_words,
    coverage_grade,
    form_grade,
    looks_like_letter,
    next_task,
    parse_letter_review,
    tasks_of,
)
from tests.conftest import FakeLLM, make_context, make_update

FORMAL = TASKS["1-1"]
MESSAGE = TASKS["3-1"]
LETTER = (
    "Шановна пані Олено! " + "Ми хочемо замовити курс для десяти працівників. " * 12 + "З повагою, Нікіта"
)


def answer(task=FORMAL, statuses=("full", "full", "full"), form="AAAAA", grade="A", accuracy="B", **extra):
    data = {
        "points": [{"status": status, "comment": "є дати"} for status in statuses],
        "task": {"grade": grade, "comment": "Лист зрозумілий."},
        "accuracy": {"grade": accuracy, "comment": "Кілька помилок."},
        "advice": ["Додайте ціну: «Яка вартість курсу?»"],
        "corrected_text": LETTER.replace("Ми хочемо", "Ми хотіли б", 1),
        "corrections": [
            {
                "original": "Ми хочемо",
                "replacement": "Ми хотіли б",
                "type": "style",
                "severity": "suggestion",
                "explanation": "Так ввічливіше.",
                "confidence": 0.7,
            },
            {
                "original": "замовити курс",
                "replacement": "замовити курси",
                "type": "grammar",
                "severity": "error",
                "explanation": "Тут потрібна множина.",
                "confidence": 0.9,
            },
        ],
    }
    if task.part.has_form:
        data["form"] = {
            name: {"grade": letter, "comment": ""} for name, letter in zip(FORM, form, strict=True)
        }
    return json.dumps(data | extra, ensure_ascii=False)


def labels(markup):
    return [button.text for row in markup.inline_keyboard for button in row]


def test_every_part_has_tasks_with_points_and_short_callback_data():
    assert {part: len(tasks_of(part)) for part in PARTS} == {"1": 10, "2": 10, "3": 8}
    assert all(len(task.points) == 3 for task in tasks_of("1"))
    for task in TASKS.values():
        assert task.points and len(f"lt:p:{task.part.id}:{task.id}".encode()) <= 64
        assert not set(task.text.lower()) & set("ыэёъ")


def test_another_task_is_never_the_same_one():
    assert all(next_task("1", random.Random(n), "1-3").id != "1-3" for n in range(40))


def test_words_are_counted_without_punctuation():
    assert count_words("Добрий день — це я, Нікіта! 25 грудня п'ятниця…") == 8


@pytest.mark.parametrize(
    ("statuses", "best"),
    [
        (["full", "full", "full"], "A"),
        (["full", "full", "none"], "B"),
        (["brief", "brief", "brief"], "B"),
        (["full", "none", "none"], "C"),
        (["brief", "brief", "none"], "C"),
        (["none", "none", "none"], "D"),
    ],
)
def test_covered_points_limit_the_first_grade(statuses, best):
    assert coverage_grade(statuses) == best


@pytest.mark.parametrize(
    ("grades", "result"), [("AAAAA", "A"), ("AAAAB", "B"), ("ABBCC", "B"), ("ABCCC", "C"), ("AAAAD", "D")]
)
def test_the_second_grade_follows_from_its_parts(grades, result):
    assert form_grade(list(grades)) == result


def test_the_code_lowers_a_grade_the_text_does_not_deserve():
    short = "Шановна пані Олено! Ми хочемо замовити курс для десяти працівників."
    review = parse_letter_review(answer(statuses=("full", "none", "none")), FORMAL, short)
    assert review.task.grade == "C"  # the model said A
    assert review.form_parts["layout"].grade == "B" and review.form.grade == "B"  # under 80 words
    assert review.words == 10


def test_a_message_has_no_second_criterion():
    review = parse_letter_review(answer(MESSAGE, statuses=("full", "brief")), MESSAGE, LETTER)
    assert review.form is None and review.task.grade == "B"
    text = lh.format_review(MESSAGE, review)
    assert "2. Правильність: B" in text and "Побудова" not in text


@pytest.mark.parametrize(
    "broken",
    [
        "не JSON",
        answer(statuses=("full", "full")),
        answer(statuses=("full", "full", "maybe")),
        answer(grade="B+"),
        answer().replace('"layout"', '"other"'),
    ],
)
def test_an_answer_that_does_not_fit_the_task_is_refused(broken):
    with pytest.raises(ParseError):
        parse_letter_review(broken, FORMAL, LETTER)


def test_the_heading_of_the_advice_fits_the_grades():
    best = lh.format_review(FORMAL, parse_letter_review(answer(accuracy="A"), FORMAL, LETTER))
    usual = lh.format_review(FORMAL, parse_letter_review(answer(), FORMAL, LETTER))
    assert "Що ще можна покращити" in best and "Що підніме оцінку" not in best
    assert "Що підніме оцінку" in usual


async def test_from_the_exam_page_to_the_review(make_services):
    llm = FakeLLM()
    llm.letters = [answer()]
    svc = make_services(llm=llm, ANTHROPIC_API_KEY="k")
    ctx = make_context(svc)

    await th.on_text(make_update("✍️ Перевір мене"), ctx)  # a mode the task must switch off
    page = make_update("🎓 Іспит B2")
    await th.on_text(page, ctx)
    assert "✉️ Письмо" in labels(page.effective_message.sent[-1]["reply_markup"])

    menu = make_update(callback="lt:m")
    await lh.on_letter_callback(menu, ctx)
    assert len(labels(menu.callback_query.markup)) == 4
    assert menu.callback_query.markup.inline_keyboard[-1][0].callback_data == "ex:m"
    task = make_update(callback="lt:p:1")
    await lh.on_letter_callback(task, ctx)
    text = task.callback_query.edited_text[-1]
    assert "Офіційний лист" in text and "від 80 слів" in text
    assert labels(task.callback_query.markup) == ["🔁 Інше завдання", "⬅️ Назад"]
    assert modes.MODE_KEY not in ctx.user_data

    svc.waiting.put(1, lh.KIND, FORMAL.id)
    letter = make_update(LETTER)
    await th.on_text(letter, ctx)
    review, fixes = letter.effective_message.sent[-2:]
    assert "1. Завдання: A" in review["text"] and "2. Побудова: A" in review["text"]
    assert "3. Правильність: B" in review["text"] and "✅ зручний розклад — є дати" in review["text"]
    assert "Виправлений текст" in fixes["text"] and "порада, стиль" in fixes["text"]
    assert labels(fixes["reply_markup"])[:3] == [
        "🗂 Додати в «Мої помилки» · 1",
        "✏️ Переписати",
        "🎓 Нове завдання",
    ]
    assert FORMAL.text in llm.seen_letter and "<minimum_words>80<" in llm.seen_letter
    assert svc.waiting.get(1, lh.KIND) is None

    save = fixes["reply_markup"].inline_keyboard[0][0].callback_data
    assert svc.corrections.confirmed_for_user(1) == []
    await lh.on_letter_callback(make_update(callback=save), ctx)
    assert [item.original for item in svc.corrections.confirmed_for_user(1)] == ["замовити курс"]
    stranger = make_update(callback=save, user_id=2)
    await lh.on_letter_callback(stranger, ctx)
    assert svc.corrections.confirmed_for_user(2) == []


async def test_a_word_looked_up_on_the_way_is_translated_and_the_task_waits(make_services):
    llm = FakeLLM(auto='{"source": "ru", "translation": "кошторис витрат"}')
    svc = make_services(llm=llm, ANTHROPIC_API_KEY="k")
    ctx = make_context(svc)
    await lh.on_letter_callback(make_update(callback="lt:p:1"), ctx)
    word = make_update("смета расходов")
    await th.on_text(word, ctx)
    assert "кошторис витрат" in word.effective_message.sent[-1]["text"]
    assert svc.waiting.get(1, lh.KIND) and llm.calls == ["auto"]
    assert not looks_like_letter("Ні, у п'ятницю не вийде.", PARTS["3"])
    assert looks_like_letter("Вибач, у п'ятницю не вийде, бо я захворів і лежу.", PARTS["3"])


async def test_after_an_update_of_the_bot_the_task_still_waits_but_not_for_ever(make_services, monkeypatch):
    llm = FakeLLM(auto='{"source": "uk", "translation": "письмо"}')
    llm.letters = [answer()]
    svc = make_services(llm=llm, ANTHROPIC_API_KEY="k")
    now = [time.time()]
    monkeypatch.setattr(lh.time, "time", lambda: now[0])
    await lh.on_letter_callback(make_update(callback=f"lt:a:{FORMAL.id}"), make_context(svc))
    letter = make_update(LETTER)
    await th.on_text(letter, make_context(svc))  # another context: the memory of a new process
    assert "1. Завдання" in letter.effective_message.sent[-2]["text"]

    svc.waiting.put(1, lh.KIND, FORMAL.id)
    svc.waiting.put(2, lh.KIND, FORMAL.id)
    now[0] += svc.waiting.TTL_SECONDS + 1
    assert svc.waiting.get(1, lh.KIND) is None
    svc.waiting.put(2, "speaking", "2-1")
    svc.waiting.purge()
    assert [row["kind"] for row in svc.db.query("SELECT kind FROM waiting_tasks")] == ["speaking"]
    assert svc.privacy.delete_user(2)["waiting_tasks"] == 1
    assert svc.waiting.get(2, "speaking") is None


async def test_another_task_chosen_during_the_review_is_kept(make_services):
    llm = FakeLLM()
    svc = make_services(llm=llm, ANTHROPIC_API_KEY="k")
    ctx = make_context(svc)
    await lh.on_letter_callback(make_update(callback=f"lt:a:{FORMAL.id}"), ctx)

    async def review(prompt, careful=True):
        await lh.on_letter_callback(make_update(callback=f"lt:a:{MESSAGE.id}"), ctx)
        return answer()

    llm.review_letter = review
    await th.on_text(make_update(LETTER), ctx)
    assert svc.waiting.get(1, lh.KIND) == MESSAGE.id


async def test_a_bad_answer_goes_to_the_usual_model_and_a_failure_keeps_the_task(make_services):
    llm = FakeLLM()
    llm.letters = ["щось не те", answer()]
    svc = make_services(llm=llm, ANTHROPIC_API_KEY="k")
    review = await svc.correction.review_letter(1, FORMAL, LETTER)
    assert review.task.grade == "A" and llm.calls == ["letter-careful", "letter"]
    models = {row["model"] for row in svc.db.query("SELECT model FROM corrections")}
    assert models == {"fake-model"}  # the one that answered, not the one asked first
    llm.letters = [answer()]
    await svc.correction.review_letter(2, FORMAL, LETTER)
    rows = svc.db.query("SELECT DISTINCT model FROM corrections WHERE user_id = 2")
    assert [row["model"] for row in rows] == ["fake-strong"]
    llm.letters = []

    ctx = make_context(svc)
    await lh.on_letter_callback(make_update(callback=f"lt:a:{FORMAL.id}"), ctx)
    failed = make_update(LETTER)
    await th.on_text(failed, ctx)
    assert "недоступний" in failed.effective_message.edited[-1]
    assert svc.waiting.get(1, lh.KIND) == FORMAL.id


async def test_a_long_text_is_accepted_only_as_a_letter(make_services):
    llm = FakeLLM()
    llm.letters = [answer()]
    ctx = make_context(make_services(llm=llm, ANTHROPIC_API_KEY="k"))
    long_text = LETTER * 3
    assert len(long_text) > 1000
    plain = make_update(long_text)
    await th.on_text(plain, ctx)
    assert "Задовгий текст" in plain.effective_message.sent[-1]["text"]
    await lh.on_letter_callback(make_update(callback=f"lt:a:{FORMAL.id}"), ctx)
    letter = make_update(long_text)
    await th.on_text(letter, ctx)
    assert "Письмо" not in letter.effective_message.sent[-1]["text"]
    assert "1. Завдання" in letter.effective_message.sent[-2]["text"]
