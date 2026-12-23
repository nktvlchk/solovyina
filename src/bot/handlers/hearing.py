"""🎧 Аудіювання B2: statements, a voice message, yes or no, a check (/listen).

One message holds the statements and is edited in place, the recording is sent
below it. As at the exam, the statements are read first, the answers can be
given while listening, and nothing is said until all of them are there. The
buttons carry the answers (see services/hearing.py); the same line of marks is
kept in memory for two taps in a row, faster than the edit.
"""

from __future__ import annotations

import asyncio
import contextlib

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import BadRequest
from telegram.ext import ContextTypes

from bot.formatting import esc, esc_line, points
from bot.handlers.exam_task import edit_html, record_results, started_now
from bot.handlers.util import reply_html, services, track, user_id
from bot.services.hearing import (
    EMPTY,
    MINUTES,
    PARTS,
    RIGHT,
    TASKS,
    WRONG,
    Task,
    are_marks,
    next_task,
    put_mark,
    score,
    tasks_of,
    unanswered,
)
from bot.services.reading import POINTS, is_done
from bot.services.recorder import RecordingError

MARKS = "hearing_marks"  # (attempt, marks) of the task on the screen
PLAYING = "hearing_playing"
DRAWING = "hearing_drawing"

MENU = (
    "🎧 <b>Аудіювання B2</b>\n\n"
    "Дві частини у форматі іспиту telc: новини та інтерв'ю. "
    f"На іспиті на них є приблизно {MINUTES} хвилин, за кожну правильну відповідь дають {POINTS} бали.\n\n"
    "Спочатку прочитайте твердження, потім увімкніть запис і позначте, які з них правильні. "
    "Імена, міста й події вигадані, тексти озвучує синтезатор Google."
)
ICONS = {"1": "📻", "2": "🎤"}
ANSWERS = {RIGHT: "так", WRONG: "ні"}
AFTER = "Позначте «так», якщо твердження правильне, і «ні», якщо ні. Відповідати можна, поки слухаєте."
WAIT = "⏳ Готую запис. Перший раз це може зайняти до хвилини."
FAILED = "⚠️ Не вдалося підготувати запис. Натисніть «🎧 Увімкнути запис» ще раз за хвилину."


def _button(text: str, data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text, callback_data=data)


def menu_keyboard(stats: dict) -> InlineKeyboardMarkup:
    rows = []
    for part in PARTS.values():
        tasks = tasks_of(part.id)
        done = sum(is_done(task, stats) for task in tasks)
        rows.append(
            [_button(f"{ICONS[part.id]} {part.id}. {part.title} · {done}/{len(tasks)}", f"hr:p:{part.id}")]
        )
    rows.append([_button("🎙 Подкасти за темами", "ls:m")])
    return InlineKeyboardMarkup([*rows, [_button("⬅️ Назад", "ex:m")]])


def _name(task: Task) -> str:
    return f"{ICONS[task.part.id]} <b>Частина {task.part.id}. {esc_line(task.part.title)}</b>"


def format_task(task: Task, marks: str = "") -> str:
    """The statements before the recording, or with the answers given so far."""
    lines = [f"{_name(task)} · варіант {task.variant}"]
    if task.title:
        lines.append(f"Тема: «{esc_line(task.title)}»")
    before = (
        f"Прочитайте твердження: на іспиті на це є {task.part.seconds} секунд. "
        "Потім увімкніть запис. На іспиті він звучить лише один раз."
    )
    lines += ["", f"<i>{AFTER if marks else before}</i>", ""]
    for number, statement in enumerate(task.statements, 1):
        answer = ANSWERS.get(marks[number - 1]) if marks else None
        lines.append(
            f"<b>{number}.</b> {esc_line(statement.text)}" + (f" <b>[{answer}]</b>" if answer else "")
        )
    return "\n".join(lines)


def start_keyboard(task: Task, started: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [[_button("🎧 Увімкнути запис", f"hr:l:{task.id}:{started}")], [_button("⬅️ Назад", "hr:m")]]
    )


def answer_keyboard(task: Task, marks: str, started: str) -> InlineKeyboardMarkup:
    buttons = [
        _button(
            f"{'● ' if marks[number] == mark else ''}{number + 1} {ANSWERS[mark]}",
            f"hr:a:{task.id}:{number}{mark}:{marks}:{started}",
        )
        for number in range(task.size)
        for mark in (RIGHT, WRONG)
    ]
    wide = 2 if task.size <= 5 else 4  # one or two statements in a row
    rows = [buttons[at : at + wide] for at in range(0, len(buttons), wide)]
    return InlineKeyboardMarkup([*rows, [_button("☑️ Перевірити", f"hr:c:{task.id}:{marks}:{started}")]])


def format_result(task: Task, marks: str) -> str:
    results = score(task, marks)
    right = sum(results)
    lines = [
        f"{ICONS[task.part.id]} <b>Частина {task.part.id}: {right} з {task.size}</b>",
        f"На іспиті це {points(right * POINTS)} із {task.size * POINTS}.",
    ]
    for number, (statement, ok) in enumerate(zip(task.statements, results, strict=True), 1):
        answer = "Так" if statement.right else "Ні"
        yours = "" if ok else f" (ви відповіли «{ANSWERS[marks[number - 1]]}»)"
        lines += [
            "",
            f"{'✅' if ok else '❌'} {number}. {esc_line(statement.text)} <b>{answer}</b>{yours}",
            f"<i>{esc_line(statement.reason)}</i>",
        ]
    return "\n".join(lines)


def result_keyboard(task: Task) -> InlineKeyboardMarkup:
    row = [_button("🔁 Ще варіант", f"hr:p:{task.part.id}:{task.id}")]
    following = PARTS.get(str(int(task.part.id) + 1))
    if following:
        row.append(_button(f"▶️ Частина {following.id}", f"hr:p:{following.id}"))
    return InlineKeyboardMarkup(
        [[_button("📄 Текст запису", f"hr:v:{task.id}")], row, [_button("🎧 Усі частини", "hr:n")]]
    )


def format_speech(task: Task) -> str:
    turns = [
        f"<b>{esc_line(turn.speaker)}:</b> {esc(turn.text)}" if turn.speaker else esc(turn.text)
        for turn in task.speech
    ]
    title = f"«{esc_line(task.title)}»" if task.title else f"{task.part.title} · варіант {task.variant}"
    return "\n\n".join([f"📄 <b>{title}</b>", *turns])


async def cmd_listen(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track(update, context, "hearing")
    await _menu(update, context, edit=False)


async def _menu(update: Update, context: ContextTypes.DEFAULT_TYPE, *, edit: bool) -> None:
    markup = menu_keyboard(services(context).quiz_progress.stats(user_id(update)))
    if edit:
        await edit_html(update, MENU, markup)
    else:
        await reply_html(update.effective_message, MENU, reply_markup=markup)


async def on_hearing_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """hr:m menu in place · hr:n menu below · hr:p:<part>[:<seen>] a task ·
    hr:l:<task>:<started> the recording · hr:a:<task>:<n><mark>:<marks>:<started> an answer ·
    hr:c:<task>:<marks>:<started> the check · hr:v:<task> the script."""
    query = update.callback_query
    action, *rest = query.data.split(":")[1:]
    if action == "p" and rest and rest[0] in PARTS:
        await query.answer()
        await _open(update, context, rest[0], rest[1] if len(rest) > 1 else "")
        return
    task = TASKS.get(rest[0]) if rest else None
    if task is not None:
        if action == "l" and len(rest) == 2:
            await _play(update, context, task, rest[1])
            return
        if action == "a" and len(rest) == 4 and are_marks(task, rest[2]):
            number, mark = rest[1][:-1], rest[1][-1:]
            if number.isdigit() and int(number) < task.size and mark in ANSWERS:
                await _answer(update, context, task, int(number), mark, rest[2], rest[3])
                return
        if action == "c" and len(rest) == 3 and are_marks(task, rest[1]):
            await _check(update, context, task, rest[1], rest[2])
            return
        if action == "v":
            await query.answer()
            await reply_html(update.effective_message, format_speech(task))
            return
    await query.answer()
    await _menu(update, context, edit=action != "n")


async def _open(update: Update, context: ContextTypes.DEFAULT_TYPE, part_id: str, seen: str) -> None:
    track(update, context, "hearing", detail="start")
    svc = services(context)
    task = next_task(part_id, svc.quiz_progress.stats(user_id(update)), seen)
    if svc.recordings.get(task.id, task.version) is None:
        svc.recorder.prepare(task)  # while the statements are being read
    # Below, not in place: after a result the result stays to be read.
    await reply_html(
        update.effective_message, format_task(task), reply_markup=start_keyboard(task, started_now())
    )


async def _play(update: Update, context: ContextTypes.DEFAULT_TYPE, task: Task, started: str) -> None:
    query = update.callback_query
    if not services(context).rate_limiter.allow(user_id(update)):
        await query.answer("⏳ Забагато запитів.")
        return
    playing = context.user_data.setdefault(PLAYING, set())
    if task.id in playing:  # a second tap while the recording is being made
        await query.answer("Запис уже готується.")
        return
    await query.answer()
    playing.add(task.id)
    try:
        sent = await _send_recording(update, context, task)
    finally:
        playing.discard(task.id)
    if sent:
        marks = EMPTY * task.size
        await edit_html(update, format_task(task, marks), answer_keyboard(task, marks, started))
    else:
        await reply_html(update.effective_message, FAILED)


async def _send_recording(update: Update, context: ContextTypes.DEFAULT_TYPE, task: Task) -> bool:
    svc, message = services(context), update.effective_message
    caption = f"{ICONS[task.part.id]} {task.title or task.part.title} · варіант {task.variant}"
    file_id = svc.recordings.get(task.id, task.version)
    if file_id is not None:
        try:
            await message.reply_voice(voice=file_id, caption=caption)
            return True
        except BadRequest:  # Telegram has lost it, or the bot has a new token
            svc.recordings.forget(task.id)
    status = None if svc.recorder.is_ready(task) else await message.reply_text(WAIT)
    try:
        recording = await svc.recorder.get(task)
    except RecordingError:
        svc.metrics.incr("provider_error.tts")
        track(update, context, "hearing", ok=False, detail="unavailable")
        return False
    finally:
        if status is not None:
            with contextlib.suppress(BadRequest):
                await status.delete()
    sent = await message.reply_voice(voice=recording.data, duration=recording.seconds, caption=caption)
    if sent.voice is not None:
        svc.recordings.save(task.id, task.version, sent.voice.file_id)
        svc.recorder.forget(task)
    return True


def _latest(context: ContextTypes.DEFAULT_TYPE, attempt: str, marks: str) -> str:
    """The marks in memory if they are of this attempt; those of the button after a restart."""
    known, kept = context.user_data.get(MARKS, ("", ""))
    return kept if known == attempt else marks


async def _answer(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    task: Task,
    number: int,
    mark: str,
    marks: str,
    started: str,
) -> None:
    attempt = f"{task.id}:{started}"
    marks = put_mark(_latest(context, attempt, marks), number, mark)
    context.user_data[MARKS] = (attempt, marks)
    await update.callback_query.answer()
    # One edit at a time, each with the newest marks: two edits sent together may
    # reach Telegram in the wrong order, and the older one would stay on the screen.
    async with context.user_data.setdefault(DRAWING, asyncio.Lock()):
        marks = _latest(context, attempt, marks)
        await edit_html(update, format_task(task, marks), answer_keyboard(task, marks, started))


async def _check(
    update: Update, context: ContextTypes.DEFAULT_TYPE, task: Task, marks: str, started: str
) -> None:
    marks = _latest(context, f"{task.id}:{started}", marks)
    left = unanswered(marks)
    if left:
        await update.callback_query.answer(f"Ще без відповіді: {', '.join(map(str, left))}.", show_alert=True)
        return
    await update.callback_query.answer()
    record_results(update, context, "hearing", task, score(task, marks), started)
    await edit_html(update, format_result(task, marks), result_keyboard(task))
