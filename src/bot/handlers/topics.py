"""📚 Теми: one-tap quizzes over the class deck, by topic, in a private chat.

The class deck holds the teacher's material, so the menu is open to admins,
teachers and members of the class chat (DRIP_CHAT_ID) only. Membership is
checked with getChatMember and cached in memory.

/quiz in the class chat posts one anonymous quiz poll there, and only when
someone asks: the bot never writes into the class chat on its own.
"""

from __future__ import annotations

import logging
import random
import secrets
import time
from datetime import timedelta

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode, PollType
from telegram.error import BadRequest, TelegramError
from telegram.ext import ContextTypes

from bot.formatting import esc_line
from bot.handlers.util import command_text, has_real_user, is_private, reply_html, services, track, user_id
from bot.services.deck import DeckError, load_cards
from bot.services.habits import format_week, is_returning, local_today, week_status
from bot.services.topics import (
    NO_TOPIC,
    SESSION_SIZE,
    SHORT_SESSION,
    DeckCache,
    bar,
    make_poll,
    make_question,
    pick_session,
    progress,
    questions_word,
    recent_topics,
    round_key,
    score,
    topics,
)

logger = logging.getLogger(__name__)

SESSION = "topic_quiz"
MENU = "topic_menu"
LAST = "topic_last"
MAX_TOPICS = 12
MEMBER_TTL = 6 * 3600
NOT_MEMBER_TTL = 10 * 60
HISTORY_DAYS = 400  # enough practice days for the week streak

# A new Random per session; tests replace this to get a fixed order.
make_rng = random.Random

_NO_ACCESS = (
    "📚 «Теми» — це слова й правила з уроків нашого класу, тому вони відкриті "
    "лише учасникам чату класу.\n\nДля власних карток є 🎯 «Тренування» (/practice)."
)
_NO_DECK = "📚 «Теми» зараз недоступні: колоду уроків не налаштовано."
_DECK_FAILED = "😔 Не вдалося завантажити колоду уроків. Спробуйте за хвилину."
_EMPTY_DECK = "📚 У колоді уроків ще немає слів чи правил для вікторини."
_CLOSED = "Це питання вже закрите."


# ------------------------------------------------------------------ helpers


def deck_cache(svc) -> DeckCache | None:
    editor = svc.deck
    if editor is None:
        return None
    cache = svc.topic_deck
    if not isinstance(cache, DeckCache) or cache.owner is not editor:
        store = editor.store

        async def read():
            return load_cards(await store.read())

        cache = DeckCache(read, owner=editor)
        svc.topic_deck = cache
    return cache


def _today(svc):
    return local_today(svc.settings.drip_tz)


def week_line(svc, uid: int) -> str:
    today = _today(svc)
    days = svc.activity.days(uid, today - timedelta(days=HISTORY_DAYS))
    return format_week(week_status(days, today))


def mark_practice(svc, uid: int) -> bool:
    """Count today as a practice day. True on the first answer of the day."""
    if svc.activity is None:
        return False
    try:
        return svc.activity.mark(uid, _today(svc))
    except Exception as exc:  # a habit counter must never break practice
        logger.warning("activity mark failed: %s", type(exc).__name__)
        return False


async def can_use(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    svc = services(context)
    uid = user_id(update)
    if uid in svc.settings.admin_ids or uid in svc.settings.teacher_ids:
        return True
    chat_id = svc.settings.drip_chat_id
    bot = getattr(context, "bot", None)
    if not chat_id or bot is None or not uid:
        return False
    cache = context.application.bot_data.setdefault("class_members", {})
    now = time.monotonic()
    hit = cache.get(uid)
    if hit is not None and now - hit[1] < (MEMBER_TTL if hit[0] else NOT_MEMBER_TTL):
        return hit[0]
    try:
        member = await bot.get_chat_member(int(chat_id), uid)
    except TelegramError as exc:
        logger.info("class membership check failed: %s", type(exc).__name__)
        allowed = False
    else:
        status = str(getattr(member, "status", ""))
        allowed = status in {"creator", "administrator", "member"} or (
            status == "restricted" and bool(getattr(member, "is_member", False))
        )
    cache[uid] = (allowed, now)
    return allowed


async def _items(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Deck items, or None after telling the user why there are none."""
    svc = services(context)
    message = update.effective_message
    cache = deck_cache(svc)
    if cache is None:
        await message.reply_text(_NO_DECK)
        return None
    if not await can_use(update, context):
        track(update, context, "topics", detail="denied")
        await message.reply_text(_NO_ACCESS)
        return None
    try:
        items = await cache.items()
    except DeckError:
        await message.reply_text(_DECK_FAILED)
        return None
    if not items:
        await message.reply_text(_EMPTY_DECK)
        return None
    return items


def _label(topic: str | None) -> str:
    if topic is None:
        return "Усе впереміш"
    return "Без теми" if topic == NO_TOPIC else f"#{topic}"


async def _show(update: Update, text: str, *, markup=None, edit: bool = False) -> None:
    query = update.callback_query
    if edit and query is not None:
        try:
            await query.edit_message_text(
                text, parse_mode=ParseMode.HTML, reply_markup=markup, disable_web_page_preview=True
            )
            return
        except BadRequest:
            pass
    await reply_html(update.effective_message, text, reply_markup=markup)


# --------------------------------------------------------------------- menu


async def show_menu(update: Update, context: ContextTypes.DEFAULT_TYPE, *, edit: bool = False) -> None:
    context.user_data.pop(SESSION, None)
    items = await _items(update, context)
    if items is None:
        return
    svc = services(context)
    uid = user_id(update)
    stats = svc.quiz_progress.stats(uid)
    listed = topics(items)[:MAX_TOPICS]
    context.user_data[MENU] = [name for name, _count in listed]
    rows = []
    for index, (name, _count) in enumerate(listed):
        done, total = progress([item for item in items if item.topic == name], stats)
        rows.append([InlineKeyboardButton(f"{_label(name)} · {done}/{total}", callback_data=f"tq:t:{index}")])
    rows.append([InlineKeyboardButton("🔀 Усе впереміш", callback_data="tq:t:all")])
    lines = ["📚 <b>Теми з уроків</b>", ""]
    if is_returning(svc.activity.last_day(uid), _today(svc)):
        lines += ["👋 З поверненням! Почнемо з легкого.", ""]
    lines += [
        esc_line(week_line(svc, uid)),
        "",
        f"Оберіть тему. Питання йдуть по колу без повторів, поки не пройдете всю тему, "
        f"по {SESSION_SIZE} за підхід; відповідь — одним дотиком. "
        "Числа — скільки слів уже засвоєно (двічі поспіль вірно).",
    ]
    track(update, context, "topics")
    await _show(update, "\n".join(lines), markup=InlineKeyboardMarkup(rows), edit=edit)


async def cmd_topics(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    from bot.handlers.practice import clear_practice

    clear_practice(context)
    await show_menu(update, context)


# ------------------------------------------------------------------ session


async def start_session(
    update: Update, context: ContextTypes.DEFAULT_TYPE, topic: str | None, *, edit: bool = False
) -> None:
    items = await _items(update, context)
    if items is None:
        return
    svc = services(context)
    uid = user_id(update)
    pool = [item for item in items if topic is None or item.topic == topic]
    if not pool:
        await _show(update, "Цієї теми вже немає в колоді. Оберіть іншу: /topics", edit=edit)
        return
    stats = svc.quiz_progress.stats(uid)
    last_day = svc.activity.last_day(uid)
    returning = is_returning(last_day, _today(svc))
    first_time = last_day is None and not stats
    size = SHORT_SESSION if returning or first_time else SESSION_SIZE
    rng = make_rng()
    # A round: every item of the topic once, no repeats, then a new round
    # that starts with the ones missed.
    key = round_key(topic)
    keys = {item.key for item in pool}
    asked = svc.quiz_rounds.asked(uid, key) & keys
    left = [item for item in pool if item.key not in asked]
    if not left:
        svc.quiz_rounds.reset(uid, key)
        asked, left = set(), pool
    chosen = pick_session(left, stats, size, rng, easy_first=2 if returning else 1)
    questions = [q for q in (make_question(item, items, rng) for item in chosen) if q is not None]
    if not questions:
        await _show(update, "У цій темі поки замало слів для вікторини. Оберіть іншу: /topics", edit=edit)
        return
    session = {
        "id": secrets.token_hex(3),
        "topic": topic,
        "round": key,
        "questions": questions,
        "i": 0,
        "right": 0,
        "open": True,
    }
    context.user_data[SESSION] = session
    context.user_data[LAST] = topic
    track(update, context, "quiz", detail="returning" if returning else "start")
    intro = None
    if returning:
        intro = "👋 З поверненням! Короткий підхід, почнемо з того, що ви вже знаєте."
    elif first_time:
        count = len(questions)
        intro = f"Перший раз — {count} коротких {questions_word(count)}. Поїхали!"
    if intro and edit:
        await _show(update, intro, edit=True)
    elif intro:
        await update.effective_message.reply_text(intro)
    elif edit:
        await _show(update, f"🎯 {esc_line(_label(topic))}", edit=True)
    await _ask(update, session)


def _keyboard(session: dict, index: int) -> InlineKeyboardMarkup:
    question = session["questions"][index]
    buttons = [
        InlineKeyboardButton(label, callback_data=f"tq:a:{session['id']}:{index}:{option}")
        for option, label in enumerate(question.buttons)
    ]
    if all(len(label) <= 1 for label in question.buttons):
        return InlineKeyboardMarkup([buttons])
    return InlineKeyboardMarkup([buttons[i : i + 2] for i in range(0, len(buttons), 2)])


def _header(session: dict, index: int) -> str:
    return f"🎯 <b>{esc_line(_label(session['topic']))}</b> · {index + 1}/{len(session['questions'])}"


async def _ask(update: Update, session: dict) -> None:
    index = session["i"]
    question = session["questions"][index]
    await reply_html(
        update.effective_message,
        f"{_header(session, index)}\n\n{question.prompt}",
        reply_markup=_keyboard(session, index),
    )


async def _answer(
    update: Update, context: ContextTypes.DEFAULT_TYPE, sid: str, index: int, option: int
) -> None:
    query = update.callback_query
    session = context.user_data.get(SESSION)
    if (
        not isinstance(session, dict)
        or session.get("id") != sid
        or session.get("i") != index
        or not session.get("open")
    ):
        await query.answer(_CLOSED)
        return
    session["open"] = False  # claimed before any await: a double tap cannot count twice
    question = session["questions"][index]
    ok = option == question.correct
    svc = services(context)
    uid = user_id(update)
    svc.quiz_progress.record(uid, question.key, ok)
    svc.quiz_rounds.add(uid, session.get("round") or round_key(session["topic"]), question.key)
    first_today = mark_practice(svc, uid)
    if ok:
        session["right"] += 1
    track(update, context, "quiz", detail="good" if ok else "again", ok=ok)
    await query.answer("✅ Так!" if ok else "❌ Не зовсім")
    if ok:
        verdict = f"✅ <b>Так!</b> {question.answer}"
    else:
        chosen = question.options[option] if 0 <= option < len(question.options) else ""
        verdict = f"❌ Ви обрали: {esc_line(chosen)}\nПравильно: {question.answer}"
    text = f"{_header(session, index)}\n\n{question.prompt}\n\n{verdict}"
    if question.explanation:
        text += f"\n<i>{question.explanation}</i>"
    await _show(update, text, edit=True)
    session["i"] = index + 1
    session["first_today"] = session.get("first_today", False) or first_today
    if session["i"] < len(session["questions"]):
        session["open"] = True
        await _ask(update, session)
        return
    await _finish(update, context, session)


async def _finish(update: Update, context: ContextTypes.DEFAULT_TYPE, session: dict) -> None:
    context.user_data.pop(SESSION, None)
    svc = services(context)
    uid = user_id(update)
    total = len(session["questions"])
    try:
        items = await deck_cache(svc).items()
    except Exception:  # the summary must not fail because the deck did
        items = []
    topic = session["topic"]
    pool = [item for item in items if topic is None or item.topic == topic]
    keys = {item.key for item in pool}
    passed = len(svc.quiz_rounds.asked(uid, session.get("round") or round_key(topic)) & keys)
    round_over = bool(pool) and passed >= len(pool)
    if round_over:
        lines = [
            "🎉 <b>Тему пройдено!</b>",
            "",
            f"Вірно: {session['right']} з {total}. Усі {len(pool)} — у цьому колі.",
            "Наступне коло почнеться зі слів, де були помилки.",
        ]
    else:
        lines = ["✅ <b>Готово</b>", "", f"Вірно: {session['right']} з {total}."]
        if pool:
            lines.append(f"Пройдено: {passed} з {len(pool)}. Далі — нові, без повторів.")
    if pool:
        stats = svc.quiz_progress.stats(uid)
        done, count = progress(pool, stats)
        lines.append(f"{esc_line(_label(topic))} {bar(score(pool, stats))} засвоєно {done}/{count}")
    today = _today(svc)
    status = week_status(svc.activity.days(uid, today - timedelta(days=HISTORY_DAYS)), today)
    lines += ["", esc_line(format_week(status))]
    if session.get("first_today") and status.done == status.goal:
        lines.append("🎉 Тижневу ціль виконано!")
    track(update, context, "quiz", detail="done")
    markup = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("🔁 Ще коло" if round_over else "▶️ Далі", callback_data="tq:r"),
                InlineKeyboardButton("📚 Інша тема", callback_data="tq:m"),
            ]
        ]
    )
    await reply_html(update.effective_message, "\n".join(lines), reply_markup=markup)


# ---------------------------------------------------------------- callbacks


async def start_new(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """From a reminder: the newest lesson topic, or everything mixed."""
    svc = services(context)
    if not await can_use(update, context) or deck_cache(svc) is None:
        from bot.handlers.practice import start_practice

        await start_practice(update, context)
        return
    try:
        cards = await deck_cache(svc).cards()
    except DeckError:
        cards = []
    fresh = recent_topics(cards or [], _today(svc))
    await start_session(update, context, fresh[0] if fresh else None)


async def on_topics_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if query is None:
        return
    if not is_private(update):
        await query.answer()
        return
    parts = (query.data or "").split(":")
    action = parts[1] if len(parts) > 1 else ""
    if action == "a" and len(parts) == 5:
        try:
            index, option = int(parts[3]), int(parts[4])
        except ValueError:
            await query.answer()
            return
        await _answer(update, context, parts[2], index, option)
        return
    await query.answer()
    if action == "m":
        await show_menu(update, context)
        return
    if action == "r":
        if LAST not in context.user_data:  # forgotten after a restart: let them pick again
            await show_menu(update, context)
            return
        await start_session(update, context, context.user_data.get(LAST))
        return
    if action == "new":
        await start_new(update, context)
        return
    if action == "t" and len(parts) == 3:
        if parts[2] == "all":
            await start_session(update, context, None, edit=True)
            return
        menu = context.user_data.get(MENU)
        try:
            topic = menu[int(parts[2])]
        except (TypeError, ValueError, IndexError):
            await show_menu(update, context, edit=True)
            return
        await start_session(update, context, topic, edit=True)


# ------------------------------------------------------------- class chat


async def cmd_quiz(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/quiz [#тема]. Private chat: the topic menu. Class chat: one anonymous quiz poll."""
    if is_private(update):
        await cmd_topics(update, context)
        return
    svc = services(context)
    message = update.effective_message
    chat = update.effective_chat
    if not svc.settings.drip_chat_id or str(getattr(chat, "id", "")) != svc.settings.drip_chat_id:
        await message.reply_text("🎯 Вікторина з уроків працює лише в чаті класу.")
        return
    if not has_real_user(update) or not svc.rate_limiter.allow(user_id(update)):
        return
    cache = deck_cache(svc)
    if cache is None:
        await message.reply_text(_NO_DECK)
        return
    try:
        items = await cache.items()
    except DeckError:
        await message.reply_text(_DECK_FAILED)
        return
    tag = command_text(update).split()[0].lstrip("#").lower() if command_text(update) else None
    if tag and not any(item.topic == tag for item in items):
        await message.reply_text(f"Теми #{tag} у колоді немає.")
        return
    poll = make_poll(items, make_rng(), tag)
    if poll is None:
        await message.reply_text(_EMPTY_DECK)
        return
    username = getattr(getattr(context, "bot", None), "username", None)
    markup = None
    if username:
        markup = InlineKeyboardMarkup(
            [[InlineKeyboardButton("🎯 Ще питання в боті", url=f"https://t.me/{username}?start=topics")]]
        )
    await context.bot.send_poll(
        chat_id=chat.id,
        question=poll.question,
        options=list(poll.options),
        type=PollType.QUIZ,
        correct_option_id=poll.correct,
        is_anonymous=True,
        explanation=poll.explanation or None,
        reply_markup=markup,
    )
    track(update, context, "quiz", detail="group")
