"""📰 Читання B2: passages, questions with buttons, a check at the end (/read).

As at the exam, nothing is said until the last question. One message holds the
task and is edited in place; an article (part 3) stays above it as a message of
its own. The buttons carry the answers given so far, see services/reading.py.
"""

from __future__ import annotations

import time

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes

from bot.formatting import esc, esc_line, points
from bot.handlers.exam_task import edit_html, record_results, started_now
from bot.handlers.util import reply_html, services, track, user_id
from bot.services.reading import (
    LETTERS,
    MINUTES,
    PARTS,
    POINTS,
    TASKS,
    Question,
    Task,
    is_done,
    next_task,
    read_answers,
    score,
    tasks_of,
)

MENU = (
    "📰 <b>Читання B2</b>\n\n"
    "Три частини у форматі іспиту telc, у кожній п'ять завдань. "
    f"На іспиті на все разом є {MINUTES} хвилин, за кожну правильну відповідь дають {POINTS} бали.\n\n"
    "Правильні відповіді з поясненнями покажу після п'ятого завдання. "
    "Тексти навчальні: імена, міста й події вигадані."
)
ICONS = {"1": "🏷", "2": "☝️", "3": "📄"}


def _button(text: str, data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text, callback_data=data)


def menu_keyboard(stats: dict) -> InlineKeyboardMarkup:
    rows = []
    for part in PARTS.values():
        tasks = tasks_of(part.id)
        done = sum(is_done(task, stats) for task in tasks)
        name = f"{ICONS[part.id]} {part.id}. {part.title} · {done}/{len(tasks)}"
        rows.append([_button(name, f"rd:p:{part.id}")])
    return InlineKeyboardMarkup([*rows, [_button("⬅️ Назад", "ex:m")]])


def _spent(started: str) -> int | None:
    """Whole minutes since the task was opened; None for a button of another day."""
    try:
        seconds = int(time.time()) - int(started, 16)
    except ValueError:
        return None
    return max(1, round(seconds / 60)) if 0 <= seconds <= 3 * 3600 else None


def format_article(task: Task) -> str:
    paragraphs = "\n\n".join(esc(paragraph) for paragraph in task.article)
    return f"📄 <b>{esc_line(task.title)}</b>\n\n{paragraphs}"


def format_question(task: Task, letters: str) -> str:
    number = len(letters)
    question = task.questions[number]
    head = f"📰 <b>Частина {task.part.id}</b> · {number + 1} з {len(task.questions)}"
    options = []
    for letter, option in zip(LETTERS, question.options, strict=False):
        used = " <i>(вже обрано)</i>" if task.part.id == "1" and letter in letters else ""
        options.append(f"<b>{letter}</b>  {esc_line(option)}{used}")
    if task.article:
        return "\n".join([head, "", f"<b>{esc(question.text)} …</b>", "", *options])
    if task.part.id == "1":  # the headings first, as in the test
        return "\n".join([head, "", *options, "", esc(question.text)])
    return "\n".join([head, "", esc(question.text), "", *options])


def question_keyboard(task: Task, letters: str, started: str) -> InlineKeyboardMarkup:
    question = task.questions[len(letters)]
    buttons = [
        _button(letter, f"rd:q:{task.id}:{letters}{letter}:{started}")
        for letter in LETTERS[: len(question.options)]
    ]
    rows = [buttons[start : start + 5] for start in range(0, len(buttons), 5)]
    if letters:
        rows.append([_button("⬅️ Попереднє", f"rd:q:{task.id}:{letters[:-1]}:{started}")])
    else:
        rows.append([_button("⬅️ Назад", "rd:m")])
    return InlineKeyboardMarkup(rows)


def format_result(task: Task, answers: list[int], minutes: int | None) -> str:
    marks = score(task, answers)
    right = sum(marks)
    lines = [
        f"📰 <b>Частина {task.part.id}: {right} з {len(marks)}</b>",
        f"На іспиті це {points(right * POINTS)} із {len(marks) * POINTS}.",
    ]
    if minutes is not None:
        lines.append(f"Ваш час: {minutes} хв. На всі три частини на іспиті є {MINUTES}.")
    for number, (question, answer, ok) in enumerate(zip(task.questions, answers, marks, strict=True), 1):
        lines += ["", f"{'✅' if ok else '❌'} <b>{number}. {_answer(question, question.right)}</b>"]
        if not ok:
            lines.append(f"Ваша відповідь: {_answer(question, answer)}")
        lines.append(f"<i>{esc_line(question.reason)}</i>")
    return "\n".join(lines)


def _answer(question: Question, option: int) -> str:
    return f"{LETTERS[option]}) {esc_line(question.options[option])}"


def result_keyboard(task: Task, marks: list[bool]) -> InlineKeyboardMarkup:
    rows = []
    wrong = [number for number, ok in enumerate(marks, 1) if not ok]
    if wrong and not task.article:  # the article is still above
        rows.append([_button(f"🔎 Текст {number}", f"rd:v:{task.id}:{number}") for number in wrong])
    following = PARTS.get(str(int(task.part.id) + 1))
    row = [_button("🔁 Ще варіант", f"rd:p:{task.part.id}:{task.id}")]
    if following:
        row.append(_button(f"▶️ Частина {following.id}", f"rd:p:{following.id}"))
    return InlineKeyboardMarkup([*rows, row, [_button("📰 Усі частини", "rd:n")]])


async def cmd_read(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track(update, context, "reading")
    await _menu(update, context, edit=False)


async def _menu(update: Update, context: ContextTypes.DEFAULT_TYPE, *, edit: bool) -> None:
    markup = menu_keyboard(services(context).quiz_progress.stats(user_id(update)))
    if edit:
        await edit_html(update, MENU, markup)
    else:
        await reply_html(update.effective_message, MENU, reply_markup=markup)


async def on_reading_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """rd:m menu in place · rd:n menu below · rd:p:<part>[:<seen>] a task ·
    rd:q:<task>:<answers>:<started> the next question or the result · rd:v:<task>:<n> a passage."""
    query = update.callback_query
    await query.answer()
    action, _, rest = query.data.partition(":")[2].partition(":")
    head, _, tail = rest.partition(":")
    if action == "p" and head in PARTS:
        await _open(update, context, head, tail)
        return
    task = TASKS.get(head)
    if action == "v" and task is not None and tail.isdigit() and 0 < int(tail) <= len(task.questions):
        question = task.questions[int(tail) - 1]
        text = f"🔎 <b>{esc_line(question.options[question.right])}</b>\n\n{esc(question.text)}\n\n"
        await reply_html(update.effective_message, f"{text}<i>{esc_line(question.reason)}</i>")
        return
    if action == "q" and task is not None:
        letters, _, started = tail.partition(":")
        answers = read_answers(task, letters)
        if answers is not None:
            await _step(update, context, task, letters, answers, started)
            return
    await _menu(update, context, edit=action != "n")


async def _open(update: Update, context: ContextTypes.DEFAULT_TYPE, part_id: str, seen: str) -> None:
    track(update, context, "reading", detail="start")
    task = next_task(part_id, services(context).quiz_progress.stats(user_id(update)), seen)
    started = started_now()
    text, markup = format_question(task, ""), question_keyboard(task, "", started)
    intro = f"📰 <b>Частина {task.part.id}. {esc_line(task.part.title)}</b> · варіант {task.variant}\n\n"
    # Below, not in place: after a result the result stays to be read.
    await reply_html(update.effective_message, f"{intro}{esc(task.part.instruction)}")
    if task.article:
        await reply_html(update.effective_message, format_article(task))
    await reply_html(update.effective_message, text, reply_markup=markup)


async def _step(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    task: Task,
    letters: str,
    answers: list[int],
    started: str,
) -> None:
    if len(answers) < len(task.questions):
        await edit_html(update, format_question(task, letters), question_keyboard(task, letters, started))
        return
    marks = score(task, answers)
    record_results(update, context, "reading", task, marks, started)
    await edit_html(update, format_result(task, answers, _spent(started)), result_keyboard(task, marks))
