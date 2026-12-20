"""Opt-in practice reminders.

One message a day at the hour the user picked (bot's local time, DRIP_TZ),
and only when it can help: not on a day the user already practised, and not
once the weekly goal is met. When new homework has just been added to the
class deck, the reminder names its topic.

If PAUSE_AFTER reminders in a row are not followed by any practice, the bot
stops reminding and says so once. Ignored reminders that keep coming are how
people end up switching notifications off for good.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.error import Forbidden, TelegramError
from telegram.ext import ContextTypes

from bot.formatting import esc_line
from bot.handlers.topics import deck_cache, is_classmate
from bot.handlers.util import reply_html, services, track, user_id
from bot.services.habits import WEEKLY_GOAL, format_week, week_start, week_status
from bot.services.topics import recent_topics
from bot.storage.repositories import Reminder

logger = logging.getLogger(__name__)

HOURS = (9, 13, 19)
SEND_WINDOW_HOURS = 3  # after a restart or an outage, a 9:00 reminder must not arrive at 23:00
PAUSE_AFTER = 3
CHECK_EVERY_SECONDS = 300

PAUSE_TEXT = (
    "🔕 Поставив нагадування на паузу: схоже, зараз не до того — і це нормально.\nПовернути їх: /remind"
)


@dataclass(frozen=True)
class Plan:
    send: bool
    pause: bool = False
    ignored: int = 0


def plan(reminder: Reminder, now: datetime, days: set[date], goal: int = WEEKLY_GOAL) -> Plan:
    """What to do for one user at local time `now`, given their practice days."""
    today = now.date()
    if not reminder.enabled or reminder.last_sent_day == today.isoformat():
        return Plan(False)
    if not reminder.hour <= now.hour < reminder.hour + SEND_WINDOW_HOURS:
        return Plan(False)
    if today in days:
        return Plan(False)
    if sum(1 for day in days if week_start(day) == week_start(today) and day <= today) >= goal:
        return Plan(False)
    ignored = reminder.ignored
    if reminder.last_sent_day:
        last = date.fromisoformat(reminder.last_sent_day)
        ignored = 0 if any(day >= last for day in days) else ignored + 1
    if ignored >= PAUSE_AFTER:
        return Plan(False, pause=True)
    return Plan(True, ignored=ignored)


def reminder_text(fresh_topics: list[str], week: str) -> str:
    if fresh_topics:
        named = esc_line(", ".join(f"#{name}" for name in fresh_topics[:2]))
        head = f"📚 Нове з уроку: {named}. Кілька питань — хвилини три?"
    else:
        head = "🎯 Кілька питань на сьогодні? Це хвилини три."
    return f"{head}\n\n{esc_line(week)}"


START_MARKUP = InlineKeyboardMarkup([[InlineKeyboardButton("▶️ Почати", callback_data="tq:new")]])


async def run_reminders(bot, svc, now: datetime | None = None) -> int:
    """Send what is due. Returns how many reminders went out."""
    if svc.reminders is None or svc.activity is None:
        return 0
    tz = ZoneInfo(svc.settings.drip_tz)
    now = (now or datetime.now(tz)).astimezone(tz)
    today = now.date()
    fresh: list[str] | None = None
    sent = 0
    for reminder in svc.reminders.enabled():
        days = svc.activity.days(reminder.user_id, today - timedelta(days=400))
        decision = plan(reminder, now, days)
        if decision.pause:
            svc.reminders.pause(reminder.user_id, today)
            await _send(bot, svc, reminder.user_id, PAUSE_TEXT, None)
            continue
        if not decision.send:
            continue
        if fresh is None:
            fresh = await _fresh_topics(svc, today)
        named = fresh if fresh and await is_classmate(bot, svc, reminder.user_id, {}) else []
        text = reminder_text(named, format_week(week_status(days, today)))
        svc.reminders.mark_sent(reminder.user_id, today, decision.ignored)
        if await _send(bot, svc, reminder.user_id, text, START_MARKUP):
            sent += 1
    return sent


async def _fresh_topics(svc, today: date) -> list[str]:
    cache = deck_cache(svc)
    if cache is None:
        return []
    try:
        return recent_topics(await cache.cards() or [], today)
    except Exception as exc:
        logger.info("reminder deck read failed: %s", type(exc).__name__)
        return []


async def _send(bot, svc, uid: int, text: str, markup) -> bool:
    try:
        await bot.send_message(chat_id=uid, text=text, reply_markup=markup, parse_mode=ParseMode.HTML)
        return True
    except Forbidden:
        svc.reminders.disable(uid)  # the user blocked the bot
    except TelegramError as exc:
        logger.warning("reminder failed: %s", type(exc).__name__)
    return False


async def reminder_loop(bot, svc) -> None:
    while True:
        try:
            await run_reminders(bot, svc)
        except Exception as exc:  # never crash the bot because of reminders
            logger.warning("reminders failed: %s", type(exc).__name__)
        await asyncio.sleep(CHECK_EVERY_SECONDS)


# ----------------------------------------------------------------- command


def _keyboard() -> InlineKeyboardMarkup:
    labels = {9: "🌅 9:00", 13: "🕐 13:00", 19: "🌆 19:00"}
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton(labels[hour], callback_data=f"rm:{hour}") for hour in HOURS],
            [InlineKeyboardButton("🔕 Вимкнути", callback_data="rm:off")],
        ]
    )


def _status(reminder: Reminder | None) -> str:
    if reminder is None or not reminder.enabled:
        state = "🔕 Нагадування вимкнені."
    else:
        state = f"🔔 Нагадування: о {reminder.hour}:00."
    return (
        f"{state}\n\n"
        "Нагадаю раз на день, лише якщо того дня ви ще не тренувалися і тижнева ціль "
        f"({WEEKLY_GOAL} дні) ще не виконана. Якщо кілька нагадувань поспіль залишаться "
        "без відповіді, сам поставлю їх на паузу.\n\nКоли нагадувати?"
    )


async def cmd_remind(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    svc = services(context)
    await reply_html(
        update.effective_message, _status(svc.reminders.get(user_id(update))), reply_markup=_keyboard()
    )


async def on_remind_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    svc = services(context)
    uid = user_id(update)
    value = (query.data or "").partition(":")[2]
    if value == "off":
        svc.reminders.disable(uid)
        track(update, context, "remind", detail="off")
        await query.edit_message_text("🔕 Нагадування вимкнені. Увімкнути знову: /remind")
        return
    try:
        hour = int(value)
    except ValueError:
        return
    if hour not in HOURS:
        return
    svc.reminders.set_hour(uid, hour)
    track(update, context, "remind", detail="on")
    await query.edit_message_text(
        f"🔔 Готово: нагадаю о {hour}:00, якщо того дня ще не тренувалися. Вимкнути: /remind"
    )
