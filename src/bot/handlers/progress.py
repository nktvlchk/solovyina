"""/progress: the last 7 days and the weekly goal."""

from __future__ import annotations

from telegram import Update
from telegram.ext import ContextTypes

from bot.formatting import esc_line
from bot.handlers.correction import TYPE_LABELS
from bot.handlers.topics import week_line
from bot.handlers.util import reply_html, services, track, user_id


def format_report(svc, uid: int) -> str:
    correct, total = svc.practice.week(uid)
    profile = svc.corrections.error_profile(uid)
    lines = ["📈 <b>Прогрес</b>", ""]
    if total:
        lines.append(f"За 7 днів: {correct} із {total} вірних.")
    else:
        lines.append("За 7 днів ще немає відповідей. Почати: /topics")
    if profile:
        labels = [TYPE_LABELS.get(name, name) for name, _count in profile[:3]]
        lines.append("Найчастіші помилки: " + ", ".join(labels) + ".")
    lines += ["", esc_line(week_line(svc, uid))]
    return "\n".join(lines)


async def cmd_progress(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    track(update, context, "progress")
    await reply_html(update.effective_message, format_report(services(context), user_id(update)))
