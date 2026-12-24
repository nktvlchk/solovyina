"""🎓 Письмо B2: a task, then a review by the criteria of the exam (/letter).

The task waits in the database for the user's text (up to 6 hours), so an
update of the bot does not lose it. Everything typed meanwhile that
is too short to be the text (a word looked up on the way) is handled as usual.
"""

from __future__ import annotations

import json
import random
import time

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes

from bot.formatting import esc, esc_line
from bot.handlers.correction import TYPE_LABELS, UNAVAILABLE_MESSAGES
from bot.handlers.util import reply_html, services, track, user_id
from bot.models.correction import Severity, Verdict
from bot.services.correction import CheckUnavailable
from bot.services.letters import (
    FORM,
    MAX_CHARS,
    PARTS,
    TASKS,
    LetterReview,
    Mark,
    Task,
    looks_like_letter,
    next_task,
)

make_rng = random.Random
KIND = "letter"  # of the waiting task
ICONS = {"full": "✅", "brief": "➖", "none": "❌"}

MENU = (
    "🎓 <b>Письмо B2</b>\n\n"
    "Дам завдання у форматі іспиту telc, а потім оціню ваш текст за його критеріями: "
    "завдання, побудова, правильність.\n\n"
    "На іспиті на всі три частини є 45 хвилин."
)
LEGEND = (
    "A — майже в усьому добре, B — здебільшого так, C — здебільшого ні, D — зовсім ні. "
    "Оцінює мовна модель, "
    "вона може помилятися. На іспиті оцінюють люди."
)


def _button(text: str, data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text, callback_data=data)


def menu_keyboard() -> InlineKeyboardMarkup:
    rows = [[_button(part.button, f"lt:p:{part.id}")] for part in PARTS.values()]
    return InlineKeyboardMarkup([*rows, [_button("⬅️ Назад", "ex:m")]])


def format_task(task: Task) -> str:
    part = task.part
    points = "\n".join(f"• {esc_line(point)}" for point in task.points)
    return (
        f"🎓 <b>{esc_line(part.title)}</b> · від {part.min_words} слів\n\n"
        f"{esc(task.text)}\n\n"
        f"<b>Напишіть про таке:</b>\n{points}\n\n"
        f"{esc(part.hint)}\n\n"
        "<i>Надішліть текст одним повідомленням. Окремі слова тим часом перекладаю, як завжди.</i>"
    )


def _wait_for(update: Update, context: ContextTypes.DEFAULT_TYPE, task: Task) -> None:
    from bot.handlers.modes import MODE_KEY

    context.user_data.pop(MODE_KEY, None)  # «Перевір мене», from where the user may have come
    services(context).waiting.put(user_id(update), KIND, task.id)


async def cmd_letter(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not services(context).correction.enabled:
        await update.effective_message.reply_text(UNAVAILABLE_MESSAGES["disabled"])
        return
    await reply_html(update.effective_message, MENU, reply_markup=menu_keyboard())


async def on_letter_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """lt:m menu · lt:p:<part>[:<seen>] a task · lt:a:<task> the same again · lt:s:<key> save mistakes."""
    query = update.callback_query
    action, _, rest = query.data.partition(":")[2].partition(":")
    if action == "s":
        await _save_mistakes(update, context, rest)
        return
    await query.answer()
    if action == "p":
        part_id, _, seen = rest.partition(":")
        if part_id in PARTS:
            task = next_task(part_id, make_rng(), seen)
            _wait_for(update, context, task)
            rows = [
                [_button("🔁 Інше завдання", f"lt:p:{part_id}:{task.id}")],
                [_button("⬅️ Назад", "lt:m")],
            ]
            await query.edit_message_text(
                format_task(task), parse_mode="HTML", reply_markup=InlineKeyboardMarkup(rows)
            )
        return
    if action == "a" and rest in TASKS:
        _wait_for(update, context, TASKS[rest])
        await reply_html(update.effective_message, format_task(TASKS[rest]))
        return
    if action == "n":  # under a review: the review stays, the menu comes below it
        await reply_html(update.effective_message, MENU, reply_markup=menu_keyboard())
        return
    services(context).waiting.clear(user_id(update), KIND)
    await query.edit_message_text(MENU, parse_mode="HTML", reply_markup=menu_keyboard())


async def take_letter(update: Update, context: ContextTypes.DEFAULT_TYPE, text: str) -> bool:
    """The text for the waiting task. False: this message is something else."""
    task = TASKS.get(services(context).waiting.get(user_id(update), KIND))
    if task is None or not looks_like_letter(text, task.part):
        return False
    await run_review(update, context, task, text)
    return True


async def run_review(update: Update, context: ContextTypes.DEFAULT_TYPE, task: Task, text: str) -> None:
    from bot.handlers.bugs import report_button
    from bot.handlers.translation import guard

    if not await guard(update, context, text, max_length=MAX_CHARS):
        return
    svc = services(context)
    message = update.effective_message
    status = await message.reply_text("⏳ Читаю ваш текст… Це може тривати до хвилини.")
    started = time.monotonic()
    try:
        async with svc.concurrency():
            review = await svc.correction.review_letter(user_id(update), task, text)
    except CheckUnavailable as exc:
        # The task keeps waiting: the user can send the same text again.
        track(
            update,
            context,
            "letter",
            ok=False,
            chars=len(text),
            detail="budget" if exc.reason == "budget" else "unavailable",
        )
        await status.edit_text(UNAVAILABLE_MESSAGES.get(exc.reason, UNAVAILABLE_MESSAGES["provider"]))
        return
    if svc.waiting.get(user_id(update), KIND) == task.id:  # not another one, chosen meanwhile
        svc.waiting.clear(user_id(update), KIND)
    elapsed = int((time.monotonic() - started) * 1000)
    svc.metrics.incr("requests.letter", elapsed)
    fixes = review.check.corrections
    track(
        update,
        context,
        "letter",
        ok=True,
        latency_ms=elapsed,
        chars=len(text),
        detail="has_errors" if fixes else "no_errors",
    )
    await status.delete()
    await reply_html(message, format_review(task, review))

    rows = []
    errors = [fix.id for fix in fixes if fix.severity is Severity.ERROR]
    if errors:
        key = svc.text_cache.put(json.dumps(errors))
        rows.append([_button(f"🗂 Додати в «Мої помилки» · {len(errors)}", f"lt:s:{key}")])
    rows.append([_button("✏️ Переписати", f"lt:a:{task.id}"), _button("🎓 Нове завдання", "lt:n")])
    report = report_button(svc, update, "letter", text, "llm")
    if report is not None:
        rows.append([report])
    await reply_html(message, format_fixes(review), reply_markup=InlineKeyboardMarkup(rows))


def _line(name: str, mark: Mark) -> str:
    comment = f" — {esc_line(mark.comment)}" if mark.comment else ""
    return f"• {name}: <b>{mark.grade}</b>{comment}"


def format_review(task: Task, review: LetterReview) -> str:
    part = task.part
    enough = "✅" if review.words >= part.min_words else "⚠️"
    lines = [
        f"🎓 <b>{esc_line(part.title)}</b>",
        f"{enough} Слів: {review.words}, потрібно щонайменше {part.min_words}",
        "",
        f"<b>1. Завдання: {review.task.grade}</b>",
    ]
    if review.task.comment:
        lines.append(esc_line(review.task.comment))
    for point in review.points:
        comment = f" — {esc_line(point.comment)}" if point.comment else ""
        lines.append(f"{ICONS[point.status]} {esc_line(point.point)}{comment}")
    number = 2
    if review.form is not None:
        lines += ["", f"<b>2. Побудова: {review.form.grade}</b>"]
        lines += [_line(title, review.form_parts[name]) for name, title in FORM.items()]
        number = 3
    lines += ["", f"<b>{number}. Правильність: {review.accuracy.grade}</b>"]
    if review.accuracy.comment:
        lines.append(esc_line(review.accuracy.comment))
    if review.advice:
        grades = [mark.grade for mark in (review.task, review.form, review.accuracy) if mark is not None]
        heading = "Що ще можна покращити" if set(grades) == {"A"} else "Що підніме оцінку"
        lines += ["", f"<b>{heading}</b>"]
        lines += [f"{index}. {esc_line(line)}" for index, line in enumerate(review.advice, 1)]
    lines += ["", f"<i>{LEGEND}</i>"]
    return "\n".join(lines)


def format_fixes(review: LetterReview) -> str:
    fixes = review.check.corrections
    if not fixes:
        return "✅ <b>Помилок не знайдено.</b>"
    lines = ["✍️ <b>Виправлений текст</b>", esc(review.check.corrected_text), "", "<b>Головні виправлення</b>"]
    for index, fix in enumerate(fixes, 1):
        kind = TYPE_LABELS.get(fix.type.value, fix.type.value)
        if fix.severity is Severity.SUGGESTION:
            kind = f"порада, {kind}"
        lines += [
            f"{index}. <s>{esc_line(fix.original)}</s> → <b>{esc_line(fix.replacement)}</b> · <i>{kind}</i>",
            esc_line(fix.explanation),
        ]
    return "\n".join(lines)


async def _save_mistakes(update: Update, context: ContextTypes.DEFAULT_TYPE, key: str) -> None:
    """All errors of one text at once: the same as «✅ Це помилка» under each."""
    query = update.callback_query
    svc = services(context)
    uid = user_id(update)
    raw = svc.text_cache.get(key)
    if raw is None:
        await query.answer("Ця кнопка вже не діє.")
        return
    saved = sum(
        svc.corrections.set_verdict(correction_id, uid, Verdict.ERROR)
        for correction_id in json.loads(raw)
        if svc.corrections.owner(correction_id) == uid
    )
    if saved:
        track(update, context, "feedback", detail=Verdict.ERROR.value)
    await query.answer(
        f"Додано: {saved}. Тренуйте в «🧠 Граматика»." if saved else "Вони вже у «Моїх помилках»."
    )
