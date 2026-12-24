"""What the exam modes with a fixed answer (reading, listening) have in common."""

from __future__ import annotations

import time

from telegram import InlineKeyboardMarkup, Update
from telegram.error import BadRequest
from telegram.ext import ContextTypes

from bot.handlers.util import has_real_user, reply_html, services, track, user_id

CHECKED = "exam_checked"
LAST_RESULTS = 20  # remembered to count a double tap once


def started_now() -> str:
    """Goes with the buttons of a task: when it was opened, and which attempt it is."""
    return format(int(time.time()), "x")


async def edit_html(update: Update, text: str, markup: InlineKeyboardMarkup | None) -> None:
    try:
        await update.callback_query.edit_message_text(text, parse_mode="HTML", reply_markup=markup)
    except BadRequest as exc:
        if "not modified" not in str(exc).lower():  # the same button twice
            raise


async def show_menu(
    update: Update, context: ContextTypes.DEFAULT_TYPE, text: str, keyboard, *, edit: bool
) -> None:
    """The parts with what is done in each: in place of the message, or below it."""
    markup = keyboard(services(context).quiz_progress.stats(user_id(update)))
    if edit:
        await edit_html(update, text, markup)
    else:
        await reply_html(update.effective_message, text, reply_markup=markup)


def is_checked(context: ContextTypes.DEFAULT_TYPE, attempt: str) -> bool:
    """The answers of this attempt («reading:1-1:<started>») are already shown."""
    return attempt in context.user_data.get(CHECKED, [])


def record_results(
    update: Update, context: ContextTypes.DEFAULT_TYPE, event: str, task, marks: list[bool], started: str
) -> None:
    """Results count like any practice: progress, the week, the days."""
    from bot.handlers.topics import mark_practice

    attempt = f"{event}:{task.id}:{started}"
    checked = context.user_data.setdefault(CHECKED, [])
    if attempt in checked or not has_real_user(update):
        return
    checked.append(attempt)
    del checked[:-LAST_RESULTS]
    svc, uid = services(context), user_id(update)
    for number, ok in enumerate(marks):
        svc.quiz_progress.record(uid, task.key(number), ok)
        svc.practice.record(uid, ok)
    mark_practice(svc, uid)
    track(update, context, event, ok=all(marks), detail="done")
