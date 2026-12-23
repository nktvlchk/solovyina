"""What the exam modes with a fixed answer (reading, listening) have in common."""

from __future__ import annotations

import time

from telegram import InlineKeyboardMarkup, Update
from telegram.error import BadRequest
from telegram.ext import ContextTypes

from bot.handlers.util import has_real_user, services, track, user_id

CHECKED = "exam_checked"
LAST_RESULTS = 20  # remembered to count a double tap once


def started_now() -> str:
    """Goes with the buttons of a task: when it was opened, and which attempt it is."""
    return format(int(time.time()), "x")


async def edit_html(update: Update, text: str, markup: InlineKeyboardMarkup) -> None:
    try:
        await update.callback_query.edit_message_text(text, parse_mode="HTML", reply_markup=markup)
    except BadRequest as exc:
        if "not modified" not in str(exc).lower():  # the same button twice
            raise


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
