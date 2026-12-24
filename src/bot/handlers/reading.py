"""📰 Читання B2: passages, questions with buttons, a check at the end (/read).

As at the exam, nothing is said until the last question. An answered question
shrinks to one line with «Змінити», the next one comes below as a new message:
a text that changed in place went unnoticed. The buttons carry the answers given
so far, so a restart loses nothing; the same answers are kept in memory for two
taps in a row and for a change of an earlier answer.
"""

from __future__ import annotations

import contextlib
import time
from dataclasses import dataclass

from telegram import InlineKeyboardMarkup, Message, Update
from telegram.error import BadRequest
from telegram.ext import ContextTypes

from bot.formatting import esc, esc_line, points
from bot.handlers.exam_task import edit_html, is_checked, record_results, show_menu, started_now
from bot.handlers.util import button, reply_html, services, track, user_id
from bot.services.exam_tasks import POINTS, is_done
from bot.services.reading import (
    LETTERS,
    MINUTES,
    PARTS,
    TASKS,
    Question,
    Task,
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
CHECKED = "Цю частину вже перевірено. Щоб спробувати ще раз, натисніть «🔁 Ще варіант»."
OPEN = "reading_open"


@dataclass
class Open:
    """The part the user is in the middle of."""

    attempt: str
    letters: str  # the answers so far
    waiting: Message | None = None  # the question without an answer


def menu_keyboard(stats: dict) -> InlineKeyboardMarkup:
    rows = []
    for part in PARTS.values():
        tasks = tasks_of(part.id)
        done = sum(is_done(task, stats) for task in tasks)
        name = f"{ICONS[part.id]} {part.id}. {part.title} · {done}/{len(tasks)}"
        rows.append([button(name, f"rd:p:{part.id}")])
    return InlineKeyboardMarkup([*rows, [button("⬅️ Назад", "ex:m")]])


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


def format_question(task: Task, letters: str, number: int | None = None) -> str:
    """The next question, or an answered one that is being changed."""
    number = len(letters) if number is None else number
    question = task.questions[number]
    others = letters[:number] + letters[number + 1 :]
    head = f"📰 <b>Частина {task.part.id}</b> · {number + 1} з {len(task.questions)}"
    options = []
    for letter, option in zip(LETTERS, question.options, strict=False):
        used = " <i>(вже обрано)</i>" if task.part.id == "1" and letter in others else ""
        options.append(f"<b>{letter}</b>  {esc_line(option)}{used}")
    if task.article:
        return "\n".join([head, "", f"<b>{esc(question.text)} …</b>", "", *options])
    if task.part.id == "1":  # the headings first, as in the test
        return "\n".join([head, "", *options, "", esc(question.text)])
    return "\n".join([head, "", esc(question.text), "", *options])


def _in_rows(buttons: list) -> list[list]:
    return [buttons[start : start + 5] for start in range(0, len(buttons), 5)]


def question_keyboard(task: Task, letters: str, started: str) -> InlineKeyboardMarkup:
    options = LETTERS[: len(task.questions[len(letters)].options)]
    rows = _in_rows([button(letter, f"rd:q:{task.id}:{letters}{letter}:{started}") for letter in options])
    return InlineKeyboardMarkup(rows if letters else [*rows, [button("⬅️ Назад", "rd:m")]])


def change_keyboard(task: Task, letters: str, number: int, started: str) -> InlineKeyboardMarkup:
    before = letters[: number + 1]
    buttons = [
        button(
            f"● {letter}" if letter == letters[number] else letter,
            f"rd:s:{task.id}:{letter}:{before}:{started}",
        )
        for letter in LETTERS[: len(task.questions[number].options)]
    ]
    return InlineKeyboardMarkup(_in_rows(buttons))


def format_answered(task: Task, letters: str, number: int) -> str:
    question = task.questions[number]
    name = f"Речення {number + 1}: {esc(question.text)} …" if task.article else f"Текст {number + 1}"
    return f"📰 {name} → <b>{_answer(question, LETTERS.index(letters[number]))}</b>"


def answered_keyboard(task: Task, letters: str, number: int, started: str) -> InlineKeyboardMarkup | None:
    """Nothing after the last answer: the check comes at once."""
    if number + 1 == len(task.questions):
        return None
    return InlineKeyboardMarkup([[button("✏️ Змінити", f"rd:e:{task.id}:{letters[: number + 1]}:{started}")]])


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
        rows.append([button(f"🔎 Текст {number}", f"rd:v:{task.id}:{number}") for number in wrong])
    following = PARTS.get(str(int(task.part.id) + 1))
    row = [button("🔁 Ще варіант", f"rd:p:{task.part.id}:{task.id}")]
    if following:
        row.append(button(f"▶️ Частина {following.id}", f"rd:p:{following.id}"))
    return InlineKeyboardMarkup([*rows, row, [button("📰 Усі частини", "rd:n")]])


async def cmd_read(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track(update, context, "reading")
    await _menu(update, context, edit=False)


async def _menu(update: Update, context: ContextTypes.DEFAULT_TYPE, *, edit: bool) -> None:
    await show_menu(update, context, MENU, menu_keyboard, edit=edit)


async def on_reading_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """rd:m menu in place · rd:n menu below · rd:p:<part>[:<seen>] a task · rd:v:<task>:<n> a passage ·
    rd:q:<task>:<answers>:<started> an answer, the last of the answers · rd:e:<task>:<answers>:<started>
    the last of them is to be changed · rd:s:<task>:<letter>:<answers>:<started> it is changed."""
    query = update.callback_query
    action, _, rest = query.data.partition(":")[2].partition(":")
    head, _, tail = rest.partition(":")
    if action in ("e", "s") and is_checked(context, f"reading:{head}:{tail.rpartition(':')[2]}"):
        await query.answer(CHECKED, show_alert=True)
        return
    await query.answer()
    if action == "p" and head in PARTS:
        await _open(update, context, head, tail)
        return
    task = TASKS.get(head)
    if action == "v" and task is not None and tail.isdigit() and 0 < int(tail) <= len(task.questions):
        question = task.questions[int(tail) - 1]
        text = f"🔎 <b>{esc_line(question.options[question.right])}</b>\n\n{esc(question.text)}\n\n"
        await reply_html(update.effective_message, f"{text}<i>{esc_line(question.reason)}</i>")
        return
    if action == "s":
        letter, _, tail = tail.partition(":")
    letters, _, started = tail.partition(":")
    if task is not None and action in ("q", "e", "s") and read_answers(task, letters) is not None:
        if action == "q":
            await _answered(update, context, task, letters, started)
            return
        if letters and action == "e":
            await _change(update, context, task, letters, started)
            return
        if letters and read_answers(task, letters[:-1] + letter) is not None and len(letter) == 1:
            await _changed(update, context, task, letters, letter, started)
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


def _open_part(context: ContextTypes.DEFAULT_TYPE, task: Task, started: str) -> Open | None:
    """None: after a restart, or if another part was opened meanwhile."""
    part = context.user_data.get(OPEN)
    return part if part is not None and part.attempt == f"{task.id}:{started}" else None


async def _answered(
    update: Update, context: ContextTypes.DEFAULT_TYPE, task: Task, letters: str, started: str
) -> None:
    if not letters:  # «⬅️ Попереднє» of the messages before this version
        await edit_html(update, format_question(task, ""), question_keyboard(task, "", started))
        return
    number = len(letters) - 1
    part = _open_part(context, task, started)
    if part is not None:
        if len(part.letters) != number:  # the second of two quick taps
            return
        letters = part.letters + letters[-1]  # an earlier answer may have been changed
    part = context.user_data[OPEN] = Open(f"{task.id}:{started}", letters)
    await edit_html(
        update, format_answered(task, letters, number), answered_keyboard(task, letters, number, started)
    )
    if number + 1 < len(task.questions):
        await _ask(update, part, task, started)
        return
    answers = read_answers(task, letters)
    marks = score(task, answers)
    record_results(update, context, "reading", task, marks, started)
    text = format_result(task, answers, _spent(started))
    await reply_html(update.effective_message, text, reply_markup=result_keyboard(task, marks))


async def _ask(update: Update, part: Open, task: Task, started: str) -> None:
    text, markup = format_question(task, part.letters), question_keyboard(task, part.letters, started)
    part.waiting = await reply_html(update.effective_message, text, reply_markup=markup)


async def _change(
    update: Update, context: ContextTypes.DEFAULT_TYPE, task: Task, letters: str, started: str
) -> None:
    number = len(letters) - 1
    part = _open_part(context, task, started)
    if part is not None and len(part.letters) > number:
        letters = part.letters
    await edit_html(
        update, format_question(task, letters, number), change_keyboard(task, letters, number, started)
    )


async def _changed(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    task: Task,
    letters: str,
    letter: str,
    started: str,
) -> None:
    number = len(letters) - 1
    part = _open_part(context, task, started)
    known = part is not None and len(part.letters) > number
    if known:
        part.letters = part.letters[:number] + letter + part.letters[number + 1 :]
    else:  # the later answers are not known here, so they are asked again
        part = context.user_data[OPEN] = Open(f"{task.id}:{started}", letters[:-1] + letter)
    await edit_html(
        update,
        format_answered(task, part.letters, number),
        answered_keyboard(task, part.letters, number, started),
    )
    if not known:
        await _ask(update, part, task, started)
    elif part.waiting is not None and len(part.letters) < len(task.questions):
        # Its buttons carry the answers, and in part 1 it shows which headings are taken.
        text, markup = format_question(task, part.letters), question_keyboard(task, part.letters, started)
        with contextlib.suppress(BadRequest):  # the same letter again, or a deleted message
            await part.waiting.edit_text(text, parse_mode="HTML", reply_markup=markup)
