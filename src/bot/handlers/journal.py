"""/journal: an admin's own translations, kept for a weekly look at the mistakes.

The bot promises not to keep what people translate, and the journal does not change
that: it holds only the translations of an admin who switched it on, and shows them
only to that admin. What another person wrote stays out as far as the bot can see it:
groups, forwarded messages and replies to them are not written down.
"""

from __future__ import annotations

import logging
import sqlite3

from telegram import Update
from telegram.ext import ContextTypes

from bot.formatting import esc, esc_line
from bot.handlers.admin import is_admin
from bot.handlers.bugs import _when
from bot.handlers.ingest import forward_sender
from bot.handlers.util import has_real_user, is_private, reply_html, services, user_id
from bot.language import Direction
from bot.models.translation import SOURCE_LABELS, Source, TranslationResult

logger = logging.getLogger(__name__)

DAYS = 7
SHOWN = 200  # entries in one answer

DENIED = "Ця команда доступна лише адміністратору."
ON = (
    "📓 Журнал увімкнено. Записую ваші переклади в цьому чаті: запит, відповідь, напрям і джерело.\n\n"
    "Зберігаю {days} днів, бачите його лише ви. Перекладів із груп, пересланих повідомлень "
    "і перекладів інших людей тут не буде.\n\n"
    "Подивитися: /journal\nВимкнути: /journal off"
)
OFF = (
    "📓 Журнал вимкнено, нового не записую. Уже записане зникне за {days} днів.\n"
    "Стерти одразу: /journal clear"
)
CLEARED = "📓 Стерто записів: {count}. У щоденних копіях бази вони лишаться ще до {copies} днів."
IS_OFF = "Журнал зараз вимкнено. Увімкнути: /journal on"


def note(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    text: str,
    direction: Direction,
    result: TranslationResult | None,
) -> None:
    """Write down one translation, if it is an own one of an admin with the journal on.
    Without a result: nothing could translate it. Never breaks the answer to the user."""
    svc = services(context)
    if svc.journal is None or not _own(update) or not is_admin(context, user_id(update)):
        return
    source, answer = (result.source.value, result.text) if result else ("", "")
    try:
        svc.journal.add(user_id(update), direction.value, source, text, answer)
    except sqlite3.Error as exc:
        logger.warning("journal failed: %s", type(exc).__name__)


def _own(update: Update) -> bool:
    """A message the person typed to the bot. A button translates a forwarded one."""
    message = update.effective_message
    if update.callback_query is not None or not is_private(update) or not has_real_user(update):
        return False
    answered = getattr(message, "reply_to_message", None)
    return not any(forward_sender(item)[0] for item in (message, answered))


def format_journal(entries, on: bool) -> str:
    lines = [f"📓 <b>Ваші переклади за {DAYS} днів</b>: {len(entries)}"]
    if len(entries) > SHOWN:
        lines.append(f"Показую останні {SHOWN}.")
    for entry in entries[-SHOWN:]:
        source = SOURCE_LABELS[Source(entry.source)].split(" (")[0] if entry.source else "не перекладено"
        meta = " · ".join((_when(entry.created_at), entry.direction, source))
        lines += ["", f"<b>#{entry.id}</b> · {esc(meta)}", f"<i>{esc_line(entry.user_text)}</i>"]
        if entry.bot_text:
            lines.append(f"→ {esc_line(entry.bot_text)}")
    lines += ["", "Вимкнути: /journal off · стерти: /journal clear" if on else IS_OFF]
    return "\n".join(lines)


async def cmd_journal(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/journal shows the last days; on, off and clear change it. Only for oneself."""
    from bot.storage.backup import KEEP_DAYS as COPY_DAYS

    svc, uid, message = services(context), user_id(update), update.effective_message
    if not is_admin(context, uid):
        await message.reply_text(DENIED)
        return
    action = context.args[0].lower() if context.args else ""
    if action == "on":
        svc.journal.turn_on(uid)
        await message.reply_text(ON.format(days=svc.journal.KEEP_DAYS))
    elif action == "off":
        svc.journal.turn_off(uid)
        await message.reply_text(OFF.format(days=svc.journal.KEEP_DAYS))
    elif action == "clear":
        await message.reply_text(CLEARED.format(count=svc.journal.clear(uid), copies=COPY_DAYS))
    else:
        await reply_html(message, format_journal(svc.journal.recent(uid, DAYS), svc.journal.is_on(uid)))
